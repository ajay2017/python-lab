"""ExitSignalFlicker readout (docs/plans/exit-signal-flicker.md, pre-registered 2026-12-16).

READ-ONLY DIAGNOSTIC. Nothing here is wired into the app, changes a decision or writes to the
DB. It answers one question the owner pre-registered: would requiring TWO close-basis EXIT
reads in a row (instead of showing EXIT on the first) have helped, on average, measured as
the alpha vs SPY of waiting against selling at the next open after the first EXIT close?

A PASS DOES NOT SWITCH ANYTHING ON. It licenses a planner design, the owner's decision and an
Opus-reviewed build. No change to `exit_advisor.classify_deterioration_tier` / `assess_holding`
is in scope.

Pre-registered, and implemented as written (a change here is post-hoc):
  * R(t): the close-basis tier of NYSE session t, replayed from Yahoo bars as they stood on t
    and the journal dated on or before t (`replay_close_tiers`). No clean bar dated exactly t
    (or SPY's) means UNREAD, which is never clear and never filled from a nearby bar.
  * Episodes (`build_episodes`): S1 is an EXIT session with no EXIT in the 5 sessions before it
    and the journal still holding the name; the action session A is the next NYSE session.
  * NOW sells at the open of A; WAIT sells at the open of t*+1 (t* = first t >= A with
    R(t-1) = R(t) = EXIT and t*+1 <= A+h) or holds to the close of A+h (`wait_outcome`).
  * B_h = 100 x [(P_end / O_A - 1) - (SPY_end / SPY_O_A - 1)] on fully adjusted Yahoo prices
    (`grade_episode`). One primary figure: the pooled median B at EXIT_FLICKER_READ_HORIZON.
  * V, the replay validation gate, and C1-C4 are `validate_replay` and `verdict`.

[LEAD CORRECTION 1, 2026-12-17, to the plan's wording] R(t) is NOT built from an unadjusted
(`auto_adjust=False`) history. The live bundle serves `yf.Ticker(t).history(period="6mo")` with
yfinance's DEFAULT `auto_adjust=True`, so the replay rebuilds the frame Yahoo served ON t from
one raw download (`asof_frame`): dividends with an ex-date on or before t adjusted, the close on
t raw, no split after t applied (a split after t is un-applied, so a pre-split journal avg cost
meets pre-split dollars). Forward returns (B) use fully adjusted prices.
[LEAD CORRECTION 2] the lots' "today" is the READ day (the next NYSE session after t), as the
live 08:00 read passes it, not t.

Pure: no streamlit, no network, no DB writes, no clock reads (`today` / the checkpoint are passed
in). `db.recalculate_from_trades` (a pure replay of a trades frame) is imported lazily.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from datetime import date, datetime, timedelta
from statistics import median

import pandas as pd

from stock_analyzer import exit_advisor, risk, session_phase, technicals
from stock_analyzer.constants import (
    ATR_STOP_MULT,
    EXIT_FLICKER_READ_CONFIRM_HORIZON,
    EXIT_FLICKER_READ_HORIZON,
    EXIT_FLICKER_READ_MARGIN_PP,
    EXIT_FLICKER_REPLAY_MIN_AGREEMENT,
    EXIT_FLICKER_REPLAY_MIN_EXIT_DAYS,
    GATE_LEDGER_FIRM_CALLS,
    GATE_LEDGER_MIN_CALLS,
    GATE_LEDGER_MIN_TICKERS,
)
from stock_analyzer.data import is_trading_day, previous_trading_day, trading_sessions_between
from stock_analyzer.market_time import ET
from stock_analyzer.tax_advisor import _build_open_lots
from stock_analyzer.trade_day import et_day

EXIT = exit_advisor.EXIT
UNREAD = "UNREAD"
NO_TIER = "NONE"        # assessed, and no deterioration tier (not EXIT)

# Pre-registered grouping constants (plan §3: "quiet lookback 5, price tolerance 0.5%, beta
# window 120 / 60"). The decision values (margin, horizons, floors, agreement) are in constants.py.
QUIET_LOOKBACK_SESSIONS = 5
PRICE_TOLERANCE = 0.005
# a recorded exit_signals pnl_pct (stored to 0.1) is "the same position" when within this many pp of the
# P&L at the recorded price; further away means live judged a different position
PNL_MATCH_TOLERANCE_PP = 0.1
BETA_WINDOW_RETURNS = 120
BETA_MIN_VALID_RETURNS = 60
INFO_HORIZON = 5                       # informational horizon (plan: "5 is informational")
HORIZONS = (INFO_HORIZON, EXIT_FLICKER_READ_HORIZON, EXIT_FLICKER_READ_CONFIRM_HORIZON)
FREEZE_SESSIONS = 22                   # a fully sold position keeps being replayed this many sessions
CHART_MONTHS = 6                       # the live bundle's "6mo" span
WINDOW_START = date(2026, 7, 21)       # first exit_signals cron capture: the only deciding window
EXIT_SIGNALS_TRUSTED_FROM = date(2026, 11, 1)   # finding #29 (58f1b51b): earlier EXIT rows never judge
SIGHTINGS_START = date(2026, 12, 11)   # exit_tier_sightings capture start

# The pre-set reads at which a verdict counts, and the sunset (plan §1 "Counted reads").
COUNTED_READS = (date(2027, 1, 12), date(2027, 2, 15), date(2027, 3, 31), date(2027, 6, 30))
SUNSET_READ = date(2027, 6, 30)

KEEP = "KEEP AS IS"
PROPOSE = "PROPOSE PERSISTENCE (needs confirming read)"
MEASURE = "KEEP MEASURING"
NOT_ENOUGH = "NOT ENOUGH DATA"
NOT_VALIDATED = "REPLAY NOT VALIDATED"
INFORMATIONAL = "INFORMATIONAL — not counted"
NO_VERDICT_LINE = "no verdict (not the pre-registered population)"

ONE_DAY = "one_day"
MULTI_DAY = "multi_day"

_FOREIGN_RE = re.compile(r"\.[A-Z]{1,3}$")
_US_SHARE_CLASS = ("A", "B")


# ── small helpers ────────────────────────────────────────────────────────────

def _f(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _pos(v) -> float | None:
    x = _f(v)
    return x if x is not None and x > 0 else None


def _get(d: dict, k) -> dict:
    """`d[k]` when present, else an empty dict: a missing price book / bar reads as "unpriced"
    (the callers then see None), never as a value."""
    v = d.get(k)
    return {} if v is None else v


def _norm_ticker(v) -> str:
    return str(v).strip().upper()


def _r9(x: float) -> float:
    """Round away float dust so a pre-registered boundary (median exactly 1.0, mean exactly 0)
    is decided on the figure, not on 1e-16 of arithmetic."""
    return round(float(x), 9)


def _truthy(v) -> bool:
    """A boolean as it arrives in a CSV ("true" / "false" / ""), or as a real bool."""
    if isinstance(v, bool):
        return v
    try:
        if v is None or (isinstance(v, float) and math.isnan(v)):
            return False
    except TypeError:
        pass
    return str(v).strip().lower() in ("true", "t", "1", "yes", "y")


def _to_date(v) -> date | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        ts = pd.Timestamp(str(v).strip())
    except (TypeError, ValueError):
        return None
    return None if pd.isna(ts) else ts.date()


def next_session(d: date) -> date:
    """The first NYSE session strictly after `d` (half days are sessions)."""
    x = d + timedelta(days=1)
    while not is_trading_day(x):
        x += timedelta(days=1)
    return x


def session_add(d: date, n: int) -> date:
    """`d` moved `n` NYSE sessions forward (n >= 0; `d` itself when n is 0)."""
    x = d
    for _ in range(n):
        x = next_session(x)
    return x


def is_foreign(ticker: str) -> bool:
    """A non-US exchange suffix: `.XX` of one to three letters that is not a single A / B share
    class (BRK.B stays; RY.TO, VOD.L, 7203.T go). Such names are excluded and counted."""
    m = _FOREIGN_RE.search(_norm_ticker(ticker))
    if not m:
        return False
    return m.group(0)[1:] not in _US_SHARE_CLASS


# ── prices: what Yahoo served AT t, and the fully adjusted series ────────────

def session_index(index) -> pd.DatetimeIndex:
    """A Yahoo index as naive midnight ET session dates (a tz-aware index is converted to ET
    first). Used by the script when it normalises a download."""
    idx = pd.DatetimeIndex(pd.to_datetime(index))
    if idx.tz is not None:
        idx = idx.tz_convert(ET).tz_localize(None)
    return idx.normalize()


def _numeric(raw: pd.DataFrame, col: str) -> pd.Series:
    if col not in raw.columns:
        return pd.Series(float("nan"), index=raw.index)
    return pd.to_numeric(raw[col], errors="coerce")


def _clip(raw: pd.DataFrame | None, as_of: date) -> pd.DataFrame | None:
    """The raw frame cut to bars dated on or before `as_of` (no bar after a checkpoint)."""
    if raw is None or getattr(raw, "empty", True):
        return None
    return raw[raw.index <= pd.Timestamp(as_of)]


def _dividend_factor(raw: pd.DataFrame) -> pd.Series:
    """d(s) = AdjClose(s) / Close(s), NaN where either is missing or not positive (not clean)."""
    close, adj = _numeric(raw, "Close"), _numeric(raw, "Adj Close")
    ok = (close > 0) & (adj > 0) & close.notna() & adj.notna()
    return (adj / close).where(ok)


def _split_factor_after(raw: pd.DataFrame, t: date) -> float:
    """S(t) = product of the Stock Splits ratios with an ex-date after t (1.0 if none; a 0 or
    NaN entry means no split)."""
    sp = _numeric(raw, "Stock Splits")
    sp = sp[(sp > 0) & (sp.index > pd.Timestamp(t))]
    out = 1.0
    for v in sp.tolist():
        out *= float(v)
    return out


def asof_frame(raw: pd.DataFrame | None, t: date) -> pd.DataFrame | None:
    """The auto-adjusted 6-month frame Yahoo served on day `t`, or None (UNREAD) when there is
    no clean bar dated exactly `t`.

    `raw` is one `auto_adjust=False, actions=True` download: a naive session-date DatetimeIndex,
    Open / High / Low / Close / Adj Close / Volume / Stock Splits. A bar is clean when Close and
    Adj Close are finite and positive. For every clean bar s <= t:
        OHLC_asof(s) = OHLC_raw(s) x d(s) / d(t) x S(t),   d = AdjClose / Close,
    S(t) the product of the splits with an ex-date after t (the download may run past the
    checkpoint BECAUSE those split events are needed to un-adjust the bars: only bars dated on or
    before t are ever read, so nothing after t reaches R(t) except a split's ratio). Volume is
    unchanged. The slice runs from the read day (the next NYSE session after t) minus
    CHART_MONTHS calendar months, as the live "6mo" fetch does, to t and is asserted to end on t."""
    if raw is None or getattr(raw, "empty", True):
        return None
    ts = pd.Timestamp(t)
    d = _dividend_factor(raw)
    clean = d.notna() & (raw.index <= ts)
    if ts not in raw.index[clean]:
        return None
    d_t = d.loc[ts]
    d_t = float(d_t.iloc[-1]) if isinstance(d_t, pd.Series) else float(d_t)
    # live fetches period="6mo" on the READ day (the next session), so the slice starts there
    start = pd.Timestamp(next_session(t)) - pd.DateOffset(months=CHART_MONTHS)
    keep = clean & (raw.index >= start)
    sub = raw[keep]
    scale = (d[keep] / d_t) * _split_factor_after(raw, t)
    out = pd.DataFrame(index=sub.index)
    for col in ("Open", "High", "Low", "Close"):
        out[col] = _numeric(sub, col) * scale
    out["Volume"] = _numeric(sub, "Volume")
    assert out.index[-1] == ts, "the replay slice must end on t"
    return out


def asof_close(raw: pd.DataFrame | None, p: date) -> float | None:
    """The close Yahoo served for session `p` on day `p`: Close(p) x S(p) (the dividend factor
    d(p) / d(p) is 1). None without a clean bar dated `p`. This is what a live row's price was."""
    if raw is None or getattr(raw, "empty", True):
        return None
    ts = pd.Timestamp(p)
    d = _dividend_factor(raw)
    if ts not in raw.index[d.notna() & (raw.index <= ts)]:
        return None
    c = _numeric(raw, "Close").loc[ts]
    c = float(c.iloc[-1]) if isinstance(c, pd.Series) else float(c)
    return c * _split_factor_after(raw, p)


def adjusted_prices(raw: pd.DataFrame | None, checkpoint: date) -> dict:
    """{session: {"open", "close"}} fully adjusted prices for clean bars dated on or before the
    checkpoint: close = Adj Close, open = Open x d. A missing / non-positive value is absent
    (unpriced), never filled."""
    raw = _clip(raw, checkpoint)
    out: dict = {}
    if raw is None:
        return out
    d = _dividend_factor(raw)
    op, adj = _numeric(raw, "Open"), _numeric(raw, "Adj Close")
    for ix in raw.index[d.notna()]:
        o = _pos(op.loc[ix] * d.loc[ix]) if not isinstance(op.loc[ix], pd.Series) else None
        c = _pos(adj.loc[ix]) if not isinstance(adj.loc[ix], pd.Series) else None
        out[pd.Timestamp(ix).date()] = {"open": o, "close": c}
    return out


# ── the journal as the replay reads it ───────────────────────────────────────

def prepare_trades(trades_df, *, as_of: date | None = None) -> tuple[pd.DataFrame, dict]:
    """The journal for the replay: upper-case `ticker` and `_tk`, upper-case `_act`, the ET
    calendar day `_day` (`trade_day.et_day`), sorted by (`traded_at` as UTC, `id`). Rows with no
    readable day are dropped; rows dated after `as_of` are dropped. Returns (frame, counts)."""
    counts = {"unparseable": 0, "after_as_of": 0}
    if trades_df is None or len(trades_df) == 0:
        return pd.DataFrame(columns=["id", "ticker", "action", "shares", "price", "traded_at",
                                     "_tk", "_act", "_day", "_ts"]), counts
    df = trades_df.copy()
    if "id" not in df.columns:
        df["id"] = range(len(df))
    if "asset_type" not in df.columns:
        df["asset_type"] = None
    df["_day"] = [et_day(v) for v in df["traded_at"]]
    counts["unparseable"] = int(sum(1 for d in df["_day"] if d is None))
    df = df[[d is not None for d in df["_day"]]]
    if as_of is not None:
        n = len(df)
        df = df[[d <= as_of for d in df["_day"]]]
        counts["after_as_of"] = n - len(df)
    df["ticker"] = df["ticker"].map(_norm_ticker)
    df["_tk"] = df["ticker"]
    df["_act"] = df["action"].astype(str).str.upper()
    df["_ts"] = pd.to_datetime(df["traded_at"], errors="coerce", utc=True, format="ISO8601")
    return df.sort_values(["_ts", "id"], ascending=True).reset_index(drop=True), counts


def _position(sub: pd.DataFrame, ticker: str) -> tuple[float, float] | None:
    """(avg cost, shares) from the journal rows `sub` (the ticker's rows dated <= t), by
    `db.recalculate_from_trades`; None when the name is not held."""
    from stock_analyzer import db   # lazy: db imports streamlit; only the pure replay is called
    h = db.recalculate_from_trades(sub)["holdings_df"]
    row = h[h["Ticker"].astype(str).str.upper() == ticker]
    if row.empty:
        return None
    sh = _f(row.iloc[0]["Shares"])
    avg = _f(row.iloc[0]["Avg Cost ($)"])
    if sh is None or sh <= 1e-6 or avg is None:
        return None
    return avg, sh


def _read_tier(ticker, t, raw, spy_raw, *, avg, shares, lots, spy_cache) -> dict:
    """R(t) for one held or frozen position: the tier (EXIT / TRIM / WATCH / NONE) or UNREAD, with
    the position's shares and the as-of close. The same call `daily_briefing.deterioration_signals`
    makes (`assess_holding` on the indicator frame, ATR from `risk.atr_stop_loss`)."""
    unread = {"tier": UNREAD, "shares": shares, "price": None}
    try:
        frame = asof_frame(raw, t)
        if frame is None:
            return unread
        if t not in spy_cache:
            spy_cache[t] = asof_frame(spy_raw, t)
        spy = spy_cache[t]
        if spy is None:
            return unread
        df = technicals.compute_indicators(frame)
        price = float(df["Close"].iloc[-1])
        unread["price"] = price
        if not exit_advisor.assessable(df, price):
            return unread
        atr = risk.atr_stop_loss(df, multiplier=ATR_STOP_MULT)[1]
        ages = [l["days_held"] for l in lots]
        payload = exit_advisor.assess_holding(
            ticker, df, spy, price=price, atr=atr, avg_cost=avg, shares=shares,
            pnl_pct=None, weight_pct=None,
            age_days=max(ages) if ages else None,
            peak_window_days=exit_advisor.material_add_window_days(lots),
            peak_since=exit_advisor.peak_since_date(lots))
    except Exception:
        return unread
    return {"tier": payload["tier"] if payload else NO_TIER, "shares": shares, "price": price}


def replay_close_tiers(journal: pd.DataFrame, ticker: str, raw, spy_raw, *, checkpoint: date,
                       spy_cache: dict | None = None) -> dict:
    """R(t) for every NYSE session t from the ticker's first journal day through `checkpoint`.

    Returns {session: {"tier", "held", "frozen", "shares", "price", "avg", "traded_on_t",
    "avg_before_t"}}; `held` is True when the journal still holds the name after the trades dated
    <= t; `frozen` is True when R was read from the frozen post-sale position rather than the
    journal; `avg` is the avg cost the read used (the frozen avg on a frozen session);
    `traded_on_t` is True when the ticker's journal has any row (any action) dated t; and
    `avg_before_t` is the avg cost of the journal position built from the ticker's trades dated
    strictly BEFORE t (None when not held before t, and None on a session with no trade dated t:
    it is computed only on a trade day, to save a recalc per session). V uses `traded_on_t`, `avg`
    and `avg_before_t` to set a late-logged session aside; on a frozen session `avg_before_t` is
    still the journal's pre-t position (a frozen-held key is cut from V first anyway).
    After a FULL sale the read continues for FREEZE_SESSIONS sessions with the last avg cost,
    shares and open lots frozen (days_held recomputed against the read day, which is the next
    NYSE session after t); a partial sale is not frozen; a re-buy INSIDE the window does not end
    the freeze (the counterfactual belongs to the rule: R keeps reading the frozen position,
    `held` follows the journal) and the journal resumes after the window. Position and lots use
    only trades dated <= t, and the bars come from `asof_frame`, so nothing after t is read. A
    session with no position is absent. `raw` / `spy_raw` are `auto_adjust=False, actions=True` frames (see `asof_frame`)."""
    tk = _norm_ticker(ticker)
    jt = journal[journal["_tk"] == tk]
    spy_cache = {} if spy_cache is None else spy_cache
    out: dict = {}
    if jt.empty:
        return out
    first = min(jt["_day"])
    t = first if is_trading_day(first) else next_session(first)
    last = None            # (avg, shares, [(buy_date, shares, ...)]) as of the last JOURNAL-held session
    freeze = None          # {"from": session, "state": (avg, shares, [(buy_date, shares)])}
    prev_held = False
    while t <= checkpoint:
        read_day = next_session(t)
        sub = jt[jt["_day"] <= t]
        pos = _position(sub, tk)
        held = pos is not None
        if freeze is not None and trading_sessions_between(freeze["from"], t) > FREEZE_SESSIONS:
            freeze = None                                  # the window ended: the journal resumes
        if freeze is None and prev_held and not held and last is not None:
            freeze = {"from": t, "state": last}            # a FULL sale: freeze what was held
        state = None
        jlots = _build_open_lots(tk, sub, read_day) if held else None
        if held:
            # every journal-held session saves what a NEW freeze would copy, whether or not a freeze is
            # active (a re-bought position sold at the first session past the window freezes ITSELF)
            last = (pos[0], pos[1], [(l["buy_date"], l["shares"]) for l in jlots])
        if freeze is not None:
            # the counterfactual belongs to the rule, not to the owner: a re-buy inside the window
            # does not change what R reads (`held` still comes from the journal)
            avg, sh, raw_lots = freeze["state"]
            lots = [{"shares": s_, "buy_date": d, "days_held": (read_day - d).days}
                    for d, s_ in raw_lots]
            state = (avg, sh, lots)
        elif held:
            state = (pos[0], pos[1], jlots)
        if state is not None:
            r = _read_tier(tk, t, raw, spy_raw, avg=state[0], shares=state[1], lots=state[2],
                           spy_cache=spy_cache)
            r["held"] = held
            r["frozen"] = freeze is not None
            r["avg"] = state[0]
            r["traded_on_t"] = bool((jt["_day"] == t).any())
            pre = _position(jt[jt["_day"] < t], tk) if r["traded_on_t"] else None
            r["avg_before_t"] = None if pre is None else pre[0]
            out[t] = r
        prev_held = held
        t = read_day
    return out


# ── episodes ─────────────────────────────────────────────────────────────────

def _tier(r: dict, t: date) -> str | None:
    e = r.get(t)
    return None if e is None else e["tier"]


def build_episodes(replays: dict, *, checkpoint: date, since: date = WINDOW_START,
                   skipped: dict | None = None) -> list[dict]:
    """The episodes of every replayed ticker (`replays` = {ticker: replay_close_tiers(...)}).

    S1 is a session on or after `since` (and on or before the checkpoint) with R = EXIT, the journal
    holding the name after the trades dated <= S1 (`held`), and no R = EXIT in the
    QUIET_LOOKBACK_SESSIONS sessions S1-5..S1-1. An UNREAD session in that lookback is not EXIT (it
    neither blocks nor starts an episode) but flags the episode `lookback_unread`. A = the next NYSE
    session; `one_day` is True when R(A) is not EXIT, False when it is, None when R(A) is not read
    (A after the checkpoint). `run_length` counts consecutive EXIT sessions from S1. An S1 inside a
    post-sale freeze on a re-buy (`frozen` and `held`) is skipped and counted in
    `skipped["frozen_held_s1"]`, because R there is the sold position's counterfactual, not the
    re-buy's read (frozen EXIT reads still count in a later session's lookback)."""
    eps: list[dict] = []
    for tk, r in replays.items():
        r = {t: e for t, e in r.items() if t <= checkpoint}     # nothing after the checkpoint is read
        for s1 in sorted(r):
            e = r[s1]
            if s1 < since or s1 > checkpoint or e["tier"] != EXIT or not e["held"]:
                continue
            lookback = []
            p = s1
            for _ in range(QUIET_LOOKBACK_SESSIONS):
                p = previous_trading_day(p)
                lookback.append(_tier(r, p))
            if any(x == EXIT for x in lookback):
                continue
            if e.get("frozen") is True:
                if skipped is not None:
                    skipped["frozen_held_s1"] = skipped.get("frozen_held_s1", 0) + 1
                continue
            a = next_session(s1)
            ta = _tier(r, a)
            run, x = 0, s1
            while _tier(r, x) == EXIT:
                run += 1
                x = next_session(x)
            eps.append({
                "ticker": tk, "s1": s1, "a": a,
                "one_day": None if ta is None else ta != EXIT,
                "next_tier": ta, "run_length": run,
                "lookback_unread": any(x == UNREAD for x in lookback),
                "dollars": (e["shares"] * e["price"]) if e.get("price") else None,
            })
    eps.sort(key=lambda x: (x["s1"], x["ticker"]))
    return eps


def run_length_buckets(episodes: list[dict]) -> dict:
    """Q1 (descriptive): the run-length distribution, 1 / 2 / 3-5 / more than 5."""
    out = {"1": 0, "2": 0, "3-5": 0, ">5": 0}
    for e in episodes:
        n = e["run_length"]
        out["1" if n <= 1 else "2" if n == 2 else "3-5" if n <= 5 else ">5"] += 1
    return out


def wait_outcome(ep: dict, r: dict, h: int) -> dict:
    """WAIT's sale and the censoring window for one episode at horizon `h`.

    t* = the first t >= A with R(t-1) = R(t) = EXIT and t*+1 <= A+h; WAIT then sells at the open
    of t*+1; otherwise it holds to the close of A+h. The episode is censored when any session in
    [S1, end] is UNREAD or has no read, where end = t* when found, else A+h-1 (the last session
    whose R could have triggered a WAIT sale). Returns {"t_star", "sale_session", "sale_kind"
    ("open" / "close"), "end", "censored"}."""
    a = ep["a"]
    last_trigger = session_add(a, h - 1)
    t_star = None
    t = a
    while t <= last_trigger:
        if _tier(r, previous_trading_day(t)) == EXIT and _tier(r, t) == EXIT:
            t_star = t
            break
        t = next_session(t)
    end = t_star if t_star is not None else last_trigger
    censored = False
    t = ep["s1"]
    while t <= end:
        if _tier(r, t) in (None, UNREAD):
            censored = True
            break
        t = next_session(t)
    if t_star is not None:
        return {"t_star": t_star, "sale_session": next_session(t_star), "sale_kind": "open",
                "end": end, "censored": censored}
    return {"t_star": None, "sale_session": session_add(a, h), "sale_kind": "close",
            "end": end, "censored": censored}


# ── B ────────────────────────────────────────────────────────────────────────

def beta(px: dict, spy_px: dict, s1: date) -> float | None:
    """The name's beta from adjusted closes on the 121 NYSE sessions ending the session before
    S1 (120 returns). A return counts when both closes are finite and positive; fewer than
    BETA_MIN_VALID_RETURNS valid returns, or no SPY variance, gives None (the caller uses simple
    alpha and counts the fallback)."""
    end = previous_trading_day(s1)
    days = [end]
    for _ in range(BETA_WINDOW_RETURNS):
        days.append(previous_trading_day(days[-1]))
    days.reverse()
    xs: list[float] = []
    ys: list[float] = []
    for p0, p1 in zip(days[:-1], days[1:]):
        n0, n1 = _pos(_get(px, p0).get("close")), _pos(_get(px, p1).get("close"))
        m0, m1 = _pos(_get(spy_px, p0).get("close")), _pos(_get(spy_px, p1).get("close"))
        if None in (n0, n1, m0, m1):
            continue
        xs.append(n1 / n0 - 1.0)
        ys.append(m1 / m0 - 1.0)
    if len(xs) < BETA_MIN_VALID_RETURNS:
        return None
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    var = sum((y - my) ** 2 for y in ys)
    if var <= 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / var


def _leg(px: dict, session: date, field: str, checkpoint: date) -> float | None:
    """One adjusted price, None when absent or dated after the checkpoint (as-of cut)."""
    if session > checkpoint:
        return None
    return _pos(_get(px, session).get(field))


def b_values(ep: dict, wait: dict, px: dict, spy_px: dict, h: int, checkpoint: date,
             beta_value: float | None = None) -> dict:
    """B_h for an episode, or the reason it has none.

    NOW sells at the adjusted open of A; WAIT at the adjusted open of t*+1 or the adjusted close
    of A+h (`wait`). B = 100 x [(P_end / O_A - 1) - (SPY_end / SPY_O_A - 1)] in percentage
    points; positive means waiting beat SPY. `b_beta` swaps the SPY leg for beta x the SPY leg
    (simple alpha when `beta_value` is None, flagged `beta_fallback`). `b_close` anchors both at
    closes (NOW at the close of A, WAIT at the close of its sale session) and is descriptive: it
    never reaches `verdict`. Status: "immature" (A+h after the checkpoint), "censored" (the
    wait window had an unread session), "unpriced" (a needed price is missing: no fallback), "ok"."""
    a, sale = ep["a"], wait["sale_session"]
    base = {"h": h, "status": None, "b": None, "b_beta": None, "b_close": None,
            "beta_fallback": beta_value is None, "t_star": wait["t_star"], "end": wait["end"]}
    if session_add(a, h) > checkpoint:
        return {**base, "status": "immature"}
    if wait["censored"]:
        return {**base, "status": "censored"}
    o_a = _leg(px, a, "open", checkpoint)
    s_o_a = _leg(spy_px, a, "open", checkpoint)
    field = wait["sale_kind"]
    p_end = _leg(px, sale, field, checkpoint)
    s_end = _leg(spy_px, sale, field, checkpoint)
    if None in (o_a, s_o_a, p_end, s_end):
        return {**base, "status": "unpriced"}
    own = p_end / o_a - 1.0
    mkt = s_end / s_o_a - 1.0
    c_a, s_c_a = _leg(px, a, "close", checkpoint), _leg(spy_px, a, "close", checkpoint)
    c_end, s_c_end = _leg(px, sale, "close", checkpoint), _leg(spy_px, sale, "close", checkpoint)
    b_close = None
    if None not in (c_a, s_c_a, c_end, s_c_end):
        b_close = _r9(100.0 * ((c_end / c_a - 1.0) - (s_c_end / s_c_a - 1.0)))
    b = _r9(100.0 * (own - mkt))
    b_beta = _r9(100.0 * (own - beta_value * mkt)) if beta_value is not None else b
    return {**base, "status": "ok", "b": b, "b_beta": b_beta, "b_close": b_close}


def grade_episodes(episodes: list[dict], replays: dict, prices: dict, spy_px: dict,
                   checkpoint: date, horizons=HORIZONS) -> list[dict]:
    """Annotate each episode with `res[h]` (the `b_values` result) for every horizon, plus `week`
    (the ISO (year, week) of S1) and `group` (one_day / multi_day, None when R(A) is not read).
    `prices` is {ticker: adjusted_prices(...)}; a ticker with none grades "unpriced"."""
    for ep in episodes:
        tk = ep["ticker"]
        px = _get(prices, tk)
        bt = beta(px, spy_px, ep["s1"]) if px else None
        ep["week"] = tuple(ep["s1"].isocalendar())[:2]
        ep["group"] = None if ep["one_day"] is None else (ONE_DAY if ep["one_day"] else MULTI_DAY)
        ep["beta"] = bt
        ep["res"] = {}
        for h in horizons:
            w = wait_outcome(ep, replays[tk], h)
            ep["res"][h] = b_values(ep, w, px, spy_px, h, checkpoint, bt)
    return episodes


def graded_rows(episodes: list[dict], h: int) -> list[dict]:
    """The episodes graded at `h` (status ok), as flat rows for `verdict`."""
    out = []
    for ep in episodes:
        r = ep["res"].get(h)
        if r and r["status"] == "ok" and ep["group"] is not None:
            out.append({"ticker": ep["ticker"], "group": ep["group"], "week": ep["week"],
                        "s1": ep["s1"], "b": r["b"], "b_beta": r["b_beta"],
                        "b_close": r["b_close"], "beta_fallback": r["beta_fallback"],
                        "dollars": ep.get("dollars")})
    return out


def status_counts(episodes: list[dict], h: int) -> dict:
    """How the episodes fell at horizon `h`: ok / immature / censored / unpriced."""
    c = Counter(_get(ep["res"], h).get("status") for ep in episodes)
    return {k: c.get(k, 0) for k in ("ok", "immature", "censored", "unpriced")}


def dollar_weighted(rows: list[dict]) -> float | None:
    """Printed only, never decisive: B weighted by each episode's position dollars at S1."""
    w = [(r["dollars"], r["b"]) for r in rows if r.get("dollars")]
    tot = sum(x for x, _ in w)
    return sum(x * b for x, b in w) / tot if tot > 0 else None


# ── the replay validation gate (V) ───────────────────────────────────────────

def _col(df, name):
    return df[name] if df is not None and name in df.columns else None


def validate_replay(sightings, signals, replays: dict, raw_frames: dict, *, as_of: date) -> dict:
    """V, as of `as_of` (rows judged after it are left out).

    Sightings validation rows: `source == cron_premarket`, `assessed` true, `price_cached` not
    true, `basis == full`, and `price` within PRICE_TOLERANCE of the as-of close of `price_session`.
    Recorded-EXIT rows for recall: those rows with tier EXIT, plus `exit_signals` EXIT rows with
    `signal_date` on or after EXIT_SIGNALS_TRUSTED_FROM whose `surfaced_at` (an aware time, read in
    ET) is in the `pre_open` phase and whose `price_at_signal` is within PRICE_TOLERANCE of the
    as-of close of the session they were judged on (the phase's `session`). One count per
    (ticker, session) per source and across both. Recall = recorded-EXIT ticker-sessions where the
    replay reads EXIT; precision = share of the replay's EXIT ticker-sessions on the sightings
    validation rows that the sightings recorded as EXIT (sightings only: the only record of "no
    EXIT"). Every row is also cut AS OF `as_of` by when it was recorded (`session_date`, `signal_date`,
    the ET date of `surfaced_at`) and by the session it judges, before any price check, so a late
    run reproduces the checkpoint. V is met when recall >= EXIT_FLICKER_REPLAY_MIN_AGREEMENT over at least
    EXIT_FLICKER_REPLAY_MIN_EXIT_DAYS recorded days AND precision >= EXIT_FLICKER_REPLAY_MIN_AGREEMENT;
    no replay EXIT on any validation row leaves precision unmeasured and V NOT MET. Ticker-sessions
    that are frozen-and-held in the replay (R read the frozen post-sale position while the journal
    holds a re-buy, so the live row judged a different position) are left out of recall, precision and
    the disagreements; `frozen_held_left_out` counts them (distinct recorded EXIT keys, validation rows).
    Late-logged sessions are left out the same way (owner decision 2026-12-30, tightened by F1): a
    recorded exit_signals EXIT is set aside only when ALL hold: (a) the journal has a trade dated the
    judged session (`traded_on_t`); (b) its recorded `pnl_pct` is more than PNL_MATCH_TOLERANCE_PP from
    the journal position's (`avg`) P&L at the recorded price; (c) it MATCHES, within the same
    tolerance, the P&L at the recorded price of the journal position built from the trades dated
    before that session (`avg_before_t`): the live row judged the position from before that trade.
    A key is set aside when ANY recorded row of it qualifies on (b) and (c); a missing `avg_before_t`
    never sets aside. The key leaves recall, precision and the sightings validation row too;
    `late_logged_left_out` counts them and `late_logged_keys` lists the (ticker, session) pairs so
    each can be checked by hand. A mismatch with no same-day trade (a split / price-scaling fault), or
    one that matches neither position (a stored-avg drift or split fault on a trade day), still counts
    against the replay."""
    excluded = {"sightings_rows": 0, "sightings_unclean": 0, "signals_rows": 0,
                "signals_not_exit_or_early": 0, "signals_naive_or_unparseable": 0,
                "signals_not_pre_open": 0, "signals_price_off": 0, "after_as_of": 0}
    val: dict[tuple, bool] = {}        # sightings validation (ticker, session) -> recorded EXIT?
    rec_sight: set = set()
    if sightings is not None and len(sightings):
        for _, r in sightings.iterrows():
            excluded["sightings_rows"] += 1
            if str(r.get("source", "")).strip() != "cron_premarket" \
                    or not _truthy(r.get("assessed")) or _truthy(r.get("price_cached")) \
                    or str(r.get("basis", "")).strip() != "full":
                excluded["sightings_unclean"] += 1
                continue
            sess, tk = _to_date(r.get("price_session")), _norm_ticker(r.get("ticker"))
            seen_on = _to_date(r.get("session_date"))
            # the as-of cut first, by the session judged AND by when the row was recorded
            if (sess is not None and sess > as_of) or (seen_on is not None and seen_on > as_of):
                excluded["after_as_of"] += 1
                continue
            price = _pos(r.get("price"))
            ref = asof_close(raw_frames.get(tk), sess) if sess else None
            if sess is None or price is None or ref is None \
                    or abs(price / ref - 1.0) > PRICE_TOLERANCE:
                excluded["sightings_unclean"] += 1
                continue
            val[(tk, sess)] = val.get((tk, sess), False) or str(r.get("tier", "")).strip() == EXIT
    rec_sight = {k for k, v in val.items() if v}
    rec_sig: set = set()
    sig_pnl: dict[tuple, list] = {}    # (ticker, session) -> [(recorded pnl_pct, price_at_signal)]
    if signals is not None and len(signals):
        for _, r in signals.iterrows():
            excluded["signals_rows"] += 1
            sd = _to_date(r.get("signal_date"))
            if str(r.get("signal_type", "")).strip().upper() != "EXIT" or sd is None \
                    or sd < EXIT_SIGNALS_TRUSTED_FROM:
                excluded["signals_not_exit_or_early"] += 1
                continue
            when = _aware_et(r.get("surfaced_at"))
            if when is None:
                excluded["signals_naive_or_unparseable"] += 1
                continue
            if sd > as_of or when.date() > as_of:        # recorded after the checkpoint
                excluded["after_as_of"] += 1
                continue
            ph = session_phase.phase(when)
            if ph["phase"] != session_phase.PRE_OPEN or ph["session"] is None:
                excluded["signals_not_pre_open"] += 1
                continue
            tk, sess = _norm_ticker(r.get("ticker")), ph["session"]
            if sess > as_of:
                excluded["after_as_of"] += 1
                continue
            price = _pos(r.get("price_at_signal"))
            ref = asof_close(raw_frames.get(tk), sess)
            if price is None or ref is None or abs(price / ref - 1.0) > PRICE_TOLERANCE:
                excluded["signals_price_off"] += 1
                continue
            rec_sig.add((tk, sess))
            sig_pnl.setdefault((tk, sess), []).append((_f(r.get("pnl_pct")), price))
    # a frozen-and-held session (a re-buy inside a post-sale freeze): R read the FROZEN position but the
    # live 08:00 row judged the RE-BOUGHT one, so the two are not comparable and the session counts for
    # or against the replay in neither recall nor precision
    def frozen_held(key):
        e = replays.get(key[0], {}).get(key[1])
        return bool(e) and e.get("frozen") is True and e.get("held") is True

    rec_before = {k for k, v in val.items() if v} | rec_sig
    n_rec = sum(1 for k in rec_before if frozen_held(k))
    drop_val = [k for k in val if frozen_held(k)]
    for k in drop_val:
        del val[k]
    rec_sight = {k for k in rec_sight if not frozen_held(k)}
    rec_sig = {k for k in rec_sig if not frozen_held(k)}

    # a late-logged trade: the owner logged a trade dated the judged session AFTER the live 08:00 row ran,
    # so the journal the replay reads is not the position the row judged. All three are needed: a journal
    # trade dated that session, a recorded P&L that does not match the journal position's, AND one that
    # matches the position built from the trades before that session (else it may be a drift / split fault)
    def late_logged(key):
        e = replays.get(key[0], {}).get(key[1])
        if not e or e.get("traded_on_t") is not True:
            return False
        avg = _f(e.get("avg"))
        before = _f(e.get("avg_before_t"))
        if avg is None or avg <= 0 or before is None or before <= 0:
            return False
        return any(pnl is not None
                   and round(abs((price / avg - 1.0) * 100.0 - pnl), 9) > PNL_MATCH_TOLERANCE_PP
                   and round(abs((price / before - 1.0) * 100.0 - pnl), 9) <= PNL_MATCH_TOLERANCE_PP
                   for pnl, price in sig_pnl.get(key, ()))

    ll_recorded = {k for k in rec_sight | rec_sig if late_logged(k)}
    ll_val = [k for k in val if late_logged(k)]
    for k in ll_val:
        del val[k]
    rec_sight -= ll_recorded
    rec_sig -= ll_recorded
    recorded = rec_sight | rec_sig

    def replay_tier(key):
        return _tier(replays.get(key[0], {}), key[1])

    def hits(keys):
        return sum(1 for k in keys if replay_tier(k) == EXIT)

    recall_n = len(recorded)
    recall_hits = hits(recorded)
    recall = recall_hits / recall_n if recall_n else None
    replay_exit_on_val = [k for k in val if replay_tier(k) == EXIT]
    prec_n = len(replay_exit_on_val)
    prec_hits = sum(1 for k in replay_exit_on_val if val[k])
    precision = prec_hits / prec_n if prec_n else None
    recall_ok = recall is not None and recall_n >= EXIT_FLICKER_REPLAY_MIN_EXIT_DAYS \
        and recall >= EXIT_FLICKER_REPLAY_MIN_AGREEMENT
    prec_ok = precision is not None and precision >= EXIT_FLICKER_REPLAY_MIN_AGREEMENT
    disagreements = (
        [{"kind": "recorded EXIT, replay " + str(replay_tier(k)), "ticker": k[0], "session": k[1]}
         for k in sorted(recorded) if replay_tier(k) != EXIT]
        + [{"kind": "replay EXIT, recorded not EXIT", "ticker": k[0], "session": k[1]}
           for k in sorted(replay_exit_on_val) if not val[k]])
    return {
        "met": bool(recall_ok and prec_ok), "recall_ok": bool(recall_ok), "precision_ok": bool(prec_ok),
        "recall": recall, "recall_n": recall_n, "recall_hits": recall_hits,
        "recall_by_source": {"sightings": (len(rec_sight), hits(rec_sight)),
                             "exit_signals": (len(rec_sig), hits(rec_sig))},
        "precision": precision, "precision_n": prec_n, "precision_hits": prec_hits,
        "precision_measured": prec_n > 0, "validation_rows": len(val),
        "recorded": sorted(recorded), "disagreements": disagreements, "excluded": excluded,
        "frozen_held_left_out": {"recorded_exit": n_rec, "validation_rows": len(drop_val)},
        "late_logged_left_out": {"recorded_exit": len(ll_recorded), "validation_rows": len(ll_val)},
        "late_logged_keys": sorted(ll_recorded),
    }


def _aware_et(v) -> datetime | None:
    """`v` as an aware ET datetime, or None when it is naive or unparseable (a naive time cannot
    be placed on the ET clock, so its phase would be a guess)."""
    if v is None:
        return None
    try:
        ts = pd.Timestamp(v if not isinstance(v, str) else v.strip())
    except (TypeError, ValueError):
        return None
    if pd.isna(ts) or ts.tzinfo is None:
        return None
    return ts.to_pydatetime().astimezone(ET)


def surfaced_hour_distribution(signals) -> dict:
    """{ET hour: rows} of the `surfaced_at` of every EXIT `exit_signals` row (aware times only),
    so the script prints the pre-open / intraday split instead of assuming it."""
    out: Counter = Counter()
    if signals is None or len(signals) == 0:
        return {}
    for _, r in signals.iterrows():
        if str(r.get("signal_type", "")).strip().upper() != "EXIT":
            continue
        w = _aware_et(r.get("surfaced_at"))
        if w is not None:
            out[w.hour] += 1
    return dict(sorted(out.items()))


# ── intraday flips (a lower bound; no threshold rides on it) and Q2 ──────────

LOWER_BOUND_LINE = ("observed in {x} of {y} EXIT-touched sessions; a lower bound — builds "
                    "sample the day at ~2–6 points; no continuous record exists.")


def intraday_flips(sightings, signals, *, as_of: date) -> dict:
    """Descriptive. From SIGHTINGS_START, per (ticker, session X): an EXIT-touched session is one
    where any assessed read recorded in X, or the close-basis `cron_premarket` read OF X, is EXIT.
    Each non-premarket assessed read in X is compared with BOTH brackets that exist: the opening
    bracket (the `cron_premarket` read recorded in X, `session_date` = X) and the closing bracket
    (the next session's `cron_premarket` read, `price_session` = X). A flip is a disagreement about
    EXIT with either. Rows recorded after `as_of` are left out, so a closing bracket after the
    checkpoint does not exist. Before SIGHTINGS_START the only figure is `exit_signals` EXIT rows
    first surfaced in a phase other than pre-open with no pre-open EXIT row for the name on the next
    session (it depends on when the owner visited). Returns {"touched", "flips", "with_intraday",
    "both_brackets", "line", "early_intraday_only", "early_total"}."""
    touched: set = set()
    flips: set = set()
    with_intraday: set = set()
    both: set = set()
    if sightings is not None and len(sightings):
        opening: dict = {}
        closing: dict = {}
        intra: dict = {}
        anyexit: set = set()
        for _, r in sightings.iterrows():
            sd, tk = _to_date(r.get("session_date")), _norm_ticker(r.get("ticker"))
            if sd is None or sd > as_of or not _truthy(r.get("assessed")):
                continue
            is_exit = str(r.get("tier", "")).strip() == EXIT
            src = str(r.get("source", "")).strip()
            if src == "cron_premarket":
                opening[(tk, sd)] = opening.get((tk, sd), False) or is_exit
                ps = _to_date(r.get("price_session"))
                if ps is not None:
                    closing[(tk, ps)] = closing.get((tk, ps), False) or is_exit
                    if is_exit:
                        anyexit.add((tk, ps))
            else:
                intra.setdefault((tk), {}).setdefault(sd, []).append(is_exit)
            if is_exit:
                anyexit.add((tk, sd))
        touched = set(anyexit)
        for tk, by_day in intra.items():
            for sd, reads in by_day.items():
                key = (tk, sd)
                with_intraday.add(key)
                brackets = [b[key] for b in (opening, closing) if key in b]
                if len(brackets) == 2:
                    both.add(key)
                if any(e != b for e in reads for b in brackets):
                    flips.add(key)
    pre_open: set = set()
    intraday: list = []
    if signals is not None and len(signals):
        for _, r in signals.iterrows():
            sd = _to_date(r.get("signal_date"))
            if str(r.get("signal_type", "")).strip().upper() != "EXIT" or sd is None \
                    or sd >= SIGHTINGS_START or sd > as_of:
                continue
            w = _aware_et(r.get("surfaced_at"))
            if w is None:
                continue
            tk = _norm_ticker(r.get("ticker"))
            if session_phase.phase(w)["phase"] == session_phase.PRE_OPEN:
                pre_open.add((tk, sd))
            else:
                intraday.append((tk, sd))
    only = [k for k in intraday if (k[0], next_session(k[1])) not in pre_open]
    return {"touched": len(touched), "flips": len(flips), "with_intraday": len(with_intraday),
            "both_brackets": len(both),
            "line": LOWER_BOUND_LINE.format(x=len(flips), y=len(touched)),
            "early_intraday_only": len(only), "early_total": len(intraday)}


def recorded_episode_starts(recorded) -> list:
    """The recorded-EXIT (ticker, session) pairs that start an episode: no recorded EXIT for the
    same ticker in the QUIET_LOOKBACK_SESSIONS sessions before it (sorted)."""
    rec = set(recorded)
    out = []
    for tk, s in sorted(rec):
        p, quiet = s, True
        for _ in range(QUIET_LOOKBACK_SESSIONS):
            p = previous_trading_day(p)
            if (tk, p) in rec:
                quiet = False
                break
        if quiet:
            out.append((tk, s))
    return out


PRE_FINDING_29 = "pre-11-01 (finding #29 era)"


def q2_recorded(sightings, signals, *, as_of: date) -> list[dict]:
    """The recorded EXIT calls Q2 starts from (plan §3: "a pre-open `exit_signals` EXIT or a
    `cron_premarket` EXIT sighting"), NOT V's price-checked subset: `cron_premarket` assessed EXIT
    sightings (session = `price_session`) and `exit_signals` EXIT rows with `signal_date` on or
    after WINDOW_START whose aware `surfaced_at` is pre-open (session = the phase's session), no
    price filter. One entry per (ticker, session): {"ticker", "session", "source" (sorted tuple of
    "sightings" / "exit_signals"), "era" (PRE_FINDING_29 when the only source is an `exit_signals`
    row dated before EXIT_SIGNALS_TRUSTED_FROM, else None)}. Rows recorded or judged after `as_of`
    are left out."""
    found: dict = {}

    def add(key, source, early):
        e = found.setdefault(key, {"sources": set(), "early_only": True})
        e["sources"].add(source)
        e["early_only"] = e["early_only"] and early

    if sightings is not None and len(sightings):
        for _, r in sightings.iterrows():
            sess, seen_on = _to_date(r.get("price_session")), _to_date(r.get("session_date"))
            if str(r.get("source", "")).strip() != "cron_premarket" or not _truthy(r.get("assessed")) \
                    or str(r.get("tier", "")).strip() != EXIT or sess is None:
                continue
            if sess > as_of or (seen_on is not None and seen_on > as_of):
                continue
            add((_norm_ticker(r.get("ticker")), sess), "sightings", False)
    if signals is not None and len(signals):
        for _, r in signals.iterrows():
            sd = _to_date(r.get("signal_date"))
            if str(r.get("signal_type", "")).strip().upper() != "EXIT" or sd is None \
                    or sd < WINDOW_START or sd > as_of:
                continue
            when = _aware_et(r.get("surfaced_at"))
            if when is None or when.date() > as_of:
                continue
            ph = session_phase.phase(when)
            if ph["phase"] != session_phase.PRE_OPEN or ph["session"] is None or ph["session"] > as_of:
                continue
            add((_norm_ticker(r.get("ticker")), ph["session"]), "exit_signals",
                sd < EXIT_SIGNALS_TRUSTED_FROM)
    return [{"ticker": k[0], "session": k[1], "source": tuple(sorted(v["sources"])),
             "era": PRE_FINDING_29 if v["early_only"] else None}
            for k, v in sorted(found.items())]


def q2_rows(trades: pd.DataFrame, recorded: list[dict], raw_frames: dict, adj: dict, spy_px: dict,
            replays: dict, checkpoint: date) -> list[dict]:
    """Q2, descriptive (no verdict): the owner's SELLs ET-dated on the action session A of a
    recorded episode. `recorded` is `q2_recorded` output; an episode starts at an entry with no
    recorded EXIT for the name in the 5 sessions before it; A is the next session. Per sale:
    shares, % of the position sold (shares held after the trades dated on or before the recorded
    session), the fill vs the as-of close of A in percent, the alpha of the name vs SPY from the
    adjusted open of A to the adjusted close of A+h for h in HORIZONS (None when immature or
    unpriced), the replay's group (one_day / multi_day / None), and the recorded call's `source`
    and `era`. `trades` is `prepare_trades` output."""
    meta = {(r["ticker"], r["session"]): r for r in recorded}
    rows: list[dict] = []
    for tk, s in recorded_episode_starts(list(meta)):
        a = next_session(s)
        if a > checkpoint:
            continue
        mine = trades[trades["_tk"] == tk]
        held_after = _position(mine[mine["_day"] <= s], tk)
        sells = mine[(mine["_day"] == a) & mine["_act"].str.contains("SELL")
                     & ~mine["_act"].str.contains("SPLIT")]
        if sells.empty:
            continue
        ta = _tier(replays.get(tk, {}), a)
        group = None if ta is None else (MULTI_DAY if ta == EXIT else ONE_DAY)
        close_a = asof_close(raw_frames.get(tk), a)
        px = _get(adj, tk)
        for _, sr in sells.iterrows():
            sh, fill = _pos(sr.get("shares")), _pos(sr.get("price"))
            row = {"ticker": tk, "session": s, "a": a, "group": group, "shares": sh,
                   "source": meta[(tk, s)]["source"], "era": meta[(tk, s)]["era"],
                   "pct_sold": (100.0 * sh / held_after[1]) if sh and held_after else None,
                   "fill_vs_close_pct": (100.0 * (fill / close_a - 1.0)) if fill and close_a else None,
                   "alpha": {}}
            for h in HORIZONS:
                end = session_add(a, h)
                o_a, s_o = _leg(px, a, "open", checkpoint), _leg(spy_px, a, "open", checkpoint)
                c_e, s_c = _leg(px, end, "close", checkpoint), _leg(spy_px, end, "close", checkpoint)
                row["alpha"][h] = (None if None in (o_a, s_o, c_e, s_c) else
                                   100.0 * ((c_e / o_a - 1.0) - (s_c / s_o - 1.0)))
            rows.append(row)
    return rows


# ── the pre-registered verdict ───────────────────────────────────────────────

def _med(rows: list[dict], key: str = "b") -> float | None:
    return _r9(median(r[key] for r in rows)) if rows else None


def _mean(rows: list[dict], key: str = "b") -> float | None:
    return _r9(sum(r[key] for r in rows) / len(rows)) if rows else None


def _busiest(rows: list[dict], key) -> list:
    c = Counter(key(r) for r in rows)
    if not c:
        return []
    top = max(c.values())
    return sorted(k for k, n in c.items() if n == top)


def verdict(rows10: list[dict], rows20: list[dict], v: dict) -> dict:
    """The pre-registered outcome from the rows graded at EXIT_FLICKER_READ_HORIZON (`rows10`)
    and EXIT_FLICKER_READ_CONFIRM_HORIZON (`rows20`) (the `graded_rows` shape) and the V result.

    Evaluated in this order. V not met: REPLAY NOT VALIDATED. C1 not met (floors): NOT ENOUGH DATA,
    and no other criterion is judged. Median B_10 <= 0.0: KEEP AS IS. C1-C4 all met: PROPOSE
    PERSISTENCE. Otherwise KEEP MEASURING. All comparisons are on figures rounded to 9 places.
    Floors reuse GATE_LEDGER_FIRM_CALLS / _MIN_CALLS / _MIN_TICKERS: at least FIRM episodes in
    total, at least MIN_CALLS one-day and MIN_CALLS multi-day, at least MIN_TICKERS distinct
    tickers in each group. C2: pooled median B_10 >= EXIT_FLICKER_READ_MARGIN_PP (inclusive) and
    mean strictly > 0. C3: median B_20 > 0 with at least FIRM episodes (below that NOT ENOUGH
    DATA, (b) unreachable). C4: median B_10 > 0 with the busiest ISO week removed (each tied week
    in turn), with the beta-adjusted B, and with the busiest ticker removed (each tied ticker in
    turn). Returns {"outcome", "c1".."c4", "median10", "mean10", ...}."""
    one = [r for r in rows10 if r["group"] == ONE_DAY]
    multi = [r for r in rows10 if r["group"] == MULTI_DAY]
    c1 = {
        "n_total": len(rows10), "n_one": len(one), "n_multi": len(multi),
        "tickers_one": len({r["ticker"] for r in one}), "tickers_multi": len({r["ticker"] for r in multi}),
    }
    c1["met"] = bool(v["met"] and c1["n_total"] >= GATE_LEDGER_FIRM_CALLS
                     and c1["n_one"] >= GATE_LEDGER_MIN_CALLS and c1["n_multi"] >= GATE_LEDGER_MIN_CALLS
                     and c1["tickers_one"] >= GATE_LEDGER_MIN_TICKERS
                     and c1["tickers_multi"] >= GATE_LEDGER_MIN_TICKERS)
    out = {"c1": c1, "median10": _med(rows10), "mean10": _mean(rows10),
           "median10_one": _med(one), "median10_multi": _med(multi),
           "c2": None, "c3": None, "c4": None}
    if not v["met"]:
        out["outcome"] = NOT_VALIDATED
        return out
    if not c1["met"]:
        out["outcome"] = NOT_ENOUGH
        return out
    med, mean = out["median10"], out["mean10"]
    out["c2"] = {"met": bool(med >= EXIT_FLICKER_READ_MARGIN_PP and mean > 0)}
    if len(rows20) < GATE_LEDGER_FIRM_CALLS:
        out["c3"] = {"status": NOT_ENOUGH, "n": len(rows20), "median": _med(rows20), "met": False}
    else:
        m20 = _med(rows20)
        out["c3"] = {"status": "MET" if m20 > 0 else "NOT MET", "n": len(rows20),
                     "median": m20, "met": m20 > 0}
    weeks = _busiest(rows10, lambda r: r["week"])
    tickers = _busiest(rows10, lambda r: r["ticker"])

    def pos(rs, key="b"):
        m = _med(rs, key)
        return m is not None and m > 0

    wk = [(w, pos([r for r in rows10 if r["week"] != w])) for w in weeks]
    tk = [(t, pos([r for r in rows10 if r["ticker"] != t])) for t in tickers]
    bt = pos(rows10, "b_beta")
    out["c4"] = {"week": wk, "ticker": tk, "beta": bt,
                 "beta_fallbacks": sum(1 for r in rows10 if r["beta_fallback"]),
                 "met": bool(wk and tk and all(ok for _, ok in wk) and all(ok for _, ok in tk) and bt)}
    if med <= 0.0:
        out["outcome"] = KEEP
    elif out["c2"]["met"] and out["c3"]["met"] and out["c4"]["met"]:
        out["outcome"] = PROPOSE
    else:
        out["outcome"] = MEASURE
    return out


# ── counted reads and the printed lines ──────────────────────────────────────

def next_counted_read(today: date) -> date | None:
    return next((d for d in COUNTED_READS if d >= today), None)


def validate_counted_read(counted_read: date | None, today: date, confirming: bool) -> str | None:
    """An error message for a bad `--counted-read` / `--confirming-read` combination, else None.

    The checkpoint must be one of COUNTED_READS and not in the future (the run is evaluated AS OF
    it, so a late run reproduces it). `--confirming-read` needs a counted read dated after the
    first checkpoint (the decision read is the earliest)."""
    if confirming and counted_read is None:
        return "--confirming-read needs --counted-read YYYY-MM-DD (the confirming read's checkpoint)."
    if counted_read is None:
        return None
    listed = ", ".join(str(d) for d in COUNTED_READS)
    if counted_read not in COUNTED_READS:
        return (f"--counted-read {counted_read} is not a pre-set counted read; the checkpoints "
                f"are: {listed}.")
    if counted_read > today:
        return (f"--counted-read {counted_read} is in the future (today is {today}); a "
                "checkpoint can only be read on or after its date.")
    if confirming and counted_read <= COUNTED_READS[0]:
        return (f"--confirming-read: {counted_read} is not after the first counted read "
                f"({COUNTED_READS[0]}), which is the decision read, so it cannot be the "
                "confirming read.")
    return None


def population_ok(since, ticker) -> bool:
    """True only for the default window: no `--since`, no `--ticker`."""
    return since is None and not ticker


def run_kind(counted_read: date | None, *, confirming: bool = False, validate_only: bool = False,
             population: bool = True) -> str:
    if validate_only:
        return "validate-only"
    if not population:
        return "figures only"
    if counted_read is None:
        return "informational"
    return f"counted read {counted_read}" + (", confirming" if confirming else "")


def header_lines(today: date, *, counted_read: date | None, checkpoint: date, coverage: dict,
                 validate_only: bool = False, population: bool = True,
                 confirming: bool = False) -> list[str]:
    """The header: pre-registration pointer, run kind, checkpoint, coverage counts."""
    lines = [
        f"ExitSignalFlicker readout (read-only), run {today}",
        "Pre-registered in docs/plans/exit-signal-flicker.md (2026-12-16). A pass wires NOTHING: it "
        "only licenses a design (planner, the owner's decision, an Opus-reviewed build).",
        f"Run kind: {run_kind(counted_read, confirming=confirming, validate_only=validate_only, population=population)}"
        f". Evaluated AS OF {checkpoint}: no bar, trade, sighting or signal after it.",
        "Counted reads: " + ", ".join(str(d) for d in COUNTED_READS)
        + f" (sunset {SUNSET_READ}; 2027-02-15 is a holiday: run on or after it)."
        + (f" Next checkpoint on or after today: {next_counted_read(today)}."
           if next_counted_read(today) else " No checkpoint is left (the question has sunset)."),
    ]
    if not population and not validate_only:
        lines.append("FIGURES ONLY run (--since / --ticker): not the pre-registered population, no verdict.")
    elif counted_read is not None and not validate_only:
        lines.append('This read counts only if it is listed under CLAUDE.md "Dated gates" and the '
                     "question is still open. The script can't check either.")
    elif not validate_only:
        lines.append("INFORMATIONAL run (no --counted-read): nothing printed below counts.")
    lines.append("Coverage: " + ", ".join(f"{k} {v}" for k, v in coverage.items()))
    return lines


def validation_lines(v: dict, *, hours: dict | None = None) -> list[str]:
    """The V block with the disagreement list."""
    def pct(x):
        return "n/a" if x is None else f"{x * 100:.1f}%"
    s, e = v["recall_by_source"]["sightings"], v["recall_by_source"]["exit_signals"]
    lines = [
        f"REPLAY VALIDATION (V): {'MET' if v['met'] else 'NOT MET'}",
        f"  recall {pct(v['recall'])} ({v['recall_hits']}/{v['recall_n']} recorded EXIT ticker-sessions; "
        f"needs >= {EXIT_FLICKER_REPLAY_MIN_AGREEMENT:.2f} over >= {EXIT_FLICKER_REPLAY_MIN_EXIT_DAYS}): "
        f"{'ok' if v['recall_ok'] else 'not met'}",
        f"    by source: sightings {s[1]}/{s[0]}, exit_signals (pre-open, from {EXIT_SIGNALS_TRUSTED_FROM}) {e[1]}/{e[0]}",
        ("  precision " + pct(v["precision"]) + f" ({v['precision_hits']}/{v['precision_n']} replay EXIT "
         f"sessions on {v['validation_rows']} sightings validation rows were recorded EXIT; needs >= "
         f"{EXIT_FLICKER_REPLAY_MIN_AGREEMENT:.2f}): {'ok' if v['precision_ok'] else 'not met'}"
         if v["precision_measured"] else
         f"  precision UNMEASURED (the replay shows no EXIT on any of {v['validation_rows']} sightings "
         "validation rows): V is NOT MET"),
        "  rows left out: " + ", ".join(f"{k} {n}" for k, n in v["excluded"].items()),
    ]
    fh = v.get("frozen_held_left_out")
    if fh is not None:
        lines.append("  frozen-and-held sessions left out (a re-buy inside a post-sale freeze; the live row "
                     f"judged the re-bought position): recorded EXIT {fh['recorded_exit']}, "
                     f"sightings validation rows {fh['validation_rows']}")
    ll = v.get("late_logged_left_out")
    if ll is not None:
        lines.append("  late-logged trades left out (a journal trade dated the judged session and a recorded "
                     "P&L that matches the position before that trade and not the journal position's "
                     f"(tolerance {PNL_MATCH_TOLERANCE_PP:g} pp); the live row judged the position before "
                     "the trade was logged): "
                     f"recorded EXIT {ll['recorded_exit']}, sightings validation rows {ll['validation_rows']}")
        for tk_, sess_ in v.get("late_logged_keys", ()):
            lines.append(f"    {tk_:<7} {sess_}  late-logged (set aside)")
    if hours is not None:
        lines.append("  exit_signals EXIT rows by surfaced_at ET hour: "
                     + (", ".join(f"{h:02d}h {n}" for h, n in hours.items()) or "none"))
    lines.append(f"  disagreements ({len(v['disagreements'])}):")
    for d in v["disagreements"]:
        lines.append(f"    {d['ticker']:<7} {d['session']}  {d['kind']}")
    return lines


def q1_lines(episodes: list[dict], recorded_only: int | None = None) -> list[str]:
    b = run_length_buckets(episodes)
    lines = ["Q1 RUN LENGTH of replayed episodes (descriptive): "
             + ", ".join(f"{k} session(s) {n}" for k, n in b.items())]
    if recorded_only is not None:
        lines.append(f"  recorded-only count of EXIT episodes (for comparison): {recorded_only}")
    n_one = sum(1 for e in episodes if e["one_day"] is True and e["next_tier"] == "TRIM")
    lines.append(f"  one-day episodes whose next read was TRIM (B ignores the TRIM): {n_one}")
    return lines


def _fmt(x) -> str:
    return "  n/a " if x is None else f"{x:+6.2f}"


def table_lines(episodes: list[dict]) -> list[str]:
    """The primary table (descriptive): per group and horizon, n, tickers, median and mean B,
    beta-adjusted median, leave-the-busiest-week-out median, and the close-anchored median
    (printed beside, decides nothing)."""
    lines = ["B TABLE (percentage points of the position; positive = waiting beat SPY)"]
    for label, pick in (("one-day", lambda r: r["group"] == ONE_DAY),
                        ("multi-day", lambda r: r["group"] == MULTI_DAY),
                        ("all (pooled)", lambda r: True)):
        for h in HORIZONS:
            rows = [r for r in graded_rows(episodes, h) if pick(r)]
            wk = _busiest(rows, lambda r: r["week"])
            lw = _med([r for r in rows if wk and r["week"] != wk[0]]) if rows else None
            closes = [r for r in rows if r["b_close"] is not None]
            lines.append(
                f"  {label:<13} h={h:<3} n {len(rows):<3} tickers {len({r['ticker'] for r in rows}):<3} "
                f"median {_fmt(_med(rows))} mean {_fmt(_mean(rows))} beta-adj median "
                f"{_fmt(_med(rows, 'b_beta'))} without busiest week {_fmt(lw)} "
                f"close-anchored median {_fmt(_med(closes, 'b_close'))}"
                + ("  (informational horizon)" if h == INFO_HORIZON else ""))
        dw = dollar_weighted([r for r in graded_rows(episodes, EXIT_FLICKER_READ_HORIZON) if pick(r)])
        lines.append(f"  {label:<13} dollar-weighted B at h={EXIT_FLICKER_READ_HORIZON} (printed only): "
                     + ("n/a" if dw is None else f"{dw:+.2f}"))
    return lines


def criteria_lines(res: dict) -> list[str]:
    """C1-C4. When V is not met or the floors are not met, nothing past C1 is judged, and the
    floors line never reads NOT MET (it reads NOT ENOUGH DATA)."""
    c1 = res["c1"]
    lines = [
        f"C1 floors (matured at {EXIT_FLICKER_READ_HORIZON}): total {c1['n_total']} (>= {GATE_LEDGER_FIRM_CALLS}), "
        f"one-day {c1['n_one']} / multi-day {c1['n_multi']} (each >= {GATE_LEDGER_MIN_CALLS}), tickers "
        f"{c1['tickers_one']} / {c1['tickers_multi']} (each >= {GATE_LEDGER_MIN_TICKERS})",
    ]
    if res["outcome"] == NOT_VALIDATED:
        return lines + ["  not judged: the replay is not validated (V)"]
    if res["outcome"] == NOT_ENOUGH:
        return lines + [f"  {NOT_ENOUGH}: floors unmet; C2-C4 not judged"]
    c2, c3, c4 = res["c2"], res["c3"], res["c4"]
    lines.append(f"  C1: MET. median B_{EXIT_FLICKER_READ_HORIZON} {res['median10']:+.2f} pp, mean "
                 f"{res['mean10']:+.2f} (one-day median {_fmt(res['median10_one']).strip()}, multi-day "
                 f"{_fmt(res['median10_multi']).strip()}; descriptive)")
    lines.append(f"  C2: {'MET' if c2['met'] else 'NOT MET'} (median >= {EXIT_FLICKER_READ_MARGIN_PP:g} pp "
                 "inclusive and mean > 0, pooled)")
    lines.append(f"  C3: {c3['status']} (median B_{EXIT_FLICKER_READ_CONFIRM_HORIZON} "
                 f"{_fmt(c3['median']).strip()} over {c3['n']}; needs > 0 over >= {GATE_LEDGER_FIRM_CALLS})")
    lines.append(f"  C4: {'MET' if c4['met'] else 'NOT MET'} (median stays > 0: without the busiest week "
                 f"{[(f'{w[0]}-W{w[1]:02d}', ok) for w, ok in c4['week']]}; beta-adjusted {c4['beta']} "
                 f"({c4['beta_fallbacks']} simple-alpha fallbacks); without the busiest ticker "
                 f"{[(t, ok) for t, ok in c4['ticker']]})")
    return lines


def verdict_lines(res: dict, *, counted_read: date | None, confirming: bool, population: bool,
                  validate_only: bool = False, v_met: bool | None = None) -> list[str]:
    """The closing lines; the LAST line is the pre-registered verdict line, exactly
    `VERDICT (<run kind>, close-basis): <outcome>`.

    `--validate-only` prints only whether the replay validated. A non-default population prints
    "no verdict". A run with no counted read prints INFORMATIONAL (the outcome it would have is
    shown on a separate line, never as the verdict). NOT ENOUGH DATA never prints as KEEP or NOT
    MET. On a counted read the outcome's consequence for the question is stated first."""
    kind = run_kind(counted_read, confirming=confirming, validate_only=validate_only, population=population)
    if validate_only:
        return [f"VERDICT ({kind}, close-basis): REPLAY {'VALIDATED' if v_met else 'NOT VALIDATED'} (validate-only)"]
    if not population:
        return [f"VERDICT ({kind}, close-basis): {NO_VERDICT_LINE}"]
    outcome = res["outcome"]
    lines: list[str] = []
    if counted_read is None:
        lines.append(f"Outcome if this were a counted read: {outcome}")
        outcome = INFORMATIONAL
    elif outcome == NOT_VALIDATED:
        lines.append("The replay did not validate, so this read is not counted.")
    else:
        lines += _consequence_lines(outcome, counted_read, confirming)
    return lines + [f"VERDICT ({kind}, close-basis): {outcome}"]


def _consequence_lines(outcome: str, counted_read: date, confirming: bool) -> list[str]:
    sunset = counted_read >= SUNSET_READ
    if outcome == KEEP:
        return ["KEEP AS IS closes the question (no persistence requirement); reopening needs a fresh "
                "pre-registration."]
    if outcome == PROPOSE:
        if sunset and not confirming:
            return [f"No counted read is left after the {SUNSET_READ} sunset to confirm it, so under the "
                    "pre-registration it cannot license a change; whether to pre-register a new read is "
                    "the owner's call."]
        if confirming:
            return ["(b) again at the confirming read: the pass is confirmed. It licenses DESIGNING a "
                    "persistence requirement (planner, the owner's decision, an Opus-reviewed build). "
                    "It switches nothing on."]
        return ["(b): needs the confirming read, (b) again on the cumulative sample at the next counted "
                "read, before it licenses a design. It switches nothing on."]
    if confirming:
        return ["The earlier (b) is not confirmed: this closes the question as KEEP (no change)."]
    if sunset:
        return [f"Still not shown at the sunset read ({SUNSET_READ}): the question closes as KEEP "
                "(not shown; no change)."]
    if outcome == NOT_ENOUGH:
        return ["NOT ENOUGH DATA: the floors are unmet, so the question stays open to the next counted read."]
    return ["KEEP MEASURING: the question stays open to the next counted read."]


def q2_lines(rows: list[dict]) -> list[str]:
    """The Q2 table (descriptive, n printed, no verdict)."""
    lines = [f"Q2 THE OWNER'S SALES ON THE ACTION SESSION of a recorded EXIT episode (descriptive; n = {len(rows)}, no verdict)"]
    for g in (ONE_DAY, MULTI_DAY, None):
        rs = [r for r in rows if r["group"] == g]
        if not rs:
            continue
        lines.append(f"  group {g or 'unknown'}: n {len(rs)}")
    for r in rows:
        al = "  ".join(f"a{h}={'n/a' if r['alpha'].get(h) is None else format(r['alpha'][h], '+.1f')}"
                       for h in HORIZONS)
        pct = "n/a" if r["pct_sold"] is None else f"{r['pct_sold']:.0f}%"
        fill = "n/a" if r["fill_vs_close_pct"] is None else f"{r['fill_vs_close_pct']:+.1f}%"
        src = "+".join(r["source"]) if r.get("source") else "unknown"
        era = f", {r['era']}" if r.get("era") else ""
        lines.append(f"  {r['ticker']:<7} {r['a']} sold {pct} fill vs close {fill} {al} ({r['group'] or 'unknown'}; "
                     f"recorded by {src}{era})")
    return lines

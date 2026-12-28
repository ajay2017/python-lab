"""
Held-position deterioration exit — the missing middle layer between "Hold" and a
score-collapse "Sell (<30)".

A trade-log review found the realized loss lived almost entirely in positions the
app never flagged: the composite sat inside Hold (44–64) while the name bled, so
no mechanical exit fired and the user bailed manually (on trend). This module
issues a graduated, drawdown-from-peak + trend-break signal so the app gets ahead
of that bleed:

    WATCH  → awareness only (Review lane). Down ≥ WATCH_DD% from peak AND below the
             trend MA. No action demanded.
    TRIM   → Act Today. Down past an ATR-scaled floor, below the MA for 2 of the
             last 3 sessions, AND weaker than the benchmark (idiosyncratic, not a
             market-wide down day — that's Phase 2's job).
    EXIT   → Act Today, reduce aggressively. TRIM conditions plus an escalation
             (underwater vs cost, large $ loss, or a deep drawdown). A DEEP
             drawdown fires EXIT on its own — depth IS confirmation, so a one-day
             gap-down doesn't wait for "2 of 3 below MA".

Design notes:
- The drawdown floors are ATR-scaled (a quiet name trips tight, a jumpy one gets
  room) but CAPPED by a ceiling so volatility can never disable the stop on the
  high-beta names that cause the biggest losses.
- The relative-strength filter gates only the ACTION tiers (TRIM/EXIT), not the
  awareness WATCH.
- Settling grace silences routine WATCH/TRIM on a freshly-opened position, but a
  deep EXIT is danger and is NEVER silenced by age (mirrors
  position_lifecycle.classify_position_state precedence).

Pure logic — no Streamlit / no I/O. The scalar decision core takes primitives so
it is trivially unit-testable; the pandas extraction layer pulls those primitives
from the same df / port_df / held_data the rest of the brief already has.

See docs/plans/exit-discipline.md.
"""

from __future__ import annotations

import pandas as pd

from stock_analyzer.constants import (
    DETERIORATION_WATCH_DD_PCT,
    DETERIORATION_TRIM_DD_PCT,
    DETERIORATION_EXIT_DD_PCT,
    DETERIORATION_ATR_MULT_TRIM,
    DETERIORATION_ATR_MULT_EXIT,
    DETERIORATION_TRIM_DD_CEILING,
    DETERIORATION_EXIT_DD_CEILING,
    DETERIORATION_EXIT_DOLLAR_LOSS,
    DETERIORATION_TREND_MA,
    DETERIORATION_CONFIRM_DAYS,
    DETERIORATION_CONFIRM_REQUIRED,
    REL_STRENGTH_LOOKBACK_DAYS,
    DETERIORATION_PEAK_FALLBACK_BARS,
    MATERIAL_ADD_RESET_THRESHOLD,
    POSITION_SETTLING_DAYS,
    RISK_OFF_TREND_MA,
    RISK_OFF_VIX_LEVEL,
    RISK_OFF_NAME_MIN_BETA,
    RISK_OFF_TRIM_TOP_N,
    RISK_OFF_TRIM_PCT,
)
from stock_analyzer.trim_sizing import exact_shares

WATCH = "WATCH"
TRIM = "TRIM"
EXIT = "EXIT"

# Tier rank for sorting / escalation comparisons (higher = stronger).
TIER_RANK = {WATCH: 1, TRIM: 2, EXIT: 3}


def material_add_window_days(lots) -> int | None:
    """Days since the most recent MATERIAL add, or None.

    A "material add" is a NON-initial lot whose shares are ≥
    MATERIAL_ADD_RESET_THRESHOLD % of the current open position. When the user
    averages down (or pyramids) materially, the relevant high-water mark resets
    to that decision point — otherwise the deterioration peak window spans back
    to the original entry and a stale pre-add high fabricates a large
    drawdown-from-peak (a false EXIT). The caller passes the return value as
    `assess_holding(peak_window_days=...)` to clip the peak window to "since the
    add".

    `lots`: the open tax lots oldest→newest, each `{"shares", "days_held", ...}`
    (the shape returned by tax_advisor._build_open_lots). Returns None for no
    lots, a single lot (just the original entry — nothing to re-anchor to), or
    no qualifying add. Any second-or-later purchase that clears the threshold
    counts (a position built over two same-week buys re-anchors to the second —
    harmless, it only shortens the window slightly).

    Safe-by-construction: the share fraction is taken against the CURRENT
    post-SELL open total (FIFO has already consumed earlier lots), so a later
    lot's fraction can only be inflated, never understated — i.e. re-anchoring
    can only SHORTEN the peak window, never lengthen it. A shorter window means a
    smaller measured drawdown, so this can only ever SUPPRESS a (false) exit,
    never manufacture one. Don't "fix" the denominator to the gross bought total.
    """
    lot = _material_add_lot(lots)
    return lot.get("days_held") if lot is not None else None


def _material_add_lot(lots) -> dict | None:
    """The lot `material_add_window_days` anchors to (the most recent material
    add that has a `days_held`), or None. Shared with `peak_since_date`."""
    if not lots or len(lots) < 2:
        return None
    total = sum((l.get("shares") or 0) for l in lots)
    if total <= 0:
        return None
    # Skip the oldest lot (the original entry); a re-anchoring add must come
    # AFTER it. Among qualifying adds, the most recent (smallest days_held) wins.
    newest_material = None
    for l in lots[1:]:
        sh = l.get("shares") or 0
        if (sh / total) * 100.0 >= MATERIAL_ADD_RESET_THRESHOLD:
            d = l.get("days_held")
            if d is not None and (newest_material is None or d < newest_material.get("days_held")):
                newest_material = l
    return newest_material


def peak_since_date(lots):
    """Calendar date the deterioration high-water mark may start from, or None.

    The material-add lot's `buy_date` when one exists, else the oldest open
    lot's `buy_date`; None for no lots / a missing date (caller then falls back
    to the bar-count window). Finding #29: a bar-count window cannot express
    "no earlier than the buy date" and its +2 cushion reached before the buy.
    """
    if not lots:
        return None
    lot = _material_add_lot(lots)
    if lot is None:
        lot = lots[0]
    d = lot.get("buy_date")
    if d is None:
        return None
    try:
        return d.date() if hasattr(d, "hour") else d
    except Exception:
        return None


def _trim_floor(atr_pct: float) -> float:
    """ATR-scaled TRIM drawdown floor, capped by the ceiling."""
    return min(max(DETERIORATION_TRIM_DD_PCT, DETERIORATION_ATR_MULT_TRIM * atr_pct),
               DETERIORATION_TRIM_DD_CEILING)


def _exit_floor(atr_pct: float) -> float:
    """ATR-scaled EXIT drawdown floor, capped by the ceiling."""
    return min(max(DETERIORATION_EXIT_DD_PCT, DETERIORATION_ATR_MULT_EXIT * atr_pct),
               DETERIORATION_EXIT_DD_CEILING)


def compute_relative_strength(price_series, spy_series, window=20):
    """
    Return ticker 20-day return minus SPY 20-day return in pct-pts.
    Returns 0.0 on any error (missing data, too-short series, etc.).

    Pure function — no Streamlit dependency. Called from thesis_red_team.py
    (adversarial-review RS component) and directly from app.py's Red Team tab.
    `window` defaults to 20 to match REL_STRENGTH_LOOKBACK_DAYS in constants.py.
    """
    try:
        if price_series is None or spy_series is None:
            return 0.0
        p = price_series.dropna()
        s = spy_series.dropna()
        if len(p) < window + 1 or len(s) < window + 1:
            return 0.0
        ticker_ret = (p.iloc[-1] / p.iloc[-(window + 1)] - 1) * 100
        spy_ret    = (s.iloc[-1] / s.iloc[-(window + 1)] - 1) * 100
        return float(ticker_ret - spy_ret)
    except Exception:
        return 0.0


def classify_deterioration_tier(
    *,
    dd_from_peak_pct: float,   # POSITIVE % below the high-water mark (8.0 = 8% below)
    atr_pct: float,            # ATR as % of price
    trend_broken_now: bool,    # close < trend MA on the latest bar
    below_ma_count: int,       # sessions below the MA in the last CONFIRM_DAYS
    rel_strength: float,       # name return − benchmark return over the lookback (pct pts); <0 = weaker
    price: float,
    avg_cost: float,           # cost basis per share
    dollar_pnl: float,         # unrealized $ (negative = loss)
    age_days: int | None,
) -> str | None:
    """Return the deterioration tier (EXIT | TRIM | WATCH) or None.

    Pure scalar decision core — no pandas, no I/O. Strongest tier first; a deep
    drawdown reaches EXIT without the multi-session trend confirmation (depth is
    its own confirmation), and a deep EXIT is never silenced by settling grace.
    """
    if dd_from_peak_pct is None or price is None or price <= 0:
        return None

    trim_floor = _trim_floor(atr_pct)
    exit_floor = _exit_floor(atr_pct)
    in_settling = age_days is not None and age_days < POSITION_SETTLING_DAYS

    # TRIM base conditions: past the ATR-scaled floor, trend confirmed (2 of 3
    # below the MA), AND idiosyncratically weak (not just a market-wide down day).
    trim_active = (
        dd_from_peak_pct >= trim_floor
        and below_ma_count >= DETERIORATION_CONFIRM_REQUIRED
        and rel_strength < 0
    )

    # EXIT escalation off an active TRIM: underwater, large $ loss, or deep dd.
    escalate = (
        price < avg_cost
        or dollar_pnl <= -abs(DETERIORATION_EXIT_DOLLAR_LOSS)
        or dd_from_peak_pct >= exit_floor
    )

    # Deep-drawdown EXIT shortcut: fires WITHOUT the 2-of-3 confirmation so a
    # one-session gap-down past the deep floor doesn't lag. Still requires the
    # current bar to be below the trend MA (don't exit a name at/above its MA).
    deep_exit = dd_from_peak_pct >= exit_floor and trend_broken_now

    if deep_exit or (trim_active and escalate):
        return EXIT   # danger — never silenced by settling grace

    if trim_active:
        return None if in_settling else TRIM

    # WATCH (awareness only): RS-independent — a name down ≥ WATCH_DD% and below
    # its trend MA is worth watching regardless of the market.
    if dd_from_peak_pct >= DETERIORATION_WATCH_DD_PCT and trend_broken_now:
        return None if in_settling else WATCH

    return None


def _series_close(df):
    """Return the clean Close series (NaN-Close bars dropped), or None."""
    if df is None or getattr(df, "empty", True) or "Close" not in df.columns:
        return None
    s = df["Close"].dropna()
    return s if not s.empty else None


def _peak_window_bars(window: int | None) -> int:
    """Bars to look back for the high-water mark (FALLBACK for an unknown entry date).

    Used only when no entry date is known (no journal / candidate path). A known
    entry date uses `peak_since` (see `_peak_close`): this bar-count window's +2
    cushion reaches before the buy date (finding #29, MRVL 2026-10-31: a peak
    from two sessions before the buy fabricated a 22% drawdown).

    Calendar days → approx trading bars (5/7), +2 cushion, floor of 2. The
    fallback (~3 trading months) applies ONLY when `window` is None — i.e. age
    is genuinely unknown (no trade journal). A KNOWN age of 0 (a same-day buy)
    is a real, known window and must floor to 2 bars, NOT fall back to ~3
    months — routing age_days=0 into the fallback was the 2026-09-11 ON
    incident: a brand-new position's "peak" was measured against a pre-entry
    high the position never lived through, manufacturing a 42% drawdown on a
    name that was actually up 2.9%. A negative window (not currently reachable
    — trade dates are capped at today) is handled the same safe way as 0: it
    floors to 2 bars rather than falling back, since a shorter window can only
    shrink a measured drawdown, never fabricate one.
    """
    if window is not None:
        return max(2, int(round(window * 5.0 / 7.0)) + 2)
    return DETERIORATION_PEAK_FALLBACK_BARS


def _peak_close(close, window, peak_since):
    """High-water mark of `close`, or None when a known entry date has no bar yet.

    With `peak_since` and a datetime-like index: only bars whose own calendar
    date is >= peak_since count (None if none remain: bought today, no bar yet).
    Otherwise the legacy `_peak_window_bars` tail. Shared by `assess_holding`
    and `forward_sim._peak` so they cannot drift.
    """
    if peak_since is not None and isinstance(close.index, pd.DatetimeIndex):
        keep = [bool(pd.Timestamp(ix).date() >= peak_since) for ix in close.index]
        sub = close[keep]
        if sub.empty:
            return None
        return float(sub.max())
    return float(close.tail(_peak_window_bars(window)).max())


def _peak_session(close, window, peak_since):
    """ISO date of the FIRST bar equal to `_peak_close`'s high-water mark (the session the peak was
    first reached: an equal later close is not a new high, as `held_stop`'s idxmax), or None when
    `_peak_close` is None or the index isn't datetime-like. Same bar selection as `_peak_close`
    (FixedPctTrimRepeatsAfterLog C2 anchors its sale count here). Never raises."""
    try:
        if not isinstance(close.index, pd.DatetimeIndex):
            return None
        if peak_since is not None:
            keep = [bool(pd.Timestamp(ix).date() >= peak_since) for ix in close.index]
            sub = close[keep]
        else:
            sub = close.tail(_peak_window_bars(window))
        if sub.empty:
            return None
        top = sub.max()
        return pd.Timestamp(sub[sub == top].index[0]).date().isoformat()
    except Exception:  # noqa: BLE001
        return None


def _pct_return(close, lookback: int):
    """Simple return over `lookback` bars, or None if not enough history."""
    if close is None or len(close) <= lookback:
        return None
    prev = float(close.iloc[-(lookback + 1)])
    if prev <= 0:
        return None
    return float(close.iloc[-1]) / prev - 1.0


def assessable(df, price) -> bool:
    """True when `assess_holding` has the INPUTS it needs to judge a name at all: a Close
    series, a positive price, the trend-MA column and a non-NaN MA reading. False means
    `assess_holding` returns None because it could not assess, which is not the same as
    a healthy name (also None). R6 C2 (ExitSignalFlicker): the sightings capture records
    the difference so an unreadable name is never read as "cleared".

    Only the input guards live here, the ones before any tier logic. The `peak <= 0`
    early return needs non-positive closes and stays inside `assess_holding`, so a name
    with non-positive closes reads as assessable here. Pure; `assess_holding` calls it."""
    close = _series_close(df)
    if close is None or price is None or price <= 0:
        return False
    ma_col = f"SMA_{DETERIORATION_TREND_MA}"
    if ma_col not in df.columns:
        return False
    sma_now = df[ma_col].iloc[-1]
    # A NaN MA (insufficient history) means no signal rather than a fabricated one.
    if sma_now is None or sma_now != sma_now:   # NaN check without importing math
        return False
    return True


def assess_holding(
    ticker: str,
    df,
    spy_df=None,
    *,
    price: float | None = None,
    atr: float | None = None,
    avg_cost: float | None = None,
    shares: float | None = None,
    pnl_pct: float | None = None,
    weight_pct: float | None = None,
    age_days: int | None = None,
    peak_window_days: int | None = None,
    peak_since=None,
) -> dict | None:
    """Extract the deterioration scalars from price history and classify.

    df            : the indicator frame (has Close + SMA_<DETERIORATION_TREND_MA>).
    spy_df        : benchmark history for relative strength (optional → RS treated
                    as 0 by the classifier, which keeps the action tiers from firing
                    on unknown RS; the returned payload's `rel_strength` is None then).
    peak_window_days : override for the high-water-mark window (caller passes a
                    material-add re-anchored window); defaults to age_days.
    peak_since    : date of the window anchor (buy / material-add date); when set,
                    only closes on/after it count toward the peak (finding #29).

    Returns a payload dict (tier + the figures the brief needs to render the
    directive / why / trigger and to sort by dollar risk), or None when there is
    no signal or insufficient data.
    """
    # The input guards (Close series, price, MA column, MA reading) are `assessable`;
    # the `peak <= 0` guard below needs the closes and stays here.
    if not assessable(df, price):
        return None
    close = _series_close(df)
    ma_col = f"SMA_{DETERIORATION_TREND_MA}"
    ma = df[ma_col]
    sma_now = ma.iloc[-1]
    trend_broken_now = float(price) < float(sma_now)

    # Sessions below the MA over the confirmation window.
    k = DETERIORATION_CONFIRM_DAYS
    tail_close = close.tail(k)
    tail_ma = ma.tail(k)
    below_ma_count = 0
    for c, m in zip(tail_close.tolist(), tail_ma.tolist()):
        if m == m and c == c and c < m:   # skip NaN MA/close bars
            below_ma_count += 1

    # High-water mark over the holding window (re-anchored window if provided).
    window = peak_window_days if peak_window_days is not None else age_days
    peak = _peak_close(close, window, peak_since)
    if peak is None:   # known entry date, no post-entry bar yet: dd 0, never pre-entry bars
        peak = float(price)
    if peak <= 0:
        return None
    dd_from_peak_pct = max(0.0, (peak - float(price)) / peak * 100.0)

    atr_pct = (float(atr) / float(price) * 100.0) if atr else 0.0

    # Relative strength vs benchmark over the lookback (pct points). Unknown → 0
    # (not negative), so the action tiers never fire on missing RS.
    name_ret = _pct_return(close, REL_STRENGTH_LOOKBACK_DAYS)
    spy_ret = _pct_return(_series_close(spy_df), REL_STRENGTH_LOOKBACK_DAYS)
    rs_known = name_ret is not None and spy_ret is not None
    rel_strength = ((name_ret - spy_ret) * 100.0) if rs_known else 0.0

    avg_cost = float(avg_cost) if avg_cost is not None else float(price)
    shares = float(shares) if shares is not None else 0.0
    dollar_pnl = (float(price) - avg_cost) * shares

    tier = classify_deterioration_tier(
        dd_from_peak_pct=dd_from_peak_pct,
        atr_pct=atr_pct,
        trend_broken_now=trend_broken_now,
        below_ma_count=below_ma_count,
        rel_strength=rel_strength,
        price=float(price),
        avg_cost=avg_cost,
        dollar_pnl=dollar_pnl,
        age_days=age_days,
    )
    if tier is None:
        return None

    return {
        "ticker": ticker,
        "tier": tier,
        "dd_from_peak_pct": round(dd_from_peak_pct, 1),
        "peak": round(peak, 2),
        "peak_session": _peak_session(close, window, peak_since),
        "price": round(float(price), 2),
        "atr_pct": round(atr_pct, 1),
        # None = relative strength couldn't be measured (benchmark unreadable, or the
        # name has too few closes). The classifier above still got 0.0 (tier logic
        # unchanged); the payload never reports that stand-in as a measurement (R6 C1).
        "rel_strength": round(rel_strength, 1) if rs_known else None,
        "below_ma_count": below_ma_count,
        "trend_ma": DETERIORATION_TREND_MA,
        "sma": round(float(sma_now), 2),
        "trim_floor": round(_trim_floor(atr_pct), 1),
        "exit_floor": round(_exit_floor(atr_pct), 1),
        "dollar_pnl": round(dollar_pnl, 0),
        "pnl_pct": pnl_pct,
        "weight_pct": weight_pct,
        "shares": float(shares),
        "dollar_risk": round(float(price) * shares, 0),   # position size — Act-Today sort tiebreak
    }


def candidate_deterioration_flag(ticker, df, spy_df=None, *, price, atr=None) -> dict | None:
    """Warn-only deterioration read on a NOT-YET-OWNED buy candidate's own chart.

    Reuses `assess_holding`'s tier classification with deliberately synthetic
    holding inputs, since a candidate has no position to describe:
      - avg_cost=price  → the candidate can never appear "underwater" — there is
        no cost basis (we don't own it), so the underwater-vs-cost escalation
        leg must be inert rather than fabricate a loss out of nothing.
      - shares=0.0      → the dollar-loss escalation leg is likewise inert (no
        shares means no dollar P&L to speak of).
      - age_days=None   → deliberately uses the ~3-month fallback window. This
        is NOT the age-0 bug the peak-window fix above closes — it's a
        genuinely different, correct use of the same fallback: a candidate has
        no entry date at all, so "age is unknown" is simply true here, and the
        question being asked is "has this stock's own chart been deteriorating
        over the last ~3 months," not "is a position we hold underwater."

    Fails closed to None on missing SMA_50 / no df / price <= 0 — inherits
    `assess_holding`'s own guards rather than duplicating them.
    """
    return assess_holding(
        ticker,
        df,
        spy_df,
        price=price,
        atr=atr,
        avg_cost=price,
        shares=0.0,
        age_days=None,
        peak_window_days=None,
    )


# Tier -> plain-English phrase, shared by every candidate_deterioration_flag()
# consumer so Grow Today's picks and Watchlist's ENTER_NOW cards describe the
# same tier identically rather than drifting into two separately-worded copies.
_CANDIDATE_TIER_PHRASE = {
    WATCH: "early technical weakness",
    TRIM:  "a weakening trend",
    EXIT:  "a broken trend / deep drawdown",
}


def candidate_deterioration_caption(flag: dict | None, ticker: str, *, verdict_phrase: str | None) -> str | None:
    """Render `candidate_deterioration_flag`'s payload into a warn-only caption.

    Returns None when `flag` is None (no signal / insufficient data — the
    caller shows nothing, never a fabricated all-clear).

    `verdict_phrase` lets each buy surface describe its own verdict in its own
    words (Grow Today's "a buy", Watchlist's "ENTER NOW") without this helper
    needing to know which surface called it. `verdict_phrase=None` drops the
    "the composite still rates it ..." clause and keeps only the chart
    description: for a card that is not a sized buy today (WatchlistDetCaptionEnterNow),
    where a verdict clause would be a second voice beside the card's own decision.
    Plain text only — no markdown
    `**`, no `$...$` math-mode syntax, no HTML — safe for both `st.caption()`
    and an email context (callers that render to HTML still `_html.escape()`
    this string themselves; it is not pre-escaped here).
    """
    if flag is None:
        return None
    tier_phrase = _CANDIDATE_TIER_PHRASE.get(flag["tier"], "technical weakness")
    head = (
        f"📉 {ticker}'s own recent price action shows {tier_phrase} — "
        f"down {flag['dd_from_peak_pct']:.1f}% from its ~3-month "
        f"high and recently below its {flag['trend_ma']}-day trend "
        "line. This describes the stock's chart, not a position (you "
    )
    if verdict_phrase is None:
        return head + "don't own it yet)."
    return head + f"don't own it yet); the composite still rates it {verdict_phrase}."


# ── Risk-off protective de-risk (Phase 2) ─────────────────────────────────────
# Phase 1 (above) handles IDIOSYNCRATIC deterioration and deliberately SKIPS
# market-wide down days (the relative-strength gate). This layer closes that gap:
# when the whole market is in a risk-off REGIME and THIS book is fragile, promote
# the standing Fragility awareness into a concrete trim on the names actually
# driving the risk. Regime (not a single down day) so we don't sell the dip.

def risk_off_regime(spy_trend_df, vix_level, *, trend_ma, vix_threshold):
    """Is the market in a risk-off regime? Returns (bool, reasons: list[str]).

    Two independent legs — EITHER trips it (a trend break or a vol spike is each
    sufficient grounds to de-risk):
      • Trend: SPY's latest close below its `trend_ma`-day SMA (Faber).
      • Vol:   VIX ≥ `vix_threshold` (high-vol regime).
    Each leg degrades to "not tripped" on missing/short data — never fabricates a
    risk-off read from absent inputs.
    """
    reasons: list[str] = []
    close = _series_close(spy_trend_df)
    if close is not None and len(close) >= trend_ma:
        sma = float(close.tail(trend_ma).mean())
        last = float(close.iloc[-1])
        if sma > 0 and last < sma:
            reasons.append(f"S&P 500 is below its {trend_ma}-day average (downtrend)")
    try:
        if vix_level is not None and float(vix_level) >= float(vix_threshold):
            reasons.append(f"VIX {float(vix_level):.0f} ≥ {float(vix_threshold):.0f} (elevated volatility)")
    except (TypeError, ValueError):
        pass
    return (len(reasons) > 0, reasons)


def risk_off_state(spy_trend_df, vix_level, *, trend_ma) -> str:
    """"not_measured" | "unusable" | "measured" -- mirrors util.factor_tilt_state's shape.

    A risk-off read has two INDEPENDENT legs (SPY trend, VIX level). The regime is
    genuinely MEASURED if at least one leg had usable data -- trip or no trip.
      not_measured -> neither input present (no SPY series AND vix is None)
      unusable     -> input(s) present but no leg usable
                      (SPY present but shorter than trend_ma AND VIX absent/non-numeric)
      measured     -> >=1 leg evaluable (SPY close series length >= trend_ma, OR numeric VIX)
    """
    close = _series_close(spy_trend_df)
    spy_present = close is not None
    spy_usable = spy_present and len(close) >= trend_ma
    vix_usable = False
    try:
        if vix_level is not None:
            float(vix_level)
            vix_usable = True
    except (TypeError, ValueError):
        vix_usable = False
    if spy_usable or vix_usable:
        return "measured"
    if not spy_present and vix_level is None:
        return "not_measured"
    return "unusable"


# Posture display strings (labels/emoji — NOT policy thresholds).
_POSTURE_LABELS = {
    0: ("Steady",             "🛡️"),
    1: ("Watchful",           "🌥️"),
    2: ("Defensive",          "⚠️"),
    3: ("Risk-off & fragile", "🔴"),
}
_POSTURE_FRAG_TXT = {
    "calm":    "your book moves roughly with the market",
    "caution": "your book is more volatile than the market",
    "fragile": "your book would fall outsized in a routine pullback",
}


def market_risk_posture(fragility, *, risk_off, reasons=None, regime_state="measured"):
    """Compose the ALREADY-computed book fragility and market regime into one
    read-only EXPOSURE posture (0-3). Pure / UI-free.

    NOT a forecast (it reads where you stand NOW, never predicts a pullback's timing)
    and NOT a directive (the de-risk *action* stays assess_risk_off_derisk's job; this
    only OBSERVES, and exposes `armed` so the UI can point to that action without
    duplicating it — single-surface rule). Composition only: reuses the fragility
    severity bands and the risk_off_regime legs, introducing NO new threshold.

        score = severity_rank(calm 0 / caution 1 / fragile 2) + (1 if risk_off else 0)   # 0..3
        armed = severity in {caution, fragile} AND risk_off   (the SAME gate assess_risk_off_derisk uses)

    `regime_state` (from `regime_read.posture_regime_state`: "measured" | "partial" |
    "not_measured"; any other value reads as not evaluated) is DISPLAY-ONLY — it changes
    the wording of `summary` (never claims "calm" when the regime was only partly or never
    measured) but
    never touches `score`/`armed`/`risk_off`: on unmeasured data `risk_off` upstream is
    already `False`, so `armed` stays `False` regardless of `regime_state`. Absent data
    must never arm a trim.

    Returns None when fragility is unavailable — WITHHOLD rather than render a falsely
    calm dial (mirrors assess_fragility).
    """
    sev = (fragility or {}).get("severity")
    if sev not in ("calm", "caution", "fragile"):
        return None
    rank  = {"calm": 0, "caution": 1, "fragile": 2}[sev]
    ro    = bool(risk_off)
    score = rank + (1 if ro else 0)
    armed = rank >= 1 and ro
    label, emoji = _POSTURE_LABELS[score]
    measured = regime_state == "measured"
    if regime_state == "partial":
        # One leg unread and no leg tripped (a tripped leg is "measured" upstream):
        # sell-check-unread C6 (RegimeOneLegMeasured). Never "calm".
        regime_txt = "the market regime is only partly known"
    elif not measured:
        regime_txt = "the market regime was not evaluated (VIX/SPY data unavailable)"
    elif ro:
        regime_txt = "the market is in a risk-off regime"
    else:
        regime_txt = "the market regime is calm"
    return {
        "score":        score,
        "label":        label,
        "emoji":        emoji,
        "armed":        armed,
        "severity":     sev,
        "risk_off":     ro,
        "regime_state": regime_state,
        "summary":      f"Right now {_POSTURE_FRAG_TXT[sev]} and {regime_txt}.",
        "reasons":      list(reasons or []),
    }


def risk_off_trim_clause(shares, trim_pct, trim_shares, ticker) -> str:
    """The trim sentence of a risk-off card (B2 C2, RiskOffTrimPctVsShares).

    The card sizes `trim_shares` = floor(shares x trim_pct / 100) whole shares, so the share
    count can deliver less than the policy percentage (1 of 5 is 20%, not 25%). When the share
    count delivers the policy percentage (both rounded to a whole percent) the text is as it
    always was; when it delivers less, the clause states what the count really is. Under one
    whole share (and a known share count) it is today's text plus "(under one whole share)";
    with an unknown share count (0 / None) it is today's text alone. The sizing is unchanged.
    Since batch 1d neither of those two branches reaches a card: `split_subshare` takes every
    0-share card out of the Brief, the email and the simulator (a row with 0 / unknown shares has
    weight 0 and gets no card at all), so only the delivered-percentage texts are ever shown.
    Home and the 08:00 email both read this card's `directive`."""
    pct_txt = f"{trim_pct:.0f}"
    plural = "" if trim_shares == 1 else "s"
    if trim_shares > 0:
        delivered = round(trim_shares / shares * 100)
        if delivered == round(trim_pct):
            return f"Trim ≈{pct_txt}% ({trim_shares} share{plural}) of {ticker}"
        return (f"Trim {trim_shares} share{plural} of {ticker} (≈{delivered}% of the position; "
                f"a {pct_txt}% trim rounds down to whole shares)")
    if shares and shares > 0:
        return f"Trim ≈{pct_txt}% of {ticker} (under one whole share)"
    return f"Trim ≈{pct_txt}% of {ticker}"


def assess_risk_off_derisk(
    port_df,
    held_data,
    *,
    fragility,
    spy_trend_df,
    vix_level,
    exclude_tickers=None,
    trend_ma: int = RISK_OFF_TREND_MA,
    vix_threshold: float = RISK_OFF_VIX_LEVEL,
    name_min_beta: float = RISK_OFF_NAME_MIN_BETA,
    top_n: int = RISK_OFF_TRIM_TOP_N,
    trim_pct: float = RISK_OFF_TRIM_PCT,
) -> list[dict]:
    """Risk-off de-risk cards for the top beta contributors — or [] if not armed.

    Two AND-gates (a LIGHT overlay, not a market-timer):
      1. The book is fragile — `fragility["severity"]` in {caution, fragile}
         (already encodes elevated portfolio beta, so no separate beta knob).
      2. The market is in a risk-off regime (`risk_off_regime`).
    Then rank holdings by beta-contribution (β × weight), keep those with
    β ≥ `name_min_beta`, take the top `top_n`, and EXCLUDE any ticker the caller passes
    in `exclude_tickers`. Callers pass only FULL exits (stop breach, deterioration
    EXIT: `risk_off_pool.full_exit_names`), the names whose whole position is already
    being sold; a name with a smaller sell or a Watch stays a candidate and the
    Brief reconciles it afterwards (`risk_off_pool.settle_brief`). Each card is the trim only
    (batch 1d, RiskOffEitherOr: the "or tighten the stop" alternative is gone, so the card is a
    definite call). A name whose `trim_pct` floors to 0 whole shares still gets a card here
    (`trim_shares` 0); the callers take it out through `split_subshare` and say so
    (`risk_off_subshare_text`), because no surface proposes a trim that sizes 0 shares.
    """
    if port_df is None or getattr(port_df, "empty", True):
        return []
    sev = (fragility or {}).get("severity")
    if sev not in ("caution", "fragile"):
        return []
    armed, reasons = risk_off_regime(
        spy_trend_df, vix_level, trend_ma=trend_ma, vix_threshold=vix_threshold
    )
    if not armed:
        return []

    exclude = {str(t).upper() for t in (exclude_tickers or [])}
    contribs: list[dict] = []
    for _, row in port_df.iterrows():
        t = str(row.get("Ticker", "")).upper()
        if not t or t in exclude:
            continue
        rm = ((held_data or {}).get(t) or {}).get("risk_metrics") or {}
        beta = rm.get("beta")
        try:
            beta = float(beta) if beta is not None else None
        except (TypeError, ValueError):
            beta = None
        try:
            w = float(row.get("Weight (%)"))
        except (TypeError, ValueError):
            w = 0.0
        if beta is None or beta < name_min_beta or w <= 0:
            continue
        try:
            price = float(row.get("Price"))
        except (TypeError, ValueError):
            price = 0.0
        # Exact (fractional) count: "Shares" is int-truncated for the P&L baseline.
        shares = exact_shares(row)
        try:
            pnl = float(row.get("P&L (%)"))
        except (TypeError, ValueError):
            pnl = None
        atr = ((held_data or {}).get(t) or {}).get("atr")
        contribs.append({
            "ticker": t, "beta": beta, "weight": w, "price": price,
            "shares": shares, "pnl_pct": pnl, "atr": atr,
            "contrib": beta * w / 100.0,
        })

    if not contribs:
        return []
    contribs.sort(key=lambda x: -x["contrib"])

    reason_txt = " and ".join(reasons)
    implied = (fragility or {}).get("implied_move")
    pullback = (fragility or {}).get("pullback_pct")
    book_line = (
        f" A {abs(pullback):.0f}% market pullback implies ≈{abs(implied):.0f}% on this book."
        if implied is not None and pullback else ""
    )

    cards: list[dict] = []
    for c in contribs[:top_n]:
        t = c["ticker"]
        trim_shares = int(c["shares"] * trim_pct / 100.0) if c["shares"] else 0
        trim_clause = risk_off_trim_clause(c["shares"], trim_pct, trim_shares, t)
        cards.append({
            "priority": "high",
            "icon": "🛡️",
            "ticker": t,
            "kind": "risk_off_derisk",
            "action": "TRIM — Risk-Off",
            "directive": f"{trim_clause}.",
            # Additive (brief-consolidation C2): the same int the directive prints, so
            # `risk_off_pool.settle_brief` compares the card against another same-name
            # Act sell without re-parsing text.
            "trim_shares": trim_shares,
            # Additive (RiskOffRepeatsAfterLog C1): the exact share count the trim was sized
            # from, so `risk_off_session.settle` can net it against today's logged sales.
            "position_shares": c["shares"],
            "why": (
                f"Your book is {sev} and the market is risk-off ({reason_txt}). "
                f"{t} is a top risk driver (β {c['beta']:.2f} · {c['weight']:.1f}% of book)."
                f"{book_line}"
            ),
            "trigger": (
                "If the market keeps deepening below trend → reduce further; "
                "if it stabilises back above trend → hold the rest."
            ),
            "weight": round(c["weight"], 1),
            "pnl_pct": c["pnl_pct"],
            "dollar_risk": round(c["price"] * c["shares"], 0),
            # Persisted as price_at_signal by the exit-signal capture block
            # (app.py). c["price"] falls back to 0.0 above when "Price" was
            # missing on the row -- writing 0.0 here would be a silent lie
            # (and a future divide-by-zero for any consumer computing
            # (cur - price_at_signal)/price_at_signal), so None (unavailable)
            # is the honest value, never 0.0.
            "price": round(c["price"], 2) if c["price"] and c["price"] > 0 else None,
        })
    return cards


def split_subshare(cards) -> tuple[list, list]:
    """`(kept_cards, subshare_tickers)`: a risk-off card whose `trim_shares` is 0 moves out
    (batch 1d, owner rule 2026-10-23, `trim_sizing`: no surface proposes a trim that sizes 0
    shares). `assess_risk_off_derisk` only sizes 0 when `trim_pct` of a known holding is under
    one whole share (a row whose count can't be read has weight 0 and gets no card), so 0 here
    always means that. Order is preserved and nothing is backfilled from the next contributor
    (top-N stays policy). A card with no readable int `trim_shares` stays. Never raises; inputs
    are not mutated; a non-list reads as no cards."""
    kept: list = []
    sub: list = []
    for c in (cards if isinstance(cards, list) else []):
        n = c.get("trim_shares") if isinstance(c, dict) else None
        if isinstance(n, int) and not isinstance(n, bool) and n == 0:
            t = str(c.get("ticker") or "").strip().upper()
            if t:
                sub.append(t)
            continue
        kept.append(c)
    return kept, sub


def risk_off_subshare_text(tickers, trim_pct: float = RISK_OFF_TRIM_PCT) -> "str | None":
    """The line that says why a name got no risk-off card (`split_subshare`): None for an
    empty / unreadable list. Plain text (no `$`, no `**`). Never raises."""
    try:
        names = [str(t).strip().upper() for t in (tickers if isinstance(tickers, (list, tuple)) else [])
                 if t is not None and str(t).strip()]
        if not names:
            return None
        pct = f"{float(trim_pct):.0f}"
        if len(names) == 1:
            return (f"Risk-off de-risk: no trim on {names[0]}: {pct}% of the position is "
                    f"under one whole share.")
        return (f"Risk-off de-risk: no trim on {', '.join(names)}: {pct}% of each position is "
                f"under one whole share.")
    except Exception:   # noqa: BLE001 - a disclosure line never raises
        return None

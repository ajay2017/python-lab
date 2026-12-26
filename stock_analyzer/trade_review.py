"""
Trade Review — behavioural retrospective on executed trades.

Mines the Trade Journal to answer the questions that matter for portfolio
self-improvement:
  - Are app-followed trades outperforming deviated (external/CNBC-driven) trades?
  - Did reactive entries/exits on panic days (S&P ≤ -1.5%) help or hurt?
  - Per-trade outcome: realized P&L for closed positions, mark-to-market for
    open ones, plus a vs-SPY benchmark for closed trades.

Classification (each trade gets exactly one primary category):
  - app_followed     : journal recorded followed_signal=True
  - deviated         : journal recorded followed_signal=False (e.g. CNBC-driven)
  - discretionary    : neither flag recorded (older or freeform entries)

Overlay flag (independent of category):
  - panic_window     : trade date had S&P 500 daily return ≤ -1.5%

Pure logic — no Streamlit, no API calls. Caller supplies:
  - trades_df         (Trade Journal DataFrame)
  - current_prices    {ticker: latest_price}
  - spy_history_df    pandas DataFrame indexed by date with a Close column
  - today             date — for marking open positions
  - lookback_days     int — window for the review
"""

from datetime import date, timedelta
from collections import defaultdict

from stock_analyzer.followed_signal import normalise as _followed_normalise
from stock_analyzer.text_fmt import signed_dollars as _sd
from stock_analyzer.track_record_edge import judgment_vs_app as _judgment_vs_app
from stock_analyzer.trade_day import et_day as _et_day
from stock_analyzer.constants import (
    SINGLE_NAME_CEILING,
    SECTOR_ELEVATED,
    PANIC_DAY_SPY_PCT,
    TRACK_RECORD_WIN_RATE_STRONG_PCT,
    TRACK_RECORD_WIN_RATE_WEAK_PCT,
    TRACK_RECORD_MIN_JUDGED,
    TRACK_RECORD_PANIC_MIN_TRADES,
    TRACK_RECORD_PANIC_PNL_USD,
)

# ── Module-local analytics tuning ────────────────────────────────────────────
# Distinct from constants.py decision thresholds: the values below tune how
# Lens 3 diagnostics *present* findings, not whether the App acts on them.
# Adjust freely without it being an investment-policy decision; the user is
# not expected to need to think about them.
#
#   _ROLLING_WINDOW            : trailing N-trade window for the rolling
#                                win-rate chart. Too small = jittery, too
#                                large = lags the regime change.
#   _TREND_SPREAD_PP           : trailing-vs-overall spread (percentage
#                                points) that counts as a "trend" finding.
#                                Below this, the rolling chart's slope is
#                                noise, not signal.
#
# Diagnostic-specific severity & sample-size cutoffs (inline in each
# _diag_* function) are similarly tuning, not policy — search the file
# for `severity =` / `if len(...) <`  to enumerate them.
#
# Exception: Finding 1 of build_insights (judgment vs app, BUY rows only) gives advice,
# so its thresholds live in constants.py (TRACK_RECORD_MIN_EDGE_PP,
# TRACK_RECORD_EDGE_CONFIDENCE), applied in track_record_edge.judgment_vs_app.
#
# PANIC_DAY_SPY_PCT is aliased here because the rest of the module reads
# more naturally with `_PANIC_THRESHOLD_PCT`, but the source of truth lives
# in constants.py — adjusting the threshold IS a policy decision.
_PANIC_THRESHOLD_PCT = PANIC_DAY_SPY_PCT

_ROLLING_WINDOW      = 5
_TREND_SPREAD_PP     = 15.0


def _f(v, default=0.0):
    if v is None:
        return default
    try:
        x = float(v)
        return default if x != x else x
    except (TypeError, ValueError):
        return default


def _to_date(v) -> date | None:
    """The ET trading date of a journal `traded_at` (None when there is none).

    A pure `date` and a bare "YYYY-MM-DD" string are already a calendar day and are kept as
    is (the string would otherwise parse as midnight UTC, the previous ET evening). Any real
    timestamp is dated in ET: its UTC calendar date dates an evening fill a day late."""
    return _et_day(v)


def _classify(followed_signal) -> str:
    """Map the journal's followed_signal column to a primary category.

    The column is stored as text ("yes" / "no" / "discretionary" / NULL); the shared
    `followed_signal.normalise` reads that and a real bool the same way."""
    answer = _followed_normalise(followed_signal)
    if answer is True:
        return "app_followed"
    if answer is False:
        return "deviated"
    return "discretionary"


def _build_spy_returns(spy_history_df) -> dict[date, float]:
    """
    Convert SPY history DataFrame into {date: daily_pct_change} so per-trade
    panic flagging is one dict lookup per trade.
    """
    out: dict[date, float] = {}
    if spy_history_df is None or len(spy_history_df) == 0:
        return out
    try:
        df = spy_history_df.copy()
        # The history DataFrame is normally indexed by Timestamp; coerce to date keys.
        # Don't silently fall back to iloc[:, 0] — that would feed Open prices
        # into the "daily % change" math when the Close column is missing.
        if "Close" not in df.columns:
            return out
        closes = df["Close"]
        prev = None
        for ts, val in closes.items():
            d = ts.date() if hasattr(ts, "date") else _to_date(ts)
            if d is None:
                continue
            v = float(val)
            if prev is not None and prev > 0:
                out[d] = (v - prev) / prev * 100.0
            prev = v
    except Exception:
        return {}
    return out


def _spy_return_between(spy_history_df, start_d: date, end_d: date) -> float | None:
    """
    Compute SPY's % return between two dates (closes). Returns None when either
    end of the window is missing from the history (e.g. trade pre-dates the
    fetched window or end date is in the future).
    """
    if spy_history_df is None or len(spy_history_df) == 0 or start_d is None or end_d is None:
        return None
    try:
        if "Close" not in spy_history_df.columns:
            return None
        closes = spy_history_df["Close"]

        # Find first close at or after start_d, and last close at or before end_d
        c_start = None
        c_end   = None
        for ts, val in closes.items():
            d = ts.date() if hasattr(ts, "date") else _to_date(ts)
            if d is None:
                continue
            if c_start is None and d >= start_d:
                c_start = float(val)
            if d <= end_d:
                c_end = float(val)
        if c_start is None or c_end is None or c_start <= 0:
            return None
        return (c_end - c_start) / c_start * 100.0
    except Exception:
        return None


def _pair_sells_to_buys(trades_in_window: list[dict]) -> dict:
    """
    Share-aware FIFO matching with partial-fill support.

    Walks the trades chronologically. Each SELL eats shares from the oldest
    open BUY of the same ticker first; if the SELL has more shares than that
    BUY's remaining lot, it spills onto the next BUY. If the SELL has fewer,
    the BUY stays partially open with `shares_remaining`.

    Returns:
      {
        "matches": {buy_id: {
            "matched":          [{"sell_id", "sell_price", "sell_date", "shares"}, ...],
            "shares_remaining": float — shares not yet sold (0 if fully closed),
            "buy_shares":       float — original purchase quantity (echoed for convenience),
        }},
        "matched_sell_ids": set of SELL ids that consumed shares from any
                             in-window BUY (used downstream to dedup aggregate
                             metrics so realized P&L isn't double-counted).
      }

    This replaces the batch-1 simplification that pretended every SELL fully
    closed the matching BUY regardless of share count — that over-attributed
    losses on partial sells (e.g. the NFLX 5-buy / 1-sell case).
    """
    by_ticker_open: dict[str, list] = defaultdict(list)
    matches: dict[int, dict] = {}
    matched_sell_ids: set = set()   # SELLs that hit an in-window BUY (any portion)

    sorted_trades = sorted(
        trades_in_window,
        key=lambda t: (t["_trade_date"] or date.min, t["id"] or 0),
    )
    for t in sorted_trades:
        if "BUY" in t["action"].upper():
            buy_shares = _f(t["shares"])
            entry = {"buy": t, "shares_remaining": buy_shares}
            by_ticker_open[t["ticker"]].append(entry)
            matches[t["id"]] = {
                "matched":          [],
                "shares_remaining": buy_shares,
                "buy_shares":       buy_shares,
            }
        elif "SELL" in t["action"].upper():
            sell_remaining = _f(t["shares"])
            while sell_remaining > 0 and by_ticker_open[t["ticker"]]:
                buy_entry = by_ticker_open[t["ticker"]][0]
                matched_shares = min(buy_entry["shares_remaining"], sell_remaining)
                if matched_shares <= 0:
                    by_ticker_open[t["ticker"]].pop(0)
                    continue
                buy_id = buy_entry["buy"]["id"]
                matches[buy_id]["matched"].append({
                    "sell_id":    t["id"],
                    "sell_price": _f(t["price"]),
                    "sell_date":  t["_trade_date"],
                    "shares":     matched_shares,
                })
                matched_sell_ids.add(t["id"])
                buy_entry["shares_remaining"]      -= matched_shares
                matches[buy_id]["shares_remaining"] = buy_entry["shares_remaining"]
                sell_remaining                     -= matched_shares
                if buy_entry["shares_remaining"] <= 1e-9:   # fully closed (epsilon for floats)
                    by_ticker_open[t["ticker"]].pop(0)
    return {"matches": matches, "matched_sell_ids": matched_sell_ids}


def _per_trade_outcome(t: dict, match_info: dict | None, current_price: float | None,
                       today: date, spy_history_df) -> dict:
    """
    Build the outcome record for a single trade row.

    For SELL rows: outcome = realized_pnl from the journal (authoritative).

    For BUY rows: outcome = realized P&L from any partial sells (share-weighted)
    PLUS mark-to-market on the unsold remainder. Three sub-states:
      - fully open       : no shares sold yet → pure MTM
      - partially closed : some shares sold → realized + MTM on remainder
      - fully closed     : all shares sold → pure realized

    Returns:
      outcome_status   : 'open' | 'partial' | 'closed'
      outcome_pnl      : float ($), realized + (MTM on remaining if open/partial)
      outcome_pct      : float (%), w.r.t. cost basis of full BUY position
      hold_days        : int — entry to latest sell (closed) or to today (open/partial)
      exit_price       : float | None — share-weighted avg sell price (closed),
                          most recent sell price (partial), MTM (open)
      exit_date        : date | None — last sell date (closed/partial only)
      vs_spy_pct       : float | None — closed trades only
      is_win           : bool | None — None when outcome can't be priced
      realized_pnl     : float — realized portion only (informational)
      shares_sold      : float — shares sold so far (0 for open)
      shares_remaining : float — shares still held (0 for closed)
    """
    entry_price = _f(t["price"])
    shares      = _f(t["shares"])
    entry_date  = t["_trade_date"]

    # ── SELL row — authoritative from journal ────────────────────────────────
    if "SELL" in t["action"].upper():
        realized = _f(t["realized_pnl"])
        cost_b   = _f(t["cost_basis"]) or (entry_price * shares)
        pct      = (realized / cost_b) * 100.0 if cost_b > 0 else 0.0
        return {
            "outcome_status":   "closed",
            "outcome_pnl":      round(realized, 2),
            "outcome_pct":      round(pct, 2),
            "hold_days":        None,
            "exit_price":       entry_price,
            "exit_date":        entry_date,
            "vs_spy_pct":       None,
            "is_win":           realized > 0,
            "realized_pnl":     round(realized, 2),
            "shares_sold":      shares,
            "shares_remaining": 0.0,
        }

    # ── BUY row — partial-fill aware ─────────────────────────────────────────
    matched          = (match_info or {}).get("matched", []) or []
    shares_remaining = (match_info or {}).get("shares_remaining", shares)
    shares_sold      = shares - shares_remaining

    # Realized P&L: sum of (sell - entry) × shares_matched across all partial sells
    realized = sum(
        (_f(m["sell_price"]) - entry_price) * _f(m["shares"])
        for m in matched
    )

    # Unrealized P&L on the unsold remainder
    unrealized = 0.0
    can_mtm    = current_price is not None and current_price > 0 and shares_remaining > 0
    if can_mtm:
        unrealized = (current_price - entry_price) * shares_remaining

    total_pnl = realized + unrealized

    # Cost basis on the FULL position (shares × entry_price) — % of capital risked
    cost_basis = entry_price * shares
    pct        = (total_pnl / cost_basis) * 100.0 if cost_basis > 0 else 0.0

    # Status
    if shares_remaining <= 1e-9:
        status = "closed"
    elif shares_sold <= 1e-9:
        status = "open"
    else:
        status = "partial"

    # Display fields keyed off status
    if status == "closed" and matched:
        total_proceeds = sum(_f(m["sell_price"]) * _f(m["shares"]) for m in matched)
        total_matched  = sum(_f(m["shares"])                       for m in matched)
        weighted_exit  = total_proceeds / total_matched if total_matched > 0 else entry_price
        last_sell_date = max((m["sell_date"] for m in matched if m.get("sell_date")), default=None)
        hold_days      = (last_sell_date - entry_date).days if (last_sell_date and entry_date) else None
        spy_ret        = _spy_return_between(spy_history_df, entry_date, last_sell_date) \
                         if (entry_date and last_sell_date) else None
        vs_spy         = round(pct - spy_ret, 2) if spy_ret is not None else None
        exit_price     = round(weighted_exit, 2)
        exit_date      = last_sell_date
    elif status == "partial":
        # Most recent sell price as the "exit reference"; vs-SPY not yet meaningful
        # because remainder is still open. Hold-days runs to today.
        last_sell      = matched[-1]
        exit_price     = round(_f(last_sell["sell_price"]), 2)
        exit_date      = last_sell.get("sell_date")
        hold_days      = (today - entry_date).days if entry_date else None
        vs_spy         = None
    else:    # open
        exit_price     = round(current_price, 2) if can_mtm else None
        exit_date      = None
        hold_days      = (today - entry_date).days if entry_date else None
        vs_spy         = None

    # is_win only meaningful when we can actually price the outcome
    if status == "open" and not can_mtm:
        is_win = None
    else:
        is_win = total_pnl > 0

    return {
        "outcome_status":   status,
        "outcome_pnl":      round(total_pnl, 2),
        "outcome_pct":      round(pct, 2),
        "hold_days":        hold_days,
        "exit_price":       exit_price,
        "exit_date":        exit_date,
        "vs_spy_pct":       vs_spy,
        "is_win":           is_win,
        "realized_pnl":     round(realized,   2),
        "shares_sold":      round(shares_sold, 4),
        "shares_remaining": round(shares_remaining, 4),
    }


def _bucket_metrics(trades_with_outcome: list[dict], bucket_filter) -> dict:
    """
    Compute headline stats for a bucket (e.g., all app_followed trades).
      n_trades  — total in bucket
      n_judged  — trades where is_win is not None
      n_wins    — judged trades where is_win = True
      win_rate  — n_wins / n_judged (0–100), None if no judged trades
      avg_gain  — mean PnL of wins
      avg_loss  — mean PnL of losses (negative)
      net_pnl   — sum of all judged PnL

    SELLs whose realized portion is already counted in a matching in-window
    BUY's outcome are filtered out via the `_sell_dedup` flag — otherwise the
    same economic event would be counted twice (once on the SELL row's
    realized_pnl, once embedded in the BUY's position-level outcome).
    """
    bucket = [
        t for t in trades_with_outcome
        if bucket_filter(t) and not t.get("_sell_dedup", False)
    ]
    judged = [t for t in bucket if t.get("is_win") is not None]
    wins   = [t for t in judged if t["is_win"]]
    losses = [t for t in judged if not t["is_win"]]
    return {
        "n_trades":  len(bucket),
        "n_judged":  len(judged),
        "n_wins":    len(wins),
        "n_losses":  len(losses),
        "win_rate":  round(len(wins) / len(judged) * 100.0, 1) if judged else None,
        "avg_gain":  round(sum(t["outcome_pnl"] for t in wins)   / len(wins),   2) if wins   else 0.0,
        "avg_loss":  round(sum(t["outcome_pnl"] for t in losses) / len(losses), 2) if losses else 0.0,
        "net_pnl":   round(sum(t["outcome_pnl"] for t in judged), 2),
    }


def cumulative_pnl_series(trades_with_outcome: list[dict]) -> list[dict]:
    """
    Chronological cumulative P&L for the trend chart. Skips deduped SELLs so
    the realized portion of partial-fill positions isn't double-counted.

    Returns list of {date, ticker, outcome_pnl, cumulative_pnl} in trade order.
    """
    judged = [
        t for t in trades_with_outcome
        if t.get("is_win") is not None and not t.get("_sell_dedup", False)
    ]
    judged.sort(key=lambda t: (t["_trade_date"] or date.min, t.get("id") or 0))

    series: list[dict] = []
    cum = 0.0
    for t in judged:
        cum += t.get("outcome_pnl", 0.0)
        series.append({
            "date":           t["_trade_date"],
            "ticker":         t["ticker"],
            "action":         t["action"],
            "outcome_pnl":    round(t["outcome_pnl"], 2),
            "cumulative_pnl": round(cum, 2),
        })
    return series


def rolling_win_rate(trades_with_outcome: list[dict],
                     window: int = _ROLLING_WINDOW) -> list[dict]:
    """
    Trailing-N rolling win-rate series. Returns empty when fewer than `window`
    judged trades exist (no plotting a single-point line on thin data).

    Returns list of {trade_idx, date, win_rate, window, n_wins}.
    """
    judged = [
        t for t in trades_with_outcome
        if t.get("is_win") is not None and not t.get("_sell_dedup", False)
    ]
    judged.sort(key=lambda t: (t["_trade_date"] or date.min, t.get("id") or 0))

    if len(judged) < window:
        return []

    series: list[dict] = []
    for i in range(window - 1, len(judged)):
        chunk = judged[i - window + 1: i + 1]
        wins  = sum(1 for t in chunk if t["is_win"])
        series.append({
            "trade_idx": i + 1,
            "date":      judged[i]["_trade_date"],
            "win_rate":  round(wins / window * 100.0, 1),
            "window":    window,
            "n_wins":    wins,
        })
    return series


def position_size_discipline(trades_with_outcome: list[dict],
                              portfolio_value: float) -> dict:
    """
    Per-BUY position size as % of current portfolio. Flags trades whose cost
    exceeded the single-name ceiling (15%).

    Only BUYs are scored — entry decisions are what's being judged here. SELLs
    are exits and have already been counted as part of the BUY's lifecycle in
    the partial-fill outcome math.

    Note: uses *current* portfolio_value as the budget reference rather than
    portfolio_value at trade-time (the journal doesn't store historical
    portfolio snapshots). For a freshly opened account this is fine; for a
    portfolio that's grown or shrunk significantly during the window, treat
    the size_pct numbers as approximations.

    Returns:
      trades             — list of {ticker, action, date, size_dollars, size_pct, over_ceiling}
      n_trades           — count of BUYs measured
      n_over_ceiling     — count of trades that breached SINGLE_NAME_CEILING
      avg_size_pct       — mean position size %
      max_size_pct       — largest position size %
      ceiling_threshold  — SINGLE_NAME_CEILING (15.0) for display
    """
    rows: list[dict] = []
    for t in trades_with_outcome:
        if "BUY" not in t["action"].upper():
            continue
        cost = _f(t.get("price")) * _f(t.get("shares"))
        if cost <= 0 or portfolio_value <= 0:
            continue
        size_pct = cost / portfolio_value * 100.0
        rows.append({
            "ticker":       t["ticker"],
            "action":       t["action"],
            "date":         t["_trade_date"],
            "size_dollars": round(cost, 2),
            "size_pct":     round(size_pct, 2),
            "over_ceiling": size_pct > SINGLE_NAME_CEILING,
        })
    rows.sort(key=lambda r: -r["size_pct"])

    return {
        "trades":            rows,
        "n_trades":          len(rows),
        "n_over_ceiling":    sum(1 for r in rows if r["over_ceiling"]),
        "avg_size_pct":      round(sum(r["size_pct"] for r in rows) / len(rows), 2) if rows else None,
        "max_size_pct":      round(max(r["size_pct"] for r in rows),            2) if rows else None,
        "ceiling_threshold": SINGLE_NAME_CEILING,
    }


def sector_mix(trades_with_outcome: list[dict],
               ticker_to_sector: dict[str, str],
               *, data_available: bool = True) -> dict:
    """
    Distribution of BUY trades by sector. Flags sectors taking more than
    SECTOR_ELEVATED (25%) of the trade activity — same threshold used for
    portfolio sector concentration warnings elsewhere in the app.

    data_available=False means no sector-classification source (portfolio
    holdings or scanner cache) was published this session at all — every
    ticker would otherwise fall through ticker_to_sector's ``or "Other"``
    default, fabricating a 100%-concentrated-in-Other finding rather than
    reporting "sector data unavailable" (surface-proprioception F-260,
    finding #4). Distinct from a real, populated ticker_to_sector that
    simply has no entry for a specific ticker, which is a legitimate
    "Other/unclassified" outcome, not a data outage.

    Returns:
      sectors            — list of {sector, n_trades, dollars, pct_of_trades, over_elevated}
      n_sectors          — distinct sector count
      top_sector         — name of the largest-share sector
      top_sector_pct     — that sector's share of trades
      elevated_threshold — SECTOR_ELEVATED (25.0) for display
      data_unavailable   — True iff data_available=False was passed; the caller
                           should disclose "unable to check", not "no BUY trades"
    """
    if not data_available:
        return {
            "sectors":            [],
            "n_sectors":          0,
            "top_sector":         None,
            "top_sector_pct":     None,
            "elevated_threshold": SECTOR_ELEVATED,
            "data_unavailable":   True,
        }

    sector_count:    dict[str, int]   = defaultdict(int)
    sector_dollars:  dict[str, float] = defaultdict(float)
    total_trades = 0

    for t in trades_with_outcome:
        if "BUY" not in t["action"].upper():
            continue
        sector = ticker_to_sector.get(t["ticker"], "") or "Other"
        cost   = _f(t.get("price")) * _f(t.get("shares"))
        sector_count[sector]   += 1
        sector_dollars[sector] += cost
        total_trades           += 1

    if total_trades == 0:
        return {
            "sectors":            [],
            "n_sectors":          0,
            "top_sector":         None,
            "top_sector_pct":     None,
            "elevated_threshold": SECTOR_ELEVATED,
            "data_unavailable":   False,
        }

    sectors: list[dict] = []
    for s, n in sector_count.items():
        pct = n / total_trades * 100.0
        sectors.append({
            "sector":         s,
            "n_trades":       n,
            "dollars":        round(sector_dollars[s], 2),
            "pct_of_trades":  round(pct, 1),
            "over_elevated":  pct > SECTOR_ELEVATED,
        })
    sectors.sort(key=lambda x: -x["pct_of_trades"])

    return {
        "sectors":            sectors,
        "n_sectors":          len(sectors),
        "top_sector":         sectors[0]["sector"],
        "top_sector_pct":     sectors[0]["pct_of_trades"],
        "elevated_threshold": SECTOR_ELEVATED,
        "data_unavailable":   False,
    }


# ────────────────────────────────────────────────────────────────────────────
# Lens 3 — Course-Correction Recommendations
#
# Each diagnostic is an independent rule that inspects the trade data for a
# specific behavioural pattern. A diagnostic returns:
#   None                 — sample too small or pattern doesn't apply
#   dict with keys:
#     pattern_key    : slug used by the UI to dispatch to the right evidence
#                       renderer (e.g. 'holding_period_imbalance')
#     pattern        : human-readable name (e.g. "Holding-Period Imbalance")
#     severity       : 'concern' | 'note' | 'good'
#     detection      : prose explanation with the specific numbers
#     action         : concrete next step (None for "good" severity)
#     evidence       : raw aggregate numbers for transparency
#     related_trades : compact trade refs the UI can display when the user
#                       clicks the "Show trades behind this" toggle. Shape
#                       depends on pattern_key — each renderer knows what to
#                       expect for its slug.
#
# build_recommendations() orchestrates them and returns the list, severity-
# sorted (critical first). All diagnostics are sample-size-guarded — they
# only fire when the underlying data supports a defensible conclusion.
# ────────────────────────────────────────────────────────────────────────────


def _compact_trade(t: dict) -> dict:
    """
    Compact trade dict for the Lens-3 evidence renderers. Strips the full
    trade record down to the fields the inline display needs — keeps the
    `related_trades` payload small and easy for the UI to consume.
    """
    return {
        "id":           t.get("id"),
        "ticker":       t.get("ticker", ""),
        "action":       t.get("action", ""),
        "date":         t.get("_trade_date"),
        "shares":       _f(t.get("shares")),
        "price":        _f(t.get("price")),
        "outcome_pnl":  _f(t.get("outcome_pnl")),
        "outcome_pct":  _f(t.get("outcome_pct")),
        "hold_days":    t.get("hold_days"),
        "vs_spy_pct":   t.get("vs_spy_pct"),
        "signal_seen":  t.get("signal_seen", ""),
        "panic_window": bool(t.get("panic_window", False)),
        "is_win":       t.get("is_win"),
        "category":     t.get("category", ""),
    }


def _diag_holding_period_imbalance(trades: list[dict]) -> dict | None:
    """
    Are winners cut short while losers are held longer? The classic retail
    pattern — sells on the first dip into green, holds losers hoping they
    recover. Detected by comparing avg hold_days for wins vs losses.

    Sample-size guard: needs ≥3 wins AND ≥3 losses, each with a hold_days.
    """
    judged = [
        t for t in trades
        if t.get("is_win") is not None
        and not t.get("_sell_dedup", False)
        and t.get("hold_days") is not None
    ]
    wins   = [t for t in judged if t["is_win"]]
    losses = [t for t in judged if not t["is_win"]]
    if len(wins) < 3 or len(losses) < 3:
        return None

    avg_win_hold  = sum(t["hold_days"] for t in wins)   / len(wins)
    avg_loss_hold = sum(t["hold_days"] for t in losses) / len(losses)
    gap           = avg_loss_hold - avg_win_hold        # positive = imbalance

    if gap >= 5:
        severity  = "concern"
        detection = (
            f"You're cutting winners short. Winning trades held "
            f"<b>{avg_win_hold:.0f}d</b> on average vs <b>{avg_loss_hold:.0f}d</b> "
            f"for losers — a <b>{gap:.0f}-day gap</b>. The classic retail trap: "
            "selling at the first sign of green while letting losers run hoping "
            "they recover."
        )
        action = (
            "Let winners run. Move stops up (trailing) rather than booking the "
            "first +5% gain. Asymmetric hold time = lost compounding."
        )
    elif gap >= 2:
        severity  = "note"
        detection = (
            f"Slight winner-cut tendency: winners held <b>{avg_win_hold:.0f}d</b> "
            f"vs losers <b>{avg_loss_hold:.0f}d</b> ({gap:.0f}-day gap). Not yet "
            "a clear pattern but worth watching."
        )
        action = (
            "On the next winner, set a trailing stop and resist the urge to "
            "exit at the first round-number target."
        )
    elif gap <= -2:
        severity  = "good"
        detection = (
            f"Winners held <b>{avg_win_hold:.0f}d</b> vs losers <b>{avg_loss_hold:.0f}d</b> "
            f"— you're letting winners run and exiting losers promptly. Asymmetric hold "
            "discipline is intact."
        )
        action = None
    else:
        # Neutral — within ±2 days, not enough signal to flag either way
        return None

    return {
        "pattern_key":    "holding_period_imbalance",
        "pattern":        "Holding-Period Imbalance",
        "severity":       severity,
        "detection":      detection,
        "action":         action,
        "evidence":  {
            "avg_win_hold":  round(avg_win_hold,  1),
            "avg_loss_hold": round(avg_loss_hold, 1),
            "gap":           round(gap, 1),
            "n_wins":        len(wins),
            "n_losses":      len(losses),
        },
        "related_trades": {
            "wins":   sorted([_compact_trade(t) for t in wins],
                             key=lambda x: (x["hold_days"] or 0), reverse=True)[:6],
            "losses": sorted([_compact_trade(t) for t in losses],
                             key=lambda x: (x["hold_days"] or 0), reverse=True)[:6],
        },
    }


def _diag_signal_defying_bias(trades: list[dict]) -> dict | None:
    """
    Trades where the recorded signal_seen pointed one way but the action went
    the other. More specific than "deviated %" — that field captures self-
    declared deviation, this one catches the actual signal-vs-action mismatch
    from the journal text.

    A BUY against "Hold"/"Sell"/"Avoid"/"Weak" signal = defying.
    A SELL against "Buy"/"Strong Buy" signal = defying.
    """
    _bearish_words = ("hold", "sell", "avoid", "weak")
    _bullish_words = ("buy",)

    defying:  list[dict] = []
    compliant: list[dict] = []
    for t in trades:
        if t.get("is_win") is None or t.get("_sell_dedup", False):
            continue
        sig = (t.get("signal_seen") or "").lower()
        if not sig:
            continue
        action_buy = "BUY" in t.get("action", "").upper()
        signal_bearish = any(w in sig for w in _bearish_words)
        signal_bullish = any(w in sig for w in _bullish_words) and not signal_bearish
        if (action_buy and signal_bearish) or (not action_buy and signal_bullish):
            defying.append(t)
        elif (action_buy and signal_bullish) or (not action_buy and signal_bearish):
            compliant.append(t)

    if len(defying) < 3:
        return None

    def _avg_pnl(ts):
        return sum(t["outcome_pnl"] for t in ts) / len(ts) if ts else 0.0

    avg_def  = _avg_pnl(defying)
    avg_comp = _avg_pnl(compliant) if compliant else None
    def_wins = sum(1 for t in defying if t["is_win"])
    def_wr   = def_wins / len(defying) * 100.0

    if avg_comp is not None and len(compliant) >= 3:
        spread = avg_comp - avg_def
        if spread >= 100:   # compliant outperforms by ≥$100 avg
            severity  = "concern"
            detection = (
                f"<b>{len(defying)}</b> trades went against the signal you saw "
                f"in the journal — avg outcome <b style='color:#fca5a5'>"
                f"{_sd(avg_def, 0)}</b> vs <b style='color:#86efac'>"
                f"{_sd(avg_comp, 0)}</b> on the {len(compliant)} compliant trades "
                f"(<b>${spread:,.0f}</b> per-trade gap)."
            )
            action = (
                "When the app says Hold/Sell, take that as authoritative even if "
                "external info disagrees. Record deviation_reason every time and "
                "review weekly — repeating the same deviation pattern is the leak."
            )
        elif spread <= -100:
            severity  = "note"
            detection = (
                f"Interestingly, defying the signal worked better in your sample: "
                f"avg <b>{_sd(avg_def, 0)}</b> vs <b>{_sd(avg_comp, 0)}</b> compliant "
                f"({len(defying)} defied · {len(compliant)} compliant)."
            )
            action = (
                "Small sample — don't over-extrapolate. Keep documenting "
                "deviation_reason so we can validate whether this holds over more trades."
            )
        else:
            return None
    else:
        if avg_def < 0:
            severity  = "note"
            detection = (
                f"<b>{len(defying)}</b> signal-defying trades averaged "
                f"<b style='color:#fca5a5'>{_sd(avg_def, 0)}</b> "
                f"(win rate {def_wr:.0f}%). Insufficient compliant trades in window "
                "to compare directly."
            )
            action = (
                "Defying trades are losing on average. Capture deviation_reason on "
                "every one so the pattern is visible the next time you're tempted."
            )
        else:
            return None

    return {
        "pattern_key":    "signal_defying_bias",
        "pattern":        "Signal-Defying Bias",
        "severity":       severity,
        "detection":      detection,
        "action":         action,
        "evidence":  {
            "n_defying":   len(defying),
            "n_compliant": len(compliant),
            "avg_def_pnl": round(avg_def, 2),
            "avg_comp_pnl": round(avg_comp, 2) if avg_comp is not None else None,
            "def_win_rate": round(def_wr, 1),
        },
        "related_trades": {
            "defying":   sorted([_compact_trade(t) for t in defying],
                                key=lambda x: x["outcome_pnl"])[:8],   # worst defying first
            "compliant": sorted([_compact_trade(t) for t in compliant],
                                key=lambda x: -x["outcome_pnl"])[:4],  # best compliant for contrast
        },
    }


def _diag_vs_spy_drag(trades: list[dict]) -> dict | None:
    """
    For closed trades, what fraction actually beat SPY over the same window?
    Translates the per-trade vs_spy_pct into an aggregate alpha estimate.

    Sample-size guard: needs ≥3 closed trades with a vs_spy_pct (i.e. SPY data
    was available for those windows).
    """
    closed = [
        t for t in trades
        if t.get("vs_spy_pct") is not None
        and not t.get("_sell_dedup", False)
        and t.get("outcome_status") == "closed"
    ]
    if len(closed) < 3:
        return None

    beat_spy = sum(1 for t in closed if t["vs_spy_pct"] >= 0)
    beat_pct = beat_spy / len(closed) * 100.0

    # $ alpha estimate: per-trade vs_spy_pct * cost_basis (approximation —
    # vs_spy_pct is computed against entry price, not cost basis with fees)
    cumulative_alpha = 0.0
    for t in closed:
        cost = _f(t.get("price")) * _f(t.get("shares"))
        if cost > 0:
            cumulative_alpha += cost * (t["vs_spy_pct"] / 100.0)

    if beat_pct >= 65:
        severity  = "good"
        detection = (
            f"<b>{beat_spy}/{len(closed)}</b> closed trades beat SPY "
            f"(<b>{beat_pct:.0f}%</b>) — net alpha "
            f"<b style='color:#86efac'>{_sd(cumulative_alpha, 0)}</b>. "
            "Active trading is earning its keep vs just holding the index."
        )
        action = None
    elif beat_pct >= 50:
        severity  = "note"
        detection = (
            f"<b>{beat_spy}/{len(closed)}</b> closed trades beat SPY "
            f"(<b>{beat_pct:.0f}%</b>) — net alpha "
            f"<b style='color:{'#86efac' if cumulative_alpha >= 0 else '#fca5a5'}'>"
            f"{_sd(cumulative_alpha, 0)}</b>. Barely beating buy-and-hold."
        )
        action = (
            "Tighten entry discipline — only act on high-conviction setups "
            "(composite ≥ 70). Marginal trades are eating the alpha."
        )
    else:
        severity  = "concern"
        detection = (
            f"Only <b>{beat_spy}/{len(closed)}</b> closed trades beat SPY "
            f"(<b>{beat_pct:.0f}%</b>) — net alpha "
            f"<b style='color:#fca5a5'>{_sd(cumulative_alpha, 0)}</b>. You'd be "
            "ahead just holding the index over the same windows."
        )
        action = (
            "These trades are trailing SPY. Review what went wrong on the "
            "underperformers; whether to open new positions is 📈 Grow Today's call."
        )

    return {
        "pattern_key":    "vs_spy_drag",
        "pattern":        "vs-SPY Drag",
        "severity":       severity,
        "detection":      detection,
        "action":         action,
        "evidence":  {
            "n_closed":         len(closed),
            "beat_spy":         beat_spy,
            "beat_pct":         round(beat_pct, 1),
            "cumulative_alpha": round(cumulative_alpha, 2),
        },
        "related_trades": {
            # Sorted worst-vs-SPY first so the user sees the biggest drags up top
            "trades": sorted([_compact_trade(t) for t in closed],
                             key=lambda x: x["vs_spy_pct"]),
        },
    }


def _diag_re_entered_tickers(trades: list[dict]) -> dict | None:
    """
    Tickers you've traded multiple times. Surface the ones with negative net
    P&L across ≥2 entries — that's "doubling down on a name that isn't
    working" in concrete form.
    """
    ticker_groups: dict[str, list[dict]] = defaultdict(list)
    for t in trades:
        if t.get("is_win") is None or t.get("_sell_dedup", False):
            continue
        if "BUY" not in t.get("action", "").upper():
            continue
        ticker_groups[t["ticker"]].append(t)

    repeated_negative: list[dict] = []
    repeated_positive: list[dict] = []
    for tk, group in ticker_groups.items():
        if len(group) < 2:
            continue
        net = sum(t["outcome_pnl"] for t in group)
        entry = {
            "ticker":   tk,
            "n_trades": len(group),
            "net_pnl":  round(net, 2),
            "trades":   sorted([_compact_trade(t) for t in group],
                               key=lambda x: x["date"] or date.min),
        }
        if net < 0:
            repeated_negative.append(entry)
        else:
            repeated_positive.append(entry)

    repeated_negative.sort(key=lambda x: x["net_pnl"])      # worst first
    repeated_positive.sort(key=lambda x: -x["net_pnl"])     # best first

    if not repeated_negative and not repeated_positive:
        return None

    if repeated_negative:
        top3      = repeated_negative[:3]
        total_neg = sum(e["net_pnl"] for e in repeated_negative)
        names     = " · ".join(
            f"<b>{e['ticker']}</b> ({e['n_trades']}× = {_sd(e['net_pnl'], 0)})"
            for e in top3
        )
        severity  = "concern" if total_neg <= -200 else "note"
        detection = (
            f"<b>{len(repeated_negative)}</b> ticker"
            f"{'s' if len(repeated_negative) != 1 else ''} you've re-entered "
            "are net-negative: " + names
            + (f". Net drag <b style='color:#fca5a5'>{_sd(total_neg, 0)}</b>."
               if total_neg < 0 else ".")
        )
        action = (
            "Pause re-entries on losing names. If a ticker has failed you twice, "
            "the thesis may be broken or the entry timing is consistently wrong — "
            "re-read the journal entries for that ticker before the next attempt."
        )
        return {
            "pattern_key":    "re_entered_tickers",
            "pattern":        "Re-Entered Tickers",
            "severity":       severity,
            "detection":      detection,
            "action":         action,
            "evidence":  {
                "n_repeated_negative": len(repeated_negative),
                "total_negative_pnl":  round(total_neg, 2),
                "top_negative":        [{k: v for k, v in e.items() if k != "trades"} for e in top3],
            },
            "related_trades": {
                "negative_groups": repeated_negative,
                "positive_groups": repeated_positive,
            },
        }

    # Only positive re-entries — that's a "good" finding
    top3 = repeated_positive[:3]
    names = " · ".join(
        f"<b>{e['ticker']}</b> ({e['n_trades']}× = {_sd(e['net_pnl'], 0)})"
        for e in top3
    )
    return {
        "pattern_key":    "re_entered_tickers",
        "pattern":        "Re-Entered Tickers",
        "severity":       "good",
        "detection": (
            f"Your repeated entries are working: {names}. Re-fishing names you've "
            "studied is paying off."
        ),
        "action":         None,
        "evidence":  {
            "n_repeated_positive": len(repeated_positive),
            "top_positive":        [{k: v for k, v in e.items() if k != "trades"} for e in top3],
        },
        "related_trades": {
            "negative_groups": [],
            "positive_groups": repeated_positive,
        },
    }


def _diag_trigger_type_effectiveness(trades: list[dict]) -> dict | None:
    """
    Outcomes broken down by trigger_type (MANUAL / RECOMMENDATION /
    WATCHLIST_ENTRY / STOP_HIT / REBALANCE). Which entry source is actually
    earning its keep? Flags trigger types with notably worse win rates so
    the user can lean toward what's working.

    Sample-size guards:
      - ≥6 judged trades with a trigger_type set
      - ≥2 distinct trigger types each with ≥3 trades
      - Spread between best and worst win-rate ≥20pp before firing
    """
    by_trigger: dict[str, list[dict]] = defaultdict(list)
    for t in trades:
        if t.get("is_win") is None or t.get("_sell_dedup", False):
            continue
        trig = (t.get("trigger_type") or "").strip().upper()
        if not trig:
            continue
        by_trigger[trig].append(t)

    eligible = {tr: ts for tr, ts in by_trigger.items() if len(ts) >= 3}
    total    = sum(len(ts) for ts in eligible.values())
    if len(eligible) < 2 or total < 6:
        return None

    stats: dict[str, dict] = {}
    for tr, ts in eligible.items():
        wins = sum(1 for t in ts if t["is_win"])
        net  = sum(t["outcome_pnl"] for t in ts)
        stats[tr] = {
            "n_trades": len(ts),
            "n_wins":   wins,
            "win_rate": wins / len(ts) * 100.0,
            "net_pnl":  round(net, 2),
            "avg_pnl":  round(net / len(ts), 2),
        }
    sorted_triggers = sorted(stats.items(), key=lambda x: x[1]["win_rate"], reverse=True)
    best_trig,  best_stat  = sorted_triggers[0]
    worst_trig, worst_stat = sorted_triggers[-1]
    spread = best_stat["win_rate"] - worst_stat["win_rate"]
    if spread < 20:
        return None

    if spread >= 35 and worst_stat["net_pnl"] < 0:
        severity = "concern"
        action = (
            f"Review the <b>{worst_trig}</b> trades before relying on that trigger "
            f"again; new entries follow 📈 Grow Today's gates. <b>{best_trig}</b> "
            "entries are clearly the more reliable source right now."
        )
    elif spread >= 30:
        severity = "note"
        action = (
            f"Lean toward <b>{best_trig}</b> entries; tighten criteria when "
            f"sourcing trades via <b>{worst_trig}</b>."
        )
    else:
        severity = "note"
        action = (
            f"<b>{best_trig}</b> is outperforming — when discretion allows, "
            "prefer that entry source."
        )

    detection = (
        f"<b>{best_trig}</b> entries win <b>{best_stat['win_rate']:.0f}%</b> "
        f"({best_stat['n_wins']}/{best_stat['n_trades']}) vs <b>{worst_trig}</b> "
        f"at <b>{worst_stat['win_rate']:.0f}%</b> "
        f"({worst_stat['n_wins']}/{worst_stat['n_trades']}) — "
        f"<b>{spread:.0f}pp gap</b> across {len(eligible)} trigger types."
    )

    return {
        "pattern_key":    "trigger_type_effectiveness",
        "pattern":        "Trigger-Type Effectiveness",
        "severity":       severity,
        "detection":      detection,
        "action":         action,
        "evidence":       {
            "stats":         stats,
            "best_trigger":  best_trig,
            "worst_trigger": worst_trig,
            "spread_pp":     round(spread, 1),
        },
        "related_trades": {
            "by_trigger": {
                tr: sorted([_compact_trade(t) for t in eligible[tr]],
                           key=lambda x: x["outcome_pnl"])[:8]
                for tr in eligible
            },
            "best_trigger":  best_trig,
            "worst_trigger": worst_trig,
            "stats":         stats,
        },
    }


def _diag_lesson_capture_rate(trades: list[dict]) -> dict | None:
    """
    Fraction of trades that have a `lesson` recorded. The lesson column is
    the single best behavioural-learning signal in the journal — writing
    one forces reflection on what worked. Surfaces low capture rates as a
    discipline gap; flags high capture + outperformance as good.

    Sample-size guard: ≥6 judged trades total before firing.
    """
    judged = [
        t for t in trades
        if t.get("is_win") is not None and not t.get("_sell_dedup", False)
    ]
    if len(judged) < 6:
        return None

    def _has_lesson(t):
        return bool((t.get("lesson") or "").strip())

    with_lesson    = [t for t in judged if _has_lesson(t)]
    without_lesson = [t for t in judged if not _has_lesson(t)]
    capture_rate   = len(with_lesson) / len(judged) * 100.0

    severity:   str
    detection:  str
    action:     str | None

    if capture_rate < 25:
        severity = "note"
        detection = (
            f"Only <b>{len(with_lesson)}/{len(judged)}</b> trades "
            f"(<b>{capture_rate:.0f}%</b>) have a lesson recorded. The "
            "<code>lesson</code> column is the single best behavioural-learning "
            "signal — writing forces reflection on what worked and what didn't."
        )
        action = (
            "Add a lesson on every trade going forward — even one sentence. "
            "Patterns only emerge when the data is captured."
        )
    elif capture_rate >= 60:
        # If both buckets have ≥3, do a win-rate comparison
        if len(with_lesson) >= 3 and len(without_lesson) >= 3:
            wl_wins  = sum(1 for t in with_lesson    if t["is_win"])
            wol_wins = sum(1 for t in without_lesson if t["is_win"])
            wl_wr    = wl_wins  / len(with_lesson)    * 100.0
            wol_wr   = wol_wins / len(without_lesson) * 100.0
            if (wl_wr - wol_wr) >= 15:
                severity = "good"
                detection = (
                    f"<b>{capture_rate:.0f}%</b> capture rate — and trades "
                    f"with lessons win <b>{wl_wr:.0f}%</b> vs <b>{wol_wr:.0f}%</b> "
                    "without. Reflection is paying off in measurable outperformance."
                )
                action = None
            else:
                severity = "good"
                detection = (
                    f"Strong reflection discipline: <b>{capture_rate:.0f}%</b> of "
                    "trades have a lesson recorded. Win-rate gap with/without is "
                    "small but the habit is the right one."
                )
                action = None
        else:
            severity = "good"
            detection = (
                f"Strong reflection discipline: <b>{capture_rate:.0f}%</b> of "
                "trades have a lesson recorded."
            )
            action = None
    else:
        # 25–60% range — middling, no clear pattern yet
        return None

    return {
        "pattern_key":    "lesson_capture_rate",
        "pattern":        "Lesson-Capture Rate",
        "severity":       severity,
        "detection":      detection,
        "action":         action,
        "evidence":       {
            "n_with_lesson":    len(with_lesson),
            "n_without_lesson": len(without_lesson),
            "capture_rate":     round(capture_rate, 1),
        },
        "related_trades": {
            "with_lesson":    sorted([_compact_trade(t) for t in with_lesson],
                                     key=lambda x: x["date"] or date.min, reverse=True)[:6],
            "without_lesson": sorted([_compact_trade(t) for t in without_lesson],
                                     key=lambda x: x["date"] or date.min, reverse=True)[:6],
        },
    }


_WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _diag_day_of_week_timing(trades: list[dict]) -> dict | None:
    """
    Outcomes broken down by trade-execution weekday. Flags days where the
    win rate is materially worse than other days — useful when a calendar
    pattern is hurting (e.g. Friday entries dying on weekend gaps).

    Sample-size guards:
      - ≥10 judged trades total
      - ≥2 distinct weekdays each with ≥2 trades
      - Spread between best and worst weekday ≥30pp before firing
    """
    by_wd: dict[int, list[dict]] = defaultdict(list)
    for t in trades:
        if t.get("is_win") is None or t.get("_sell_dedup", False):
            continue
        d = t.get("_trade_date")
        if d is None or not hasattr(d, "weekday"):
            continue
        by_wd[d.weekday()].append(t)

    total    = sum(len(g) for g in by_wd.values())
    eligible = {wd: ts for wd, ts in by_wd.items() if len(ts) >= 2}
    if total < 10 or len(eligible) < 2:
        return None

    stats: dict[int, dict] = {}
    for wd, ts in eligible.items():
        wins = sum(1 for t in ts if t["is_win"])
        net  = sum(t["outcome_pnl"] for t in ts)
        stats[wd] = {
            "n_trades": len(ts),
            "n_wins":   wins,
            "win_rate": wins / len(ts) * 100.0,
            "net_pnl":  round(net, 2),
        }
    sorted_days = sorted(stats.items(), key=lambda x: x[1]["win_rate"])
    worst_wd, worst_stat = sorted_days[0]
    best_wd,  best_stat  = sorted_days[-1]
    spread = best_stat["win_rate"] - worst_stat["win_rate"]
    if spread < 30:
        return None

    worst_name = _WEEKDAY_NAMES[worst_wd]
    best_name  = _WEEKDAY_NAMES[best_wd]
    severity   = "concern" if worst_stat["net_pnl"] < 0 else "note"

    detection = (
        f"<b>{worst_name}</b> trades win <b>{worst_stat['win_rate']:.0f}%</b> "
        f"({worst_stat['n_wins']}/{worst_stat['n_trades']}) vs <b>{best_name}</b> "
        f"<b>{best_stat['win_rate']:.0f}%</b> "
        f"({best_stat['n_wins']}/{best_stat['n_trades']}) — "
        f"<b>{spread:.0f}pp gap</b> by weekday."
    )
    action = (
        f"Consider deferring new entries on <b>{worst_name}</b>s — at minimum, "
        "raise the conviction bar (composite ≥ 75) before acting that day. "
        "Calendar timing may be a hidden drag."
    )

    return {
        "pattern_key":    "day_of_week_timing",
        "pattern":        "Day-of-Week Timing",
        "severity":       severity,
        "detection":      detection,
        "action":         action,
        "evidence":       {
            "by_weekday": {_WEEKDAY_NAMES[wd]: s for wd, s in stats.items()},
            "worst_day":  worst_name,
            "best_day":   best_name,
            "spread_pp":  round(spread, 1),
        },
        "related_trades": {
            "by_weekday": {
                _WEEKDAY_NAMES[wd]: sorted([_compact_trade(t) for t in eligible[wd]],
                                            key=lambda x: x["outcome_pnl"])[:6]
                for wd in eligible
            },
            "worst_day": worst_name,
            "best_day":  best_name,
            "stats":     {_WEEKDAY_NAMES[wd]: s for wd, s in stats.items()},
        },
    }


_SEVERITY_RANK = {"concern": 0, "note": 1, "good": 2}


def build_recommendations(trades: list[dict]) -> list[dict]:
    """
    Run every Lens-3 diagnostic and return the populated recommendations,
    sorted concern → note → good. Empty list when data is too thin for any
    diagnostic to fire — UI should soft-fail with a "keep logging" caption.
    """
    diagnostics = (
        _diag_holding_period_imbalance,
        _diag_signal_defying_bias,
        _diag_vs_spy_drag,
        _diag_re_entered_tickers,
        _diag_trigger_type_effectiveness,
        _diag_lesson_capture_rate,
        _diag_day_of_week_timing,
    )
    out: list[dict] = []
    for fn in diagnostics:
        try:
            rec = fn(trades)
        except Exception:
            rec = None
        if rec:
            out.append(rec)
    out.sort(key=lambda r: _SEVERITY_RANK.get(r["severity"], 99))
    return out


def tile_tone(m: dict) -> str:
    """
    Tone of one 🪞 Track Record tile (App-Followed / Deviated / Panic-window).

    'thin'   : fewer than TRACK_RECORD_MIN_JUDGED judged trades (or no win rate) —
               a 1/1 or 2/2 tile must not read green.
    'strong' : win rate >= TRACK_RECORD_WIN_RATE_STRONG_PCT.
    'mixed'  : win rate >= TRACK_RECORD_WIN_RATE_WEAK_PCT.
    'weak'   : below that.
    app.py maps the tone to a colour only.
    """
    if (m.get("n_judged") or 0) < TRACK_RECORD_MIN_JUDGED:
        return "thin"
    wr = m.get("win_rate")
    if wr is None:
        return "thin"
    if wr >= TRACK_RECORD_WIN_RATE_STRONG_PCT:
        return "strong"
    if wr >= TRACK_RECORD_WIN_RATE_WEAK_PCT:
        return "mixed"
    return "weak"


def _facts_label(metrics: dict, trades: list[dict], ov_pnl) -> str:
    """
    Facts line for the 🪞 Track Record chip: buy counts by who made the call, net
    P&L and (when 3+ closed trades have a SPY comparison) how many beat SPY. A part
    whose source is missing is left out, never shown as 0.
    """
    parts: list[str] = []
    afb = metrics.get("app_followed_buys")
    dvb = metrics.get("deviated_buys")
    dsb = metrics.get("discretionary_buys")
    if isinstance(afb, dict) and afb.get("n_trades") is not None:
        parts.append(f"App-followed buys {afb['n_trades']}")
    if isinstance(dvb, dict) and dvb.get("n_trades") is not None:
        parts.append(f"deviated buys {dvb['n_trades']}")
    if isinstance(dsb, dict) and dsb.get("n_trades") is not None:
        parts.append(f"discretionary buys {dsb['n_trades']}")
    if ov_pnl is not None:
        parts.append(f"net P&L {_sd(ov_pnl, 0)}")
    try:
        spy = _diag_vs_spy_drag(trades)
    except Exception:
        spy = None
    if spy:
        ev = spy["evidence"]
        parts.append(f"beat SPY {ev['beat_spy']} of {ev['n_closed']}")
    return " · ".join(parts)


def build_insights(metrics: dict, trades: list[dict],
                   position_discipline: dict | None = None,
                   sector_mix_data:     dict | None = None,
                   rolling_wr_series:   list | None = None) -> dict:
    """
    Derive a rule-based summary of what the trade data shows.

    Returns:
      verdict        : 'thin' | 'facts' (no coloured verdict since 2026-12-16)
      verdict_label  : display chip text (a facts line, or the thin-data text)
      verdict_color  : hex for the chip (always neutral)
      verdict_msg    : one-sentence framing
      findings       : list of bullet-point strings (auto-generated, only the
                       ones with enough underlying data — never speculative)
      next_move      : one-sentence action keyed off the strongest finding
      data_thin      : bool — True when window has too few judged trades to
                       draw conclusions; UI should soften the verdict
    """
    af = metrics.get("app_followed", {}) or {}
    dv = metrics.get("deviated", {})     or {}
    pw = metrics.get("panic_window", {}) or {}
    ov = metrics.get("overall", {})      or {}

    findings: list[str] = []
    actions:  list[str] = []   # ordered by strength; we pick the top one

    af_judged = af.get("n_judged", 0)
    dv_judged = dv.get("n_judged", 0)
    pw_n      = pw.get("n_trades", 0)
    ov_judged = ov.get("n_judged", 0)
    af_wr     = af.get("win_rate") or 0
    dv_wr     = dv.get("win_rate") or 0
    pw_wr     = pw.get("win_rate") or 0
    pw_pnl    = pw.get("net_pnl",  0.0)
    af_pnl    = af.get("net_pnl",  0.0)
    dv_pnl    = dv.get("net_pnl",  0.0)
    ov_pnl    = ov.get("net_pnl",  0.0)

    # ── Finding 1: signal-compliance comparison (BUY rows only) ──────────────
    # TrackRecordAlphaAdvice: advice only when the gap is at least TRACK_RECORD_MIN_EDGE_PP
    # AND passes Fisher's exact test at TRACK_RECORD_EDGE_CONFIDENCE (track_record_edge).
    # No "*_buys" buckets in `metrics` = no finding (never the all-trade buckets).
    afb = metrics.get("app_followed_buys")
    dvb = metrics.get("deviated_buys")
    if isinstance(afb, dict) and isinstance(dvb, dict):
        _a, _n = afb.get("n_wins"), afb.get("n_judged")
        _b, _m = dvb.get("n_wins"), dvb.get("n_judged")
        _cmp = _judgment_vs_app(_a, _n, _b, _m)
        _state = _cmp["state"]
        if _state != "none":
            _af_wr, _dv_wr, _spread = _cmp["af_wr"], _cmp["dv_wr"], _cmp["spread"]
            if _state == "app_better":
                findings.append(
                    f"App-followed buys won <b>{_af_wr:.0f}%</b> ({_a}/{_n}) vs deviated "
                    f"buys <b>{_dv_wr:.0f}%</b> ({_b}/{_m}): a {_spread:.0f}-point gap that "
                    "is unlikely to be chance at these counts."
                )
                actions.append(
                    "Trust app signals on the next entry; revisit the deviation_reason "
                    "before acting on external info next time."
                )
            elif _state == "judgment_better":
                findings.append(
                    f"Deviated buys won <b>{_dv_wr:.0f}%</b> ({_b}/{_m}) vs app-followed "
                    f"buys <b>{_af_wr:.0f}%</b> ({_a}/{_n}): your own entry calls are "
                    f"winning more often by {abs(_spread):.0f} points, unlikely to be "
                    "chance at these counts."
                )
                actions.append(
                    "Your own entry calls are winning more often — keep documenting "
                    "deviation_reason in the journal so the pattern stays reproducible."
                )
            elif _state == "unproven":
                findings.append(
                    f"App-followed buys won <b>{_af_wr:.0f}%</b> ({_a}/{_n}) vs deviated "
                    f"buys <b>{_dv_wr:.0f}%</b> ({_b}/{_m}). A gap this size could still be "
                    "chance with this few trades, so there is no call yet on which does better."
                )
            else:   # "similar"
                findings.append(
                    f"App-followed and deviated buys win at similar rates "
                    f"(<b>{_af_wr:.0f}%</b> of {_n} vs <b>{_dv_wr:.0f}%</b> of {_m}) — "
                    "no clear edge from either approach yet."
                )

    # ── Finding 2: panic-window cost/benefit ─────────────────────────────────
    if pw_n >= TRACK_RECORD_PANIC_MIN_TRADES:
        if pw_pnl <= -TRACK_RECORD_PANIC_PNL_USD:
            findings.append(
                f"Trades on panic days (S&P ≤ -1.5%) cost "
                f"<b style='color:#fca5a5'>${abs(pw_pnl):,.0f}</b> across "
                f"<b>{pw_n}</b> trades."
            )
            actions.append(
                "Panic-day entries have cost money here; 📈 Grow Today's gates "
                "decide when new entries are open."
            )
        elif (pw_pnl >= TRACK_RECORD_PANIC_PNL_USD
              and pw_wr >= TRACK_RECORD_WIN_RATE_STRONG_PCT):
            _pw_txt = (
                f"Panic-day trades (buys and sells) won <b>{pw_wr:.0f}%</b> for net "
                f"<b style='color:#86efac'>+${pw_pnl:,.0f}</b>."
            )
            # Buy-only clause: shown only with enough panic-day BUY rows.
            pwb = metrics.get("panic_window_buys")
            if (isinstance(pwb, dict)
                    and (pwb.get("n_judged") or 0) >= TRACK_RECORD_PANIC_MIN_TRADES
                    and pwb.get("win_rate") is not None):
                _pw_txt += (
                    f" Buys on those days: <b>{pwb['win_rate']:.0f}%</b> won "
                    f"({pwb.get('n_wins')}/{pwb.get('n_judged')})."
                )
            findings.append(_pw_txt)
            actions.append(
                "Panic-day results describe this window, not an entry signal; "
                "📈 Grow Today's gates decide when new entries are open."
            )

    # ── Finding 3: best & worst trade highlight ──────────────────────────────
    # Dedup SELLs whose realized portion is already embedded in a matching BUY
    # so we don't surface "Worst: NFLX SELL -$91" when the BUY position-level
    # outcome (-$391) is the more honest answer.
    judged = [
        t for t in trades
        if t.get("is_win") is not None and not t.get("_sell_dedup", False)
    ]
    if judged:
        best  = max(judged, key=lambda t: t["outcome_pnl"])
        worst = min(judged, key=lambda t: t["outcome_pnl"])
        if best["outcome_pnl"] > 0 or worst["outcome_pnl"] < 0:
            findings.append(
                f"Best: <b>{best['ticker']}</b> {best['action']} "
                f"<b style='color:#86efac'>{_sd(best['outcome_pnl'], 0)}</b> · "
                f"Worst: <b>{worst['ticker']}</b> {worst['action']} "
                f"<b style='color:#fca5a5'>{_sd(worst['outcome_pnl'], 0)}</b>."
            )

    # ── Finding 4: position-size discipline (single-name ceiling 15%) ────────
    if position_discipline and position_discipline.get("n_trades", 0) >= 3:
        n_over = position_discipline.get("n_over_ceiling", 0)
        max_pct = position_discipline.get("max_size_pct") or 0
        ceil   = position_discipline.get("ceiling_threshold", SINGLE_NAME_CEILING)
        if n_over >= 1:
            findings.append(
                f"<b>{n_over}</b> trade{'s' if n_over != 1 else ''} exceeded the "
                f"<b>{ceil:.0f}%</b> single-name ceiling — largest position size "
                f"was <b>{max_pct:.1f}%</b> of portfolio."
            )
            actions.append(
                f"Trim position sizes below the {ceil:.0f}% single-name ceiling — "
                "concentration above this amplifies idiosyncratic risk."
            )

    # ── Finding 5: sector concentration of trade activity ────────────────────
    if sector_mix_data and sector_mix_data.get("n_sectors", 0) >= 1:
        top_pct = sector_mix_data.get("top_sector_pct") or 0
        top_sec = sector_mix_data.get("top_sector")
        n_secs  = sector_mix_data.get("n_sectors", 0)
        elev    = sector_mix_data.get("elevated_threshold", SECTOR_ELEVATED)
        # Need ≥4 trades total before sector-concentration finding is meaningful
        total_trades = sum(s.get("n_trades", 0) for s in sector_mix_data.get("sectors", []))
        if total_trades >= 4 and top_pct > elev and top_sec:
            findings.append(
                f"<b>{top_pct:.0f}%</b> of your trades are in <b>{top_sec}</b> "
                f"({n_secs} sector{'s' if n_secs != 1 else ''} total) — above "
                f"the <b>{elev:.0f}%</b> concentration warn level."
            )
            actions.append(
                "Broaden trade entries across sectors — over-concentration in one "
                "sector means a single regime shift hits multiple positions."
            )

    # ── Finding 6: win-rate trend direction (trailing vs. overall) ───────────
    if rolling_wr_series and len(rolling_wr_series) >= 1 and ov_judged >= 6:
        # Compare the most recent trailing-N win rate to the overall
        latest_trailing = rolling_wr_series[-1].get("win_rate", 0)
        overall_wr      = ov.get("win_rate") or 0
        spread          = latest_trailing - overall_wr
        if spread >= _TREND_SPREAD_PP:
            findings.append(
                f"Win rate trending <b style='color:#86efac'>up</b>: trailing-"
                f"{rolling_wr_series[-1]['window']} is <b>{latest_trailing:.0f}%</b> "
                f"vs overall <b>{overall_wr:.0f}%</b> ({spread:+.0f}pp)."
            )
        elif spread <= -_TREND_SPREAD_PP:
            findings.append(
                f"Win rate trending <b style='color:#fca5a5'>down</b>: trailing-"
                f"{rolling_wr_series[-1]['window']} is <b>{latest_trailing:.0f}%</b> "
                f"vs overall <b>{overall_wr:.0f}%</b> ({spread:+.0f}pp)."
            )
            actions.append(
                "Recent decision quality has slipped — pause and re-read your "
                "last few `deviation_reason`/`lesson` notes for the common thread."
            )

    # ── Verdict tier ─────────────────────────────────────────────────────────
    data_thin = ov_judged < TRACK_RECORD_MIN_JUDGED

    if data_thin:
        verdict       = "thin"
        verdict_label = "⏳ Not enough data yet"
        verdict_color = "#94a3b8"
        verdict_msg   = (
            f"Only {ov_judged} judged trade{'s' if ov_judged != 1 else ''} in this "
            "window. Findings will sharpen as you accumulate more history — try a "
            "longer look-back or keep logging."
        )
    else:
        # TrackRecordVerdictLiterals (owner 2026-12-16): facts only, no coloured
        # verdict. One trade flips a small-sample rate, so no On Track / Course
        # Correction call is made here.
        verdict       = "facts"
        verdict_color = "#94a3b8"
        verdict_label = _facts_label(metrics, trades, ov_pnl)
        verdict_msg   = (
            "Facts for this window, not a verdict: in a small sample one trade "
            "flips the rate, and stop-out sells count as losses."
        )

    next_move = actions[0] if actions else None
    # Provide a generic action when no rule fired but data isn't thin
    if next_move is None and not data_thin:
        if ov_pnl < 0:
            next_move = (
                "Review the losing trades' deviation_reason / lesson columns for "
                "the common thread. Whether to open new positions is "
                "📈 Grow Today's call."
            )
        else:
            next_move = (
                "Keep the current cadence — sample size is still building. "
                "Stay disciplined on the signal-compliance log."
            )

    return {
        "verdict":       verdict,
        "verdict_label": verdict_label,
        "verdict_color": verdict_color,
        "verdict_msg":   verdict_msg,
        "findings":      findings,
        "next_move":     next_move,
        "data_thin":     data_thin,
    }


def spy_period_for(lookback_days) -> str:
    """The SPY history period the Track Record page fetches for a lookback: "6mo" for a
    lookback of 90 days or more (or 0 = all time), else "3mo". Pure; the one rule the page
    and the weekly debrief share."""
    return "6mo" if lookback_days >= 90 or lookback_days == 0 else "3mo"


def build_trade_review(
    trades_df,
    current_prices: dict[str, float] | None,
    spy_history_df,
    today: date,
    lookback_days: int = 14,
) -> dict:
    """
    Build the Trade Review payload.

    Returns:
      trades         — chronological list of per-trade scorecard dicts
      metrics        — {app_followed, deviated, discretionary, panic_window, overall,
                        app_followed_buys, deviated_buys, discretionary_buys,
                        panic_window_buys (BUY rows only; the first two feed Finding 1,
                        all four feed the facts line / Finding 2)}
      window_start   — date — beginning of the lookback window
      window_end     — date — today
      lookback_days  — int (echoed)
      spy_available  — bool — whether SPY history was usable (drives UI hint)
    """
    if lookback_days <= 0:
        window_start = date.min
    else:
        window_start = today - timedelta(days=lookback_days)

    # ── Normalize journal rows in window ─────────────────────────────────────
    # Excludes synthetic SPLIT rows — they're holdings-adjustment records, not
    # trades, and Trade Review's behavioural analysis only cares about real
    # BUY/SELL decisions. The FIFO matcher would ignore them anyway (its
    # action check is "BUY in" / "SELL in"), but filtering at source keeps
    # bucket counts (panic_window, etc.) honest.
    rows: list[dict] = []
    if trades_df is not None and len(trades_df) > 0:
        for _, r in trades_df.iterrows():
            td = _to_date(r.get("traded_at"))
            if td is None or td < window_start:
                continue
            _act = str(r.get("action", "") or "").upper()
            if "SPLIT" in _act:
                continue
            rows.append({
                "id":               r.get("id"),
                "ticker":           str(r.get("ticker", "")).upper(),
                "action":           str(r.get("action", "")),
                "shares":           _f(r.get("shares")),
                "price":            _f(r.get("price")),
                "cost_basis":       _f(r.get("cost_basis")),
                "realized_pnl":     _f(r.get("realized_pnl")),
                "trigger_type":     str(r.get("trigger_type", "") or ""),
                "signal_seen":      str(r.get("signal_seen", "") or ""),
                "followed_signal":  r.get("followed_signal"),
                "deviation_reason": str(r.get("deviation_reason", "") or ""),
                "lesson":           str(r.get("lesson", "") or ""),
                "notes":            str(r.get("notes", "") or ""),
                "_trade_date":      td,
                "traded_at":        r.get("traded_at"),
            })

    # ── FIFO-pair sells against buys (for closed-buy outcomes) ───────────────
    pairing          = _pair_sells_to_buys(rows)
    match_map        = pairing["matches"]
    matched_sell_ids = pairing["matched_sell_ids"]

    # ── Build outcome + category + panic-flag per trade ──────────────────────
    spy_daily_returns = _build_spy_returns(spy_history_df)
    current_prices    = current_prices or {}

    trades_with_outcome: list[dict] = []
    for r in rows:
        outcome      = _per_trade_outcome(
            r,
            match_map.get(r["id"]) if "BUY" in r["action"].upper() else None,
            current_prices.get(r["ticker"]),
            today,
            spy_history_df,
        )
        category     = _classify(r["followed_signal"])
        sp_ret_today = spy_daily_returns.get(r["_trade_date"])
        panic_flag   = sp_ret_today is not None and sp_ret_today <= _PANIC_THRESHOLD_PCT
        # Mark SELL rows whose realized P&L is already captured in a matching BUY
        # row's outcome — those are deduped out of bucket aggregates to avoid
        # double-counting the realized portion of the same economic event.
        sell_matched_to_in_window_buy = (
            "SELL" in r["action"].upper() and r["id"] in matched_sell_ids
        )
        trades_with_outcome.append({
            **r,
            **outcome,
            "category":              category,
            "panic_window":          panic_flag,
            "spy_pct_on_date":       sp_ret_today,
            "_sell_dedup":           sell_matched_to_in_window_buy,
        })

    # ── Sort chronologically (newest first for display) ──────────────────────
    trades_with_outcome.sort(
        key=lambda t: (t["_trade_date"] or date.min, t["id"] or 0),
        reverse=True,
    )

    # ── Headline metrics by bucket ───────────────────────────────────────────
    metrics = {
        "app_followed":  _bucket_metrics(trades_with_outcome, lambda t: t["category"] == "app_followed"),
        "deviated":      _bucket_metrics(trades_with_outcome, lambda t: t["category"] == "deviated"),
        # BUY rows only: the "judgment vs app" finding compares entries (TrackRecordAlphaAdvice).
        "app_followed_buys": _bucket_metrics(
            trades_with_outcome,
            lambda t: t["category"] == "app_followed" and "BUY" in str(t.get("action", "")).upper()),
        "deviated_buys": _bucket_metrics(
            trades_with_outcome,
            lambda t: t["category"] == "deviated" and "BUY" in str(t.get("action", "")).upper()),
        # BUY rows with a blank / "discretionary" answer: in neither buy bucket above
        # (TrackRecordOwnBuysUndercount); shown as the third count in the facts line.
        "discretionary_buys": _bucket_metrics(
            trades_with_outcome,
            lambda t: t["category"] == "discretionary" and "BUY" in str(t.get("action", "")).upper()),
        "discretionary": _bucket_metrics(trades_with_outcome, lambda t: t["category"] == "discretionary"),
        "panic_window":  _bucket_metrics(trades_with_outcome, lambda t: t["panic_window"]),
        # BUY rows on panic days only (PanicWindowBuyNudge): the buy-only clause of Finding 2.
        "panic_window_buys": _bucket_metrics(
            trades_with_outcome,
            lambda t: t["panic_window"] and "BUY" in str(t.get("action", "")).upper()),
        "overall":       _bucket_metrics(trades_with_outcome, lambda _t: True),
    }

    return {
        "trades":        trades_with_outcome,
        "metrics":       metrics,
        "window_start":  window_start.isoformat() if window_start != date.min else "all-time",
        "window_end":    today.isoformat(),
        "lookback_days": lookback_days,
        "spy_available": bool(spy_daily_returns),
    }

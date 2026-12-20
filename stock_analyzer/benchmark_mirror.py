"""
Benchmark Mirror — shadow portfolio comparison.

Computes a "shadow portfolio" that invested the same cash flows (baseline +
deposits/withdrawals from account_flows) into a benchmark ticker (SPY, QQQ)
instead of individual stocks. Enables a fair money-weighted comparison
between active stock-picking and passive investing.

All functions are pure computation (no Streamlit, no DB calls). The caller
is responsible for fetching data and caching results.
"""

import pandas as pd
import pytz as _pytz
from datetime import date as _date, timedelta as _td
from typing import Optional

_ET = _pytz.timezone("America/New_York")


def fetch_benchmark_prices(ticker: str, start: _date, end: _date) -> dict[str, float]:
    """
    Fetch daily adjusted closing prices for a benchmark ticker via yfinance.
    Returns {date_str: close_price}. Returns {} on any failure — callers must
    gate on an empty dict before rendering.
    """
    try:
        import yfinance as yf
        from stock_analyzer import yf_watch
        raw = yf_watch.watched("benchmark_mirror", yf.download)(
            ticker,
            start=str(start),
            end=str(end + _td(days=1)),   # yfinance end is exclusive
            progress=False,
            auto_adjust=True,
            multi_level_index=False,
        )
        if raw.empty or "Close" not in raw.columns:
            return {}
        return {
            str(idx.date()): float(p)
            for idx, p in raw["Close"].items()
            if pd.notna(p)
        }
    except Exception:
        return {}


def price_on_or_before(prices: dict[str, float], target: _date) -> float | None:
    """Return the benchmark close on target or the nearest prior trading day (up to 5 days back)."""
    for delta in range(6):
        p = prices.get(str(target - _td(days=delta)))
        if p is not None:
            return p
    return None


def _flow_date(raw) -> _date | None:
    try:
        return _date.fromisoformat(str(raw)) if raw else None
    except ValueError:
        return None


def _window_flows(flows: list[dict], last_day: _date) -> list[tuple[_date, str, float]]:
    """The one place that decides which account_flows rows the shadow portfolio
    invests, shared by build_shadow_portfolio and build_benchmark_curve so the KPI
    and the chart can't diverge.

    Returns [(flow_date, flow_type, signed_amount)] in input order. Window, matching
    account.baseline_anchor + the (baseline, end] window of
    account.money_weighted_return: when a baseline row exists, only the EARLIEST
    baseline row is kept (the anchor; earliest flow_date as a string, first in the
    list on a tie), plus deposit/withdrawal rows dated strictly after the anchor
    date and on or before `last_day`. A flow ON the anchor date is already inside
    the baseline amount; later baseline rows are ignored. An unreadable anchor
    date leaves no lower bound to apply (only `last_day` is enforced). With NO
    baseline row there is no anchor to window against, so every deposit/withdrawal
    row is kept, as before (My Edge gates on a baseline before calling).
    Non-positive / unparseable amounts, unreadable dates and unknown flow types
    are skipped."""
    baselines = [f for f in flows
                 if str(f.get("flow_type") or "").strip().lower() == "baseline"]
    anchor = (sorted(baselines, key=lambda f: str(f.get("flow_date") or ""))[0]
              if baselines else None)
    anchor_date = _flow_date(anchor.get("flow_date")) if anchor is not None else None

    out: list[tuple[_date, str, float]] = []
    for f in flows:
        ftype = str(f.get("flow_type") or "").strip().lower()
        if ftype not in ("baseline", "deposit", "withdrawal"):
            continue
        if anchor is not None and ftype == "baseline" and f is not anchor:
            continue  # only the earliest baseline row is the anchor
        try:
            amount = float(f.get("amount") or 0.0)
        except (TypeError, ValueError):
            continue
        if amount <= 0:
            continue
        fd = _flow_date(f.get("flow_date"))
        if fd is None:
            continue
        if anchor is not None and ftype != "baseline":
            if (anchor_date is not None and fd <= anchor_date) or fd > last_day:
                continue
        out.append((fd, ftype, amount if ftype != "withdrawal" else -amount))
    return out


def build_shadow_portfolio(
    flows: list[dict],
    prices: dict[str, float],
    today: _date,
) -> dict:
    """
    Compute what the user's cash flows would be worth today if every dollar
    had been invested in the benchmark instead of individual stocks.

    `flows` is the raw list from db.load_account_flows() — rows with
    flow_type in ('baseline', 'deposit', 'withdrawal').

    Flow window, matching account.baseline_anchor + the (baseline, today]
    window of account.money_weighted_return: when a baseline row exists, only
    the EARLIEST baseline row is invested (the anchor), plus deposit/withdrawal
    rows dated strictly after the anchor date and on or before `today`; later
    baseline rows and any flow outside that window are ignored (a flow ON the
    anchor date is already inside the baseline amount). When no baseline row
    exists there is no anchor to window against, so every deposit/withdrawal row
    is invested as before (My Edge gates on a baseline before calling this).

    Returns:
        shadow_ending_value  float | None  — current shadow portfolio value
        flow_attribution     list[dict]    — per-flow breakdown
        total_invested       float         — sum of all positive cash flows
    """
    today_price = price_on_or_before(prices, today)
    if today_price is None or not flows:
        return {"shadow_ending_value": None, "flow_attribution": [], "total_invested": 0.0}

    attribution: list[dict] = []
    total_units  = 0.0
    total_invested = 0.0

    for fd, ftype, signed in _window_flows(flows, today):
        fp = price_on_or_before(prices, fd)
        if fp is None or fp <= 0:
            continue

        units  = signed / fp
        total_units += units
        if signed > 0:
            total_invested += signed

        current_value = round(units * today_price, 2)
        attribution.append({
            "date":           fd,
            "flow_type":      ftype,
            "amount":         signed,
            "price_at_entry": round(fp, 2),
            "units":          round(units, 6),
            "current_value":  current_value,
            "gain_loss":      round(current_value - signed, 2),
            "return_pct":     round((current_value / signed - 1) * 100, 2) if signed != 0 else None,
        })

    shadow_ending_value = round(total_units * today_price, 2)
    return {
        "shadow_ending_value": shadow_ending_value,
        "flow_attribution":    attribution,
        "total_invested":      round(total_invested, 2),
    }


def build_benchmark_curve(
    prices: dict[str, float],
    flows: list[dict],
    start: _date,
    end: _date,
) -> dict[str, dict]:
    """
    Build a daily series indexed to 100 at `start` for the benchmark AND the
    shadow portfolio value. Returns {date_str: {benchmark_idx, shadow_value}}.

    Used for the Cumulative Growth chart. The shadow_value series starts at
    zero before the first cash flow and grows as units accumulate.
    """
    dates_in_range = sorted(d for d in prices if str(start) <= d <= str(end))
    if not dates_in_range:
        return {}

    base_price = price_on_or_before(prices, start)
    if not base_price:
        return {}

    # (date, signed_amount) pairs, windowed by the same helper as the shadow KPI
    # (anchor baseline, flows strictly after it; a flow still only enters the shadow
    # from its own date onward, below).
    valid_flows: list[tuple[_date, float]] = [
        (fd, signed) for fd, _ftype, signed in _window_flows(flows, end)
    ]
    valid_flows.sort(key=lambda x: x[0])

    result: dict[str, dict] = {}
    cum_units = 0.0
    flow_idx  = 0

    for d_str in dates_in_range:
        d = _date.fromisoformat(d_str)
        # Apply flows whose date falls on or before this trading day
        while flow_idx < len(valid_flows) and valid_flows[flow_idx][0] <= d:
            fd, signed = valid_flows[flow_idx]
            fp = price_on_or_before(prices, fd)
            if fp and fp > 0:
                cum_units += signed / fp
            flow_idx += 1

        price = prices[d_str]
        result[d_str] = {
            "benchmark_idx": round(price / base_price * 100, 4),
            "shadow_value":  round(cum_units * price, 2),
        }

    return result


def build_drawdown_series(prices: dict[str, float], start: _date, end: _date) -> dict[str, float]:
    """
    Benchmark drawdown from peak (%) over the date range.
    Returns {date_str: drawdown_pct} where values are ≤ 0.
    """
    dates_in_range = sorted(d for d in prices if str(start) <= d <= str(end))
    if not dates_in_range:
        return {}

    result: dict[str, float] = {}
    peak = prices[dates_in_range[0]]
    for d_str in dates_in_range:
        p = prices[d_str]
        if p > peak:
            peak = p
        dd = round((p / peak - 1) * 100, 2)
        result[d_str] = dd
    return result


def compute_shadow_mwr(
    baseline_value: float,
    baseline_date: _date,
    shadow_ending_value: float,
    today: _date,
    flows: list[dict],
) -> dict | None:
    """
    Modified Dietz money-weighted return for the shadow portfolio,
    using the same formula (and the same (baseline_date, today] flow window)
    as account.money_weighted_return so the two returns are directly comparable.

    Returns {period_return_pct, annualized_pct, days} or None.
    """
    days = (today - baseline_date).days
    if days <= 0 or shadow_ending_value is None:
        return None

    net_flow  = 0.0
    weighted  = 0.0
    for f in flows:
        ftype = str(f.get("flow_type") or "").strip().lower()
        if ftype not in ("deposit", "withdrawal"):
            continue
        fd_raw = f.get("flow_date")
        try:
            fd = _date.fromisoformat(str(fd_raw)) if fd_raw else None
        except ValueError:
            fd = None
        # (baseline_date, today]: a flow ON the baseline date is already inside
        # baseline_value (same rule as account.money_weighted_return).
        if fd is None or fd <= baseline_date or fd > today:
            continue
        try:
            amt = float(f.get("amount") or 0.0)
        except (TypeError, ValueError):
            continue
        signed  = amt if ftype == "deposit" else -amt
        net_flow += signed
        w = ((today - fd).days / days) if days > 0 else 0.0
        weighted += signed * w

    denom = float(baseline_value) + weighted
    if denom <= 0:
        return None

    gain           = float(shadow_ending_value) - float(baseline_value) - net_flow
    period_return  = gain / denom
    annualized     = ((1 + period_return) ** (365.0 / days) - 1) if days >= 30 and (1 + period_return) > 0 else None

    return {
        "days":              days,
        "period_return_pct": round(period_return * 100, 2),
        "annualized_pct":    round(annualized * 100, 2) if annualized is not None else None,
    }


def beta_adjusted_alpha(
    actual_return_pct: Optional[float],
    benchmark_return_pct: Optional[float],
    portfolio_beta: Optional[float],
) -> Optional[float]:
    """
    Alpha after removing the return explained by beta exposure alone.

    expected_from_beta = portfolio_beta * benchmark_return_pct
    beta_adjusted_alpha = actual_return_pct - expected_from_beta

    A raw alpha that collapses toward zero (or goes negative) once beta-adjusted
    means the outperformance was leveraged beta exposure, not stock selection.
    None-safe — any missing input returns None (never fabricates a beta of 1.0).
    """
    if actual_return_pct is None or benchmark_return_pct is None or portfolio_beta is None:
        return None
    expected_from_beta = portfolio_beta * benchmark_return_pct
    return round(actual_return_pct - expected_from_beta, 2)

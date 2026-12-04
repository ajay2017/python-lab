"""Names the held positions two sell checks cannot assess for lack of history (YoungUnprotected).

Why this exists (docs/plans/sell-check-unread-3c.md, finding 2, owner decisions U4 / U5):
a holding too new to have a trend average or a beta is silently skipped by two sell checks.

- Deterioration-unassessed: `exit_advisor.assess_holding` returns None when the
  `SMA_<DETERIORATION_TREND_MA>` column is missing or its last value is NaN, so no
  trend-break or lagging-the-market exit can fire on the name. Same predicate, read here.
- Beta-unmeasured: `exit_advisor.assess_risk_off_derisk` skips a holding whose per-ticker
  beta is None (under `BETA_MIN_RETURNS` daily returns), so the name is never ranked for
  the de-risk trim. Same skip rule (beta None, weight above 0), read here.

Disclosure only: this module creates, removes or resizes nothing and never changes arming.
It is a standing condition, not a lane failure: the callers print its lines in the premarket
email footer (never a fingerprint item, so a young holding alone sends no email), a log
line every run, and the Brief's "not ranked" caption while the de-risk check is armed.

Bars and returns are counted from the frames (no clock, no calendar), so a weekend visit
cannot change a count.

Pure: no clock, no streamlit, no db, no network. Never raises. Plain text only (no `$`,
no `**`, no HTML).
"""
from __future__ import annotations

from stock_analyzer import regime_read
from stock_analyzer import risk_off_check
from stock_analyzer import risk_window
from stock_analyzer.constants import BETA_MIN_RETURNS, DETERIORATION_TREND_MA
from stock_analyzer.technicals import technical_coverage

_MA_COL = f"SMA_{DETERIORATION_TREND_MA}"
_ARMABLE = risk_off_check._ARMABLE   # the fragility severities that can arm the de-risk check


def _is_nan(value) -> bool:
    """The `exit_advisor.assess_holding` NaN test (None or x != x); an unreadable value
    counts as NaN, i.e. unassessed."""
    try:
        return value is None or bool(value != value)
    except Exception:
        return True


def _bars(df) -> int:
    """Finite, non-NaN Close values in the frame (the technical-coverage count)."""
    try:
        return int(technical_coverage(df, {})["bars"])
    except Exception:
        return 0


def _det_unassessed(df):
    """Bars in the frame when the trend average can't be read; None when it can (or there
    is no frame at all, which is a different cause: the price-coverage check names it)."""
    bars = _bars(df)
    if bars <= 0:
        return None
    try:
        if _MA_COL in df.columns and not _is_nan(df[_MA_COL].iloc[-1]):
            return None
    except Exception:
        pass
    return bars


def _returns_by_ticker(held_data, tickers) -> dict:
    """{ticker: own daily returns} for the holdings the book's risk series calls young
    (`risk_window.classify_holdings`, the one definition). A name with enough returns, or
    with no usable Close, is absent: its unmeasured beta then has an unknown cause."""
    try:
        _counted, left_out = risk_window.classify_holdings(
            held_data, tickers, min_returns=BETA_MIN_RETURNS)
        return {x["ticker"]: x["n_returns"] for x in left_out
                if x.get("reason") == "short_history"}
    except Exception:
        return {}


def assess(held_data, port_df):
    """{"det_unassessed": [{"ticker","bars"}], "beta_unmeasured": [{"ticker","returns"}]}
    for the held names the two checks skip, in `port_df` order; None when the inputs
    can't be read. `returns` is None when the beta is missing for a reason other than too
    few own returns. Never raises."""
    try:
        if not isinstance(held_data, dict) or port_df is None \
                or getattr(port_df, "empty", True) or "Ticker" not in port_df.columns:
            return None
        rows = []
        seen: set = set()
        for _, row in port_df.iterrows():
            t = str(row.get("Ticker", "")).upper()
            if not t or t in seen:
                continue
            seen.add(t)
            rows.append((t, row))
        det: list[dict] = []
        beta_names: list[str] = []
        for t, row in rows:
            data = held_data.get(t)
            if not isinstance(data, dict):
                continue
            bars = _det_unassessed(data.get("df"))
            if bars is not None:
                det.append({"ticker": t, "bars": bars})
            # the de-risk pool's own skip rule: beta None, weight above 0
            rm = data.get("risk_metrics")
            beta = rm.get("beta") if isinstance(rm, dict) else None
            try:
                beta = float(beta) if beta is not None else None
            except (TypeError, ValueError):
                beta = None
            try:
                w = float(row.get("Weight (%)"))
            except (TypeError, ValueError):
                w = 0.0
            if beta is None and w > 0:
                beta_names.append(t)
        returns = _returns_by_ticker(held_data, beta_names) if beta_names else {}
        return {
            "det_unassessed": det,
            "beta_unmeasured": [{"ticker": t, "returns": returns.get(t)} for t in beta_names],
        }
    except Exception:
        return None


def derisk_armed(fragility, spy_trend_df, vix) -> bool:
    """True when the risk-off de-risk check is armed: the book is caution or fragile AND the
    market regime reads risk_off. The same two gates `assess_risk_off_derisk` applies (the
    regime through `regime_read.read_regime`, which arms exactly when `risk_off_regime`
    does). Never raises; a bad input is not armed."""
    try:
        if not isinstance(fragility, dict) or fragility.get("severity") not in _ARMABLE:
            return False
        return regime_read.read_regime(spy_trend_df, vix)["state"] == "risk_off"
    except Exception:
        return False


def _items(assess_result, key):
    try:
        items = assess_result.get(key) if isinstance(assess_result, dict) else None
    except Exception:
        return []
    return items if isinstance(items, list) else []


def _count(n: int, singular: str) -> str:
    return f"{n} {singular}" if n == 1 else f"{n} {singular}s"


def _det_lines(items: list) -> list[str]:
    short = [i for i in items if i["bars"] < DETERIORATION_TREND_MA]
    no_avg = [i for i in items if i["bars"] >= DETERIORATION_TREND_MA]
    lines: list[str] = []
    if len(short) == 1:
        i = short[0]
        lines.append(
            f"{i['ticker']}: {_count(i['bars'], 'session')} of price history, fewer than the "
            f"{DETERIORATION_TREND_MA} the deterioration exit check needs, so no trend-break "
            "or lagging-the-market exit can fire on it yet.")
    elif short:
        names = ", ".join(f"{i['ticker']} ({_count(i['bars'], 'session')})" for i in short)
        lines.append(
            f"{names}: fewer than the {DETERIORATION_TREND_MA} sessions the deterioration exit "
            "check needs, so no trend-break or lagging-the-market exit can fire on them yet.")
    # enough bars but the average still reads NaN (e.g. a gap in the window): never claim a
    # short history that isn't there
    if len(no_avg) == 1:
        lines.append(
            f"{no_avg[0]['ticker']}: its {DETERIORATION_TREND_MA}-session average couldn't be "
            "computed, so no trend-break or lagging-the-market exit can fire on it today.")
    elif no_avg:
        lines.append(
            f"{', '.join(i['ticker'] for i in no_avg)}: their {DETERIORATION_TREND_MA}-session "
            "averages couldn't be computed, so no trend-break or lagging-the-market exit can "
            "fire on them today.")
    return lines


def risk_off_unranked_text(assess_result, armed) -> str | None:
    """The "not ranked for the de-risk trim" line, only while the de-risk check is armed
    (U5) and a name's beta is unmeasured; None otherwise. Home prefixes "🛡️ "."""
    if not armed:
        return None
    items = _items(assess_result, "beta_unmeasured")
    if not items:
        return None
    parts = []
    for i in items:
        r = i.get("returns")
        if isinstance(r, int) and not isinstance(r, bool):
            parts.append(f"{i['ticker']} ({_count(r, 'daily return')}; a beta needs {BETA_MIN_RETURNS})")
        else:
            parts.append(f"{i['ticker']} (its beta couldn't be measured)")
    pronoun = "it" if len(parts) == 1 else "them"
    return (f"Not ranked for today's de-risk trim: {', '.join(parts)}. "
            f"Review {pronoun} yourself alongside the de-risk cards.")


def email_lines(assess_result, armed) -> list[str]:
    """The premarket email's footer lines: the deterioration line(s), then the "not ranked"
    line only while the de-risk check is armed. [] when nothing is unassessed."""
    lines = _det_lines(_items(assess_result, "det_unassessed"))
    unranked = risk_off_unranked_text(assess_result, armed)
    if unranked:
        lines.append(unranked)
    return lines


def log_line(assess_result) -> str:
    """"young coverage: deterioration_unassessed=ANT(11/50) beta_unmeasured=ANT(10/20)",
    "young coverage: none", or "young coverage: not checked" when `assess` couldn't run."""
    if not isinstance(assess_result, dict):
        return "young coverage: not checked"
    det = _items(assess_result, "det_unassessed")
    beta = _items(assess_result, "beta_unmeasured")
    parts = []
    if det:
        parts.append("deterioration_unassessed=" + ",".join(
            f"{i['ticker']}({i['bars']}/{DETERIORATION_TREND_MA})" for i in det))
    if beta:
        parts.append("beta_unmeasured=" + ",".join(
            f"{i['ticker']}({i['returns'] if i.get('returns') is not None else '?'}/{BETA_MIN_RETURNS})"
            for i in beta))
    return "young coverage: " + (" ".join(parts) if parts else "none")

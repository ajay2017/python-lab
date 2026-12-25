"""
Performance attribution and diagnostics advisor.

Computes per-position alpha vs SPY and sector ETF for a selected period and
categorises each holding. The position cards state the MEASUREMENT (returns,
alpha, dollar difference vs holding SPY, composite score) and ONE decision per
name: 🏠 Act Today's sell call, relayed through `held_sell_relay.decide` and
passed in as ``decisions`` (PerfDiagSellZoneEitherOr C1, owner OQ1 2026-12-24:
relay only). This module issues no sale advice of its own: the category (an
alpha band against SPY and the sector fund) picks a card's title, metrics, and
the order within a decision state, never a call.
"""

import pandas as pd
from stock_analyzer import held_sell_relay, score_text
from stock_analyzer.constants import PERF_ALPHA_BAND_PCT, PERF_SECTOR_ALPHA_PCT
from stock_analyzer.perf_backtest import _START_SLACK_SESSIONS


# Beat SPY by the band but the sector fund's return wasn't read (M2 C5,
# PerfSectorNaN): neither "Alpha Generator" nor "Sector Rider" can be claimed.
CAT_SECTOR_NOT_COMPARED = "Sector Not Compared"

# The card priority, from the DECISION state `held_sell_relay` returns (never from a band).
PRIORITY_BY_STATE = {
    held_sell_relay.SELLS: "SELL",
    held_sell_relay.CONDITIONAL: "CONDITIONAL",
    held_sell_relay.NO_DECISION: "NO_DECISION",
    held_sell_relay.NO_SELL: "NO_SELL",
}
# The short label drawn in front of a card's title: the decision, first (NQ2).
DECISION_LABEL_BY_PRIORITY = {
    "SELL": "Sell",
    "CONDITIONAL": "Conditional sale",
    "NO_DECISION": "No decision",
    "NO_SELL": "No sell today",
}
_PRIORITY_ORDER = {"SELL": 0, "CONDITIONAL": 1, "NO_DECISION": 2, "NO_SELL": 3}
# Within a priority: Destroyer > Rider > Not Compared > Generator.
_TYPE_ORDER = {"alpha_destroyer": 0, "sector_rider": 1, "sector_not_compared": 2,
               "alpha_generator": 3}

NO_PORTFOLIO_VALUE_TEXT = (
    "No decision on the position cards: the portfolio value couldn't be read, so no card is "
    "drawn this time."
)


def _f(val, default=0.0):
    if val is None:
        return default
    try:
        f = float(val)
        return default if (f != f) else f
    except (TypeError, ValueError):
        return default


def _opt(val):
    """None-preserving float coercion — returns None for None / NaN."""
    if val is None:
        return None
    try:
        f = float(val)
        return None if (f != f) else f
    except (TypeError, ValueError):
        return None


def _usable_closes(data) -> pd.Series | None:
    """tz-naive, sorted, de-duplicated, NaN-free Close series from a held_data
    entry, or None when there is no usable history at all."""
    if not data:
        return None
    hist = data.get("df")
    if hist is None or hist.empty or "Close" not in hist.columns:
        return None
    closes = hist["Close"].dropna().copy()
    if closes.empty:
        return None
    if closes.index.tz is not None:
        closes.index = closes.index.tz_localize(None)
    closes = closes[~closes.index.duplicated(keep="last")].sort_index()
    return closes


def compute_attribution(
    port_df: pd.DataFrame,
    held_data: dict,
    spy_df: pd.DataFrame,
    n_days: int,
    sector_etf_rets: dict | None = None,
    period_label: str = "3M",
    *,
    left_out: list | None = None,
) -> pd.DataFrame:
    """
    Returns a DataFrame with per-position performance attribution.
    Columns: Ticker, Sector, ETF, Weight(%), Market Value, Holding Ret(%),
             SPY Ret(%), Sector Ret(%), Alpha vs SPY(%), Alpha vs Sector(%),
             Dollar Alpha($), Category, Score, Signal

    The window is SPY's own last ``n`` sessions (PerfWindowCollapse). A holding
    is measured from the window start (or, when it starts inside the slack, from
    its first close) against SPY from the same date, so both legs span the same
    dates; "SPY Ret (%)" differs by row only for a slack-start holding. The
    cover rule follows perf_backtest.backtest_vs_spy (same cut date when SPY's
    history covers the period; on a 6M view with a shorter SPY fetch this cut is
    one session later; same slack constant) but is a separate implementation: a holding whose history starts
    after the cover cut, or ends more than ``_START_SLACK_SESSIONS`` SPY sessions
    before SPY's last close, gets no row instead of a return over a different
    span than SPY's.

    ``left_out`` (keyword-only): when a list is passed, one dict per position
    that gets no row is appended to it: {"ticker", "reason", "sessions"} with
    reason "no_value" (missing weight / market value), "no_history" (no usable
    price history or base price), "short_history" (history doesn't cover the
    window) or "stale_history" (history ends well before SPY's last close; also
    carries ``last_date``); ``sessions`` = usable closes (0 if none).
    """
    if port_df.empty or spy_df is None or spy_df.empty:
        return pd.DataFrame()

    from stock_analyzer.portfolio import SECTOR_ETF

    spy_close = spy_df["Close"].dropna().copy()
    if spy_close.index.tz is not None:
        spy_close.index = spy_close.index.tz_localize(None)
    spy_close = spy_close[~spy_close.index.duplicated(keep="last")].sort_index()

    n = min(n_days, len(spy_close) - 1)
    if n < 2:
        return pd.DataFrame()

    p0 = len(spy_close) - (n + 1)
    window_start = spy_close.index[p0]
    # +1: this window holds n + 1 dates (backtest_vs_spy's holds n), so the
    # cut lands on the same date as backtest_vs_spy's cover cut (one session
    # later when SPY's history is shorter than the period, e.g. 6M).
    cover_cut = spy_close.index[min(p0 + _START_SLACK_SESSIONS + 1, len(spy_close) - 2)]
    spy_last = float(spy_close.iloc[-1])

    def _skip(ticker, reason, closes, **extra):
        if left_out is not None:
            left_out.append({
                "ticker": str(ticker), "reason": reason,
                "sessions": int(len(closes)) if closes is not None else 0,
                **extra,
            })

    rows = []
    for _, row in port_df.iterrows():
        ticker = row["Ticker"]
        closes = _usable_closes(held_data.get(ticker))
        # Missing weight or market value would yield meaningless dollar-alpha
        # numbers (or under-report opportunity cost) -- skip the position.
        weight_v = _opt(row.get("Weight (%)"))
        mval_v   = _opt(row.get("Market Value"))
        if weight_v is None or mval_v is None or mval_v <= 0:
            _skip(ticker, "no_value", closes)
            continue
        weight = weight_v
        mval   = mval_v
        sector = str(row.get("Sector", "Other"))
        score  = _opt(row.get("Score"))   # None stays None: a withheld score is never a 0
        signal = str(row.get("Signal", ""))

        if closes is None:
            _skip(ticker, "no_history", None)
            continue

        first_date = closes.index[0]
        # < 3 closes keeps the old two-interval minimum (a lone stale close
        # would otherwise read as a flat 0% return from an earlier date).
        if len(closes) < 3 or first_date > cover_cut:
            _skip(ticker, "short_history", closes)
            continue
        # Stale: the history stops more than _START_SLACK_SESSIONS SPY sessions
        # before SPY's last close, so its "latest" return isn't today's.
        last_date = closes.index[-1]
        if int((spy_close.index > last_date).sum()) > _START_SLACK_SESSIONS:
            _skip(ticker, "stale_history", closes, last_date=last_date.date())
            continue
        if first_date <= window_start:
            hold_base = _opt(closes.asof(window_start))
            spy_base  = _opt(spy_close.iloc[p0])
        else:
            hold_base = _opt(closes.iloc[0])
            spy_base  = _opt(spy_close.asof(first_date))
        if hold_base is None or spy_base is None or hold_base <= 0 or spy_base <= 0:
            _skip(ticker, "no_history", closes)
            continue

        holding_ret = (float(closes.iloc[-1]) / hold_base - 1) * 100
        spy_ret = (spy_last / spy_base - 1) * 100

        etf = SECTOR_ETF.get(sector, "SPY")
        sector_ret = None
        if sector_etf_rets:
            etf_data = sector_etf_rets.get(etf) or {}
            raw = etf_data.get(period_label)
            if raw is not None:
                sector_ret = _f(raw)

        alpha_spy = holding_ret - spy_ret
        alpha_sec = (holding_ret - sector_ret) if sector_ret is not None else None

        # Dollar impact: extra $ vs holding SPY at same portfolio weight
        dollar_alpha = alpha_spy / 100 * mval

        if alpha_spy >= PERF_ALPHA_BAND_PCT:
            if alpha_sec is None:
                category = CAT_SECTOR_NOT_COMPARED
            elif alpha_sec >= PERF_SECTOR_ALPHA_PCT:
                category = "Alpha Generator"
            else:
                category = "Sector Rider"
        elif alpha_spy <= -PERF_ALPHA_BAND_PCT:
            category = "Alpha Destroyer"
        else:
            category = "In Line"

        rows.append({
            "Ticker":               ticker,
            "Sector":               sector,
            "ETF":                  etf,
            "Weight (%)":           round(weight, 1),
            "Market Value":         round(mval, 0),
            "Holding Ret (%)":      round(holding_ret, 1),
            "SPY Ret (%)":          round(spy_ret, 1),
            "Sector Ret (%)":       round(sector_ret, 1) if sector_ret is not None else None,
            "Alpha vs SPY (%)":     round(alpha_spy, 1),
            "Alpha vs Sector (%)":  round(alpha_sec, 1) if alpha_sec is not None else None,
            "Dollar Alpha ($)":     round(dollar_alpha, 0),
            "Category":             category,
            "Score":                score,
            "Signal":               signal,
        })

    if not rows:
        return pd.DataFrame()

    return (
        pd.DataFrame(rows)
        .sort_values("Dollar Alpha ($)", ascending=False)
        .reset_index(drop=True)
    )


def left_out_note(left_out: list, period_label: str) -> str | None:
    """Disclosure of positions `compute_attribution` gave no row ("Left out: A
    (...); B (...)."), or None when nothing was left out. Tickers in input
    order, de-duplicated. The caller appends what the rest of the page covers."""
    if not left_out:
        return None
    parts: list[str] = []
    seen: set = set()
    for item in left_out:
        ticker = str(item.get("ticker", ""))
        if not ticker or ticker in seen:
            continue
        seen.add(ticker)
        reason = item.get("reason")
        if reason == "short_history":
            k = int(item.get("sessions") or 0)
            why = (f"{k} session{'' if k == 1 else 's'} of price history, "
                   f"too short for the {period_label} window")
        elif reason == "stale_history":
            ld = item.get("last_date")
            why = (f"price history ends on {ld:%b} {ld.day} (stale)"
                   if hasattr(ld, "day") else "price history is stale")
        elif reason == "no_value":
            why = "no market value"
        else:
            why = "no price history"
        parts.append(f"{ticker} ({why})")
    if not parts:
        return None
    return "Left out: " + "; ".join(parts) + "."


def _score_phrase(score, signal) -> str:
    """"Composite score 70/100 (BUY)" / "Composite score withheld": a measurement, never a call.
    A None score is withheld, never read as 0."""
    sig = str(signal).strip() if signal is not None else ""
    if score is None:
        return "Composite score withheld"
    txt = f"Composite score {score_text.composite_score_text(score)}/100"
    return f"{txt} ({sig})" if sig else txt


def _relay_for(decisions, ticker) -> dict:
    """The relay decision for one card, fail-closed: a missing map, a missing entry or a malformed
    one is the "couldn't run" decision (never a silent "no sell")."""
    try:
        if isinstance(decisions, dict):
            key = str(ticker).strip().upper()
            d = decisions.get(key)
            if d is None:
                d = decisions.get(ticker)
            if (isinstance(d, dict) and d.get("state") in PRIORITY_BY_STATE
                    and isinstance(d.get("text"), str) and d["text"]):
                return d
    except Exception:  # noqa: BLE001
        pass
    return held_sell_relay.no_decision_result()


def _card(relay, **fields) -> dict:
    pri = PRIORITY_BY_STATE[relay["state"]]
    refresh = relay.get("refresh") is True
    return {
        "priority": pri,
        "decision_label": DECISION_LABEL_BY_PRIORITY[pri],
        "decision_state": relay["state"],
        "expanded": relay["state"] in (held_sell_relay.SELLS, held_sell_relay.CONDITIONAL)
        or refresh,
        "refresh": refresh,
        **fields,
        "recommendation": relay["text"],
        "expected_outcome": "",
        "institutional_lens": "",
    }


def build_perf_recommendations(
    attr_df: pd.DataFrame,
    portfolio_value: float,
    period_label: str = "3M",
    *,
    decisions: dict | None = None,
) -> list[dict]:
    """
    Returns the position cards from the attribution DataFrame, one per measured holding in a
    non-"In Line" category. Each dict: priority, decision_label, decision_state, expanded,
    refresh, type, ticker, title, metrics, problem, root_cause, recommendation,
    expected_outcome, institutional_lens.

    ``decisions`` is ``{TICKER: held_sell_relay.decide(...)}`` built by the caller from 🏠 Act Today's
    verified read. Every card's ``recommendation`` is that relay text (a missing map or entry fails
    closed to the "couldn't run" text); ``priority`` comes from the decision state (SELL /
    CONDITIONAL / NO_DECISION / NO_SELL), never from the alpha band; ``expanded`` is set for a
    sale, a conditional sale or a card that offers 🔄 Refresh from Home (``refresh``).
    ``expected_outcome`` / ``institutional_lens`` are kept as keys and always empty. The cards sort
    by priority, then Destroyer > Rider > Not Compared > Generator.

    A missing portfolio value returns one "No decision on the position cards" card instead of
    nothing (the page draws it, never a silent empty list). An empty attribution frame is [].
    """
    if attr_df.empty:
        return []

    # Don't fabricate a $50k portfolio when the real value is missing — the dollar figures
    # would be plausibly-shaped but unrelated to the user's actual capital. State it.
    if portfolio_value is None or portfolio_value <= 0:
        return [{
            "priority": "NO_DECISION", "decision_label": DECISION_LABEL_BY_PRIORITY["NO_DECISION"],
            "decision_state": held_sell_relay.NO_DECISION, "expanded": True, "refresh": False,
            "type": "no_decision", "ticker": "", "title": "No decision on the position cards",
            "metrics": {}, "problem": "", "root_cause": "",
            "recommendation": NO_PORTFOLIO_VALUE_TEXT,
            "expected_outcome": "", "institutional_lens": "",
        }]
    recs: list[dict] = []

    for _, row in attr_df.iterrows():
        ticker    = row["Ticker"]
        category  = row["Category"]
        h_ret     = _f(row["Holding Ret (%)"])
        spy_ret   = _f(row["SPY Ret (%)"])
        alpha_spy = _f(row["Alpha vs SPY (%)"])
        # A None in a float column of the frame is NaN: _opt reads both as
        # "not measured" (M2 C5; _f would turn it into a measured 0.0).
        alpha_sec_v = _opt(row["Alpha vs Sector (%)"])
        sect_ret_v = _opt(row["Sector Ret (%)"])
        dollar_alpha = _f(row["Dollar Alpha ($)"])
        mval      = _f(row["Market Value"])
        score     = _opt(row["Score"])      # None = withheld; never read as 0
        signal    = str(row["Signal"])
        sector    = row["Sector"]
        etf       = row["ETF"]
        relay     = _relay_for(decisions, ticker)
        sphrase   = _score_phrase(score, signal)

        # ── ALPHA GENERATORS ─────────────────────────────────────────────────
        if category == "Alpha Generator":
            recs.append(_card(
                relay,
                type="alpha_generator",
                ticker=ticker,
                title=f"{ticker} — Genuine Alpha Generator ({alpha_spy:+.1f}% vs SPY)",
                metrics={
                    "Holding Return":  f"{h_ret:+.1f}%",
                    "vs S&P 500":      f"{alpha_spy:+.1f}%",
                    f"vs {etf}":       f"{alpha_sec_v:+.1f}%" if alpha_sec_v is not None else "—",
                    f"$ Added ({period_label})": f"+${abs(dollar_alpha):,.0f}",
                },
                problem="",
                root_cause=(
                    f"{sphrase}. "
                    f"Outperforming both SPY ({alpha_spy:+.1f}%) and sector ETF {etf}"
                    + (f" ({alpha_sec_v:+.1f}%)" if alpha_sec_v is not None else "")
                    + " — this is stock-specific strength, not just sector momentum."
                ),
            ))

        # ── SECTOR RIDERS ─────────────────────────────────────────────────────
        elif category == "Sector Rider":
            recs.append(_card(
                relay,
                type="sector_rider",
                ticker=ticker,
                title=(f"{ticker} — Sector Rider, Not Alpha ({alpha_spy:+.1f}% vs SPY, {alpha_sec_v:+.1f}% vs {etf})"
                       if alpha_sec_v is not None else f"{ticker} — Sector Tailwind Driving Return"),
                metrics={
                    "Holding Return": f"{h_ret:+.1f}%",
                    "vs S&P 500":     f"{alpha_spy:+.1f}%",
                    f"vs {etf}":      f"{alpha_sec_v:+.1f}%" if alpha_sec_v is not None else "—",
                    f"$ vs SPY ({period_label})": f"+${abs(dollar_alpha):,.0f}",
                },
                problem=(
                    f"**{ticker}** is up {h_ret:+.1f}% vs SPY's {spy_ret:+.1f}% — looks like outperformance. "
                    + (f"But vs its sector ETF ({etf}: {sect_ret_v:+.1f}%), it's only {alpha_sec_v:+.1f}%. " if alpha_sec_v is not None and sect_ret_v is not None else "")
                    + "This gain is primarily sector momentum, not stock-specific skill."
                ),
                root_cause=(
                    f"{sphrase}. "
                    f"The {sector} sector is outperforming the market — {ticker} is largely riding that wave."
                ),
            ))

        # ── SECTOR NOT COMPARED (sector fund return unread) ──────────────────
        elif category == CAT_SECTOR_NOT_COMPARED:
            recs.append(_card(
                relay,
                type="sector_not_compared",
                ticker=ticker,
                title=f"{ticker} — Beat SPY by {alpha_spy:+.1f}%; sector fund not compared",
                metrics={
                    "Holding Return": f"{h_ret:+.1f}%",
                    "vs S&P 500":     f"{alpha_spy:+.1f}%",
                    f"vs {etf}":      "—",
                    f"$ vs SPY ({period_label})": f"+${abs(dollar_alpha):,.0f}",
                },
                problem=(
                    f"{ticker} is up {h_ret:+.1f}% vs SPY's {spy_ret:+.1f}%. Its sector fund "
                    f"({etf}) return couldn't be read this time, so it isn't known whether "
                    "this is stock-specific or sector-wide."
                ),
                root_cause=f"{sphrase}.",
            ))

        # ── ALPHA DESTROYERS ──────────────────────────────────────────────────
        elif category == "Alpha Destroyer":
            lag_usd = abs(alpha_spy / 100 * mval)  # $ behind holding SPY at the same weight
            sec_usd = abs(alpha_sec_v / 100 * mval) if alpha_sec_v is not None else None
            sec_part = ""
            if alpha_sec_v is not None and sec_usd is not None:
                sec_part = (f" Vs sector ETF {etf}: {alpha_sec_v:+.1f}% "
                            f"(${sec_usd:,.0f} {'less' if alpha_sec_v < 0 else 'more'} than "
                            f"holding {etf}).")
            recs.append(_card(
                relay,
                type="alpha_destroyer",
                ticker=ticker,
                title=f"{ticker} — Alpha Destroyer ({alpha_spy:.1f}% vs SPY over {period_label})",
                metrics={
                    "Holding Return":  f"{h_ret:+.1f}%",
                    "vs S&P 500":      f"{alpha_spy:+.1f}%",
                    f"vs {etf}":       f"{alpha_sec_v:+.1f}%" if alpha_sec_v is not None else "—",
                    f"$ vs SPY ({period_label})": f"-${lag_usd:,.0f}",
                },
                problem=(
                    f"**{ticker}** returned {h_ret:+.1f}% vs SPY's {spy_ret:+.1f}% over {period_label}: "
                    f"**{abs(alpha_spy):.1f}% behind SPY**, **${lag_usd:,.0f}** less than holding "
                    "SPY at the same weight."
                    + sec_part
                ),
                root_cause=f"{sphrase}.",
            ))

    recs.sort(key=lambda x: (_PRIORITY_ORDER.get(x["priority"], 4),
                             _TYPE_ORDER.get(x["type"], 4)))
    return recs

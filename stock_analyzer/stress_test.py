"""
Portfolio Stress Testing & Scenario Analysis.

Estimates the dollar and percentage impact on each portfolio position
under predefined and custom market shock scenarios, using individual
position betas (vs SPY) and sector-specific historical drawdown data.
"""

from datetime import date

import pandas as pd

from stock_analyzer import yf_watch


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


# Historical sector drawdowns (%) for each named scenario.
# Source: approximate peak-to-trough moves during each event.
_SECTOR_SHOCKS = {
    "2022 Rate Shock": {
        # SPY: -25.4%  |  Tech punished hardest, Energy surged
        "Semiconductors":  -35.0,
        "AI & Data":       -60.0,
        "AI & Cloud":      -35.0,
        "Consumer Tech":   -28.0,
        "EV & Auto":       -65.0,
        "Clean Energy":    -30.0,
        "Cybersecurity":   -40.0,
        "Healthcare":       -6.0,
        "Financials":      -15.0,
        "Energy":          +55.0,
        "Defense":          +5.0,
        "Utilities":        -9.0,   # bond-proxy duration hit, milder than growth tech
        "Industrials":     -18.0,   # capex-cycle rate sensitivity, tracks Financials
        "Communications":  -10.0,   # high-dividend telecom, income-substitute effect
        "Enterprise Tech": -28.0,   # 2022 crushed SaaS names (WDAY/DOCU/ZM/BILL -40-60%)
    },
    "2020 COVID Crash": {
        # SPY: -34%  |  Energy destroyed, Healthcare defensive
        "Semiconductors":  -32.0,
        "AI & Data":       -28.0,
        "AI & Cloud":      -28.0,
        "Consumer Tech":   -30.0,
        "EV & Auto":       -40.0,
        "Clean Energy":    -35.0,
        "Cybersecurity":   -25.0,
        "Healthcare":      -18.0,
        "Financials":      -42.0,
        "Energy":          -55.0,
        "Defense":         -22.0,
        "Utilities":       -32.0,   # real XLU fell ~32-38% peak-to-trough (yield-chase unwind)
        "Industrials":     -40.0,   # CAT construction/mining halt + GE aviation exposure
        "Communications":  -20.0,   # T/VZ defensive, TMUS merger tailwind, CMCSA ad/parks hit
        "Enterprise Tech": -28.0,   # peak-to-trough Feb-Mar 2020 (~-30% even for SaaS);
                                    # the remote-work rally came AFTER the trough, so it
                                    # doesn't reduce a peak-to-trough figure
    },
    "AI Trade Unwind": {
        # Hypothetical: AI/semis reprice -30%, defensives largely spared
        "Semiconductors":  -30.0,
        "AI & Data":       -35.0,
        "AI & Cloud":      -28.0,
        "Consumer Tech":   -20.0,
        "EV & Auto":       -22.0,
        "Clean Energy":    -12.0,
        "Cybersecurity":   -20.0,
        "Healthcare":       -5.0,
        "Financials":       -8.0,
        "Energy":           -6.0,
        "Defense":          -4.0,
        "Utilities":        -3.0,   # orthogonal to the AI trade
        "Industrials":      -6.0,   # orthogonal, mild broader-cyclical drag
        "Communications":   -3.0,   # orthogonal to the AI trade
        "Enterprise Tech": -14.0,   # partial AI-adjacent narrative exposure
    },
    "Rate Spike (+100bps)": {
        # Sudden 100bps rate rise: long-duration assets hurt most
        "Semiconductors":  -18.0,
        "AI & Data":       -22.0,
        "AI & Cloud":      -20.0,
        "Consumer Tech":   -15.0,
        "EV & Auto":       -20.0,
        "Clean Energy":    -25.0,
        "Cybersecurity":   -18.0,
        "Healthcare":       -8.0,
        "Financials":       +8.0,
        "Energy":           +5.0,
        "Defense":          -3.0,
        "Utilities":       -20.0,   # THE classic rate-sensitive bond-proxy equity
        "Industrials":     -10.0,   # capex borrowing cost, less duration-sensitive than growth
        "Communications":  -14.0,   # high-dividend income-substitute effect
        "Enterprise Tech": -14.0,   # blended legacy-value / growth-SaaS duration exposure
    },
    "2008 GFC": {
        # SPY: -56.8% peak-to-trough (Oct 2007 – Mar 2009)
        # Financials were the epicenter; Energy collapsed with oil ($147→$32);
        # defensives (Healthcare, Defense) fell less than the market.
        "Semiconductors":  -65.0,
        "AI & Data":       -60.0,
        "AI & Cloud":      -60.0,
        "Consumer Tech":   -55.0,
        "EV & Auto":       -75.0,   # GM/Ford near bankruptcy
        "Clean Energy":    -70.0,
        "Cybersecurity":   -55.0,
        "Healthcare":      -22.0,
        "Financials":      -78.0,   # Bear Stearns, Lehman, Citi devastated
        "Energy":          -50.0,   # oil collapsed despite supply dynamics
        "Defense":         -20.0,
        "Utilities":       -27.0,   # some credit-related utility financing stress
        "Industrials":     -55.0,   # GE Capital near-failure (GE fell >80% at its nadir) + CAT collapse
        "Communications":  -28.0,   # defensive dividend support, still hit by consumer pullback
        "Enterprise Tech": -48.0,   # corporate IT-budget freezes, value ballast vs pure growth tech
    },
    "Stagflation": {
        # High inflation + stagnant growth (1970s analogy / current macro risk).
        # Long-duration / high-multiple tech compressed; Energy the defining winner;
        # Healthcare and Defense defensive; Financials mixed (NIM up, credit risk limited).
        "Semiconductors":  -25.0,
        "AI & Data":       -30.0,   # highest multiples → most duration → most compressed
        "AI & Cloud":      -28.0,
        "Consumer Tech":   -20.0,
        "EV & Auto":       -22.0,   # materials cost surge + consumer spending falls
        "Clean Energy":    -12.0,   # policy tailwinds offset capex cost pressure
        "Cybersecurity":   -18.0,
        "Healthcare":       -8.0,
        "Financials":       -5.0,
        "Energy":          +30.0,   # supply constraints + inflation = Energy outperforms
        "Defense":         +12.0,   # geopolitical tension historically accompanies stagflation
        "Utilities":       -18.0,   # 1970s: regulated rate cases lag fuel-cost inflation — worse than Healthcare
        "Industrials":     -15.0,   # input-cost squeeze + capex slowdown, less severe than EV & Auto
        "Communications":   -6.0,   # essential-service resilience (people keep paying the phone bill)
        "Enterprise Tech": -16.0,   # recurring SaaS revenue provides ballast vs pure cyclical
    },
}

# Predefined scenarios: (label, description, spy_move_pct)
# Sector overrides applied on top when available.
SCENARIOS = [
    {
        "id":          "mild_correction",
        "label":       "Mild Correction  (SPY −10%)",
        "description": "A routine pullback — happens 1–2× per year on average. "
                       "Beta-adjusted impact per position.",
        "spy_move":    -10.0,
        "sector_key":  None,
    },
    {
        "id":          "bear_entry",
        "label":       "Bear Market Entry  (SPY −20%)",
        "description": "Standard bear market threshold. Typical during earnings recessions "
                       "or tightening cycles without a hard landing.",
        "spy_move":    -20.0,
        "sector_key":  None,
    },
    {
        "id":          "severe_bear",
        "label":       "Severe Bear  (SPY −30%)",
        "description": "Deep bear market — hard landing or credit event. "
                       "Comparable to 2001–2002 or Q4 2018 extended.",
        "spy_move":    -30.0,
        "sector_key":  None,
    },
    {
        "id":          "gfc_2008",
        "label":       "2008 GFC  (SPY −57%)",
        "description": "Global Financial Crisis peak-to-trough (Oct 2007 – Mar 2009). "
                       "Financials −78%, EV & Auto −75%. The worst credit event in modern history.",
        "spy_move":    -57.0,
        "sector_key":  "2008 GFC",
    },
    {
        "id":          "rate_shock_2022",
        "label":       "2022 Rate Shock  (SPY −25%)",
        "description": "2022 inflation/rate cycle. SPY −25%, but tech/AI names dropped "
                       "40–65% while Energy surged +55%. Sector overrides applied.",
        "spy_move":    -25.0,
        "sector_key":  "2022 Rate Shock",
    },
    {
        "id":          "covid_crash",
        "label":       "2020 COVID Crash  (SPY −34%)",
        "description": "Feb–Mar 2020 peak-to-trough. Fastest 30% drop in market history. "
                       "Energy −55%, Financials −42%. Sector overrides applied.",
        "spy_move":    -34.0,
        "sector_key":  "2020 COVID Crash",
    },
    {
        "id":          "ai_unwind",
        "label":       "AI Trade Unwind  (AI/Semis −30%)",
        "description": "Sector-specific repricing of AI/semiconductor names. "
                       "Defensives largely spared. Tests concentration in the AI theme.",
        "spy_move":    -10.0,
        "sector_key":  "AI Trade Unwind",
    },
    {
        "id":          "rate_spike",
        "label":       "Sudden Rate Spike  (+100bps)",
        "description": "Emergency rate hike or bond market shock. "
                       "Long-duration growth names repriced; Financials and Energy benefit.",
        "spy_move":    -12.0,
        "sector_key":  "Rate Spike (+100bps)",
    },
    {
        "id":          "stagflation",
        "label":       "Stagflation  (Energy +30%, Tech −30%)",
        "description": "High inflation + stagnant growth (1970s analogy). "
                       "Long-duration / high-multiple tech compressed; Energy the defining winner. "
                       "Sector overrides applied.",
        "spy_move":    -18.0,
        "sector_key":  "Stagflation",
    },
]


# Scenarios that have a known historical event window.  Only these show the
# "model estimate vs actual" comparison; purely hypothetical scenarios stay
# model-only.
HISTORICAL_WINDOWS: dict[str, tuple[str, str]] = {
    "covid_crash":     ("2020-02-19", "2020-03-23"),
    "rate_shock_2022": ("2022-01-03", "2022-10-13"),
    "gfc_2008":        ("2007-10-09", "2009-03-09"),
}


def run_scenario(
    scenario: dict,
    port_df: pd.DataFrame,
    held_data: dict,
    portfolio_beta: float | None = None,
    custom_spy_move: float | None = None,
) -> dict:
    """
    Run a single stress scenario.

    Returns dict with:
      spy_move, estimated_port_move, estimated_port_pnl,
      portfolio_value, post_shock_value,
      rows (list of per-position dicts, sorted by pnl ascending),
      most_exposed (top 3 losers), any_gainers (positions that benefit),
      beta_fallbacks (broad-market scenarios only: one {"ticker", "beta_used",
      "basis": "book" | "default"} per position shocked at a fallback beta
      because it has no own beta; [] for a sector-targeted scenario)
    """
    spy_move    = custom_spy_move if custom_spy_move is not None else scenario["spy_move"]
    sector_key  = scenario.get("sector_key")
    sector_map  = _SECTOR_SHOCKS.get(sector_key, {}) if sector_key else {}

    portfolio_value = _f(port_df["Market Value"].sum())
    if portfolio_value <= 0:
        return {}

    rows = []
    total_pnl = 0.0
    beta_fallbacks: list[dict] = []

    for _, row in port_df.iterrows():
        ticker  = row["Ticker"]
        # Skip positions with no market value -- a missing yfinance price
        # would otherwise contribute $0 P&L to the stress scenario, making
        # a degraded portfolio look falsely benign.
        mval_v  = _opt(row.get("Market Value"))
        if mval_v is None or mval_v <= 0:
            continue
        mval    = mval_v
        sector  = str(row.get("Sector", "Other"))
        weight  = _f(row.get("Weight (%)"))

        # Determine the estimated move for this position
        if sector in sector_map:
            # Use historical sector drawdown for this scenario, but scale it
            # proportionally with any custom SPY shock. Without this scaling
            # the UI's "Custom SPY shock" control silently has no effect on
            # any sector listed in _SECTOR_SHOCKS — which covers most held
            # sectors — so the user sees "Custom shock: -15%" and runs the
            # canned numbers from the 2022/COVID table instead.
            base_spy = scenario.get("spy_move") or spy_move
            if base_spy:
                est_move = sector_map[sector] * (spy_move / base_spy)
            else:
                est_move = sector_map[sector]
        elif sector_key:
            # Sector-targeted scenario but this position's sector isn't in the
            # scenario's shock map. Applying beta * spy_move here would re-broadcast
            # a broad-market shock under a sector-targeted name (e.g. "AI Trade
            # Unwind -10% SPY" would still hit an Other-sector position with
            # beta * -10%). Per review H-12: outside the targeted-sector list,
            # the scenario isn't supposed to move this position at all.
            est_move = 0.0
        else:
            # Fall back to beta × SPY move (only for broad-market scenarios
            # like "Mild Correction" / "Severe Bear" where sector_key is None).
            pos_beta = None
            data = held_data.get(ticker) or {}
            rm = data.get("risk_metrics") or {}
            if rm.get("beta") is not None:
                try:
                    pos_beta = float(rm["beta"])
                    if pos_beta != pos_beta:  # NaN check
                        pos_beta = None
                except (TypeError, ValueError):
                    pos_beta = None

            if pos_beta is None:
                # No own beta: shocked at the book beta, else 1.0. Reported (not
                # silent) so the page can name these holdings (M2 C7).
                if portfolio_beta is not None:
                    pos_beta, _basis = portfolio_beta, "book"
                else:
                    pos_beta, _basis = 1.0, "default"
                beta_fallbacks.append({
                    "ticker": str(ticker), "beta_used": float(pos_beta), "basis": _basis,
                })

            est_move = pos_beta * spy_move

        pos_pnl    = round(est_move / 100 * mval, 0)
        total_pnl += pos_pnl

        rows.append({
            "Ticker":          ticker,
            "Sector":          sector,
            "Weight (%)":      round(weight, 1),
            "Market Value ($)": round(mval, 0),
            "Est. Move (%)":   round(est_move, 1),
            "Est. P&L ($)":    pos_pnl,
        })

    rows.sort(key=lambda x: x["Est. P&L ($)"])

    post_shock      = portfolio_value + total_pnl
    port_move_pct   = round(total_pnl / portfolio_value * 100, 1) if portfolio_value else 0.0

    most_exposed = rows[:3]   # biggest losers
    any_gainers  = [r for r in rows if r["Est. P&L ($)"] > 0]

    return {
        "spy_move":             spy_move,
        "estimated_port_move":  port_move_pct,
        "estimated_port_pnl":   round(total_pnl, 0),
        "portfolio_value":      round(portfolio_value, 0),
        "post_shock_value":     round(post_shock, 0),
        "rows":                 rows,
        "most_exposed":         most_exposed,
        "any_gainers":          any_gainers,
        "beta_fallbacks":       beta_fallbacks,
    }


def beta_fallback_note(fallbacks) -> "str | None":
    """On-screen note naming the holdings a broad-market stress shocked at a fallback
    beta (they have no measured beta of their own), or None when there are none
    (or `fallbacks` is None / unreadable: nothing is claimed). Tickers sorted and
    de-duplicated; one sentence per basis present. Plain text (no dollar sign)."""
    try:
        groups: dict = {}
        for f in fallbacks or []:
            groups.setdefault(f.get("basis"), {}).setdefault(
                str(f.get("ticker")), f.get("beta_used"))
        parts: list[str] = []
        book = groups.get("book")
        if book:
            names = ", ".join(sorted(book))
            beta = next(iter(book.values()))
            parts.append(f"No measured beta for {names}: shocked at the book beta "
                         f"({float(beta):.2f}) instead.")
        default = groups.get("default")
        if default:
            names = ", ".join(sorted(default))
            parts.append(f"No measured beta for {names}: shocked at a beta of 1.0 "
                         "(no book beta either), which may understate a volatile "
                         "name's move.")
        return " ".join(parts) or None
    except Exception:  # noqa: BLE001 -- an unreadable list claims nothing
        return None


def collect_beta_fallbacks(results) -> list:
    """Union of every scenario result's `beta_fallbacks` (the same holdings take the
    fallback beta in each market-wide scenario). A result without the key (e.g. one
    built before it existed) contributes nothing; an unreadable list gives []."""
    out: list = []
    try:
        for r in results or []:
            fb = r.get("beta_fallbacks")
            if fb is not None:
                out.extend(fb)
    except Exception:  # noqa: BLE001
        return []
    return out


def run_all_scenarios(
    port_df: pd.DataFrame,
    held_data: dict,
    portfolio_beta: float | None = None,
) -> list[dict]:
    """Run all predefined scenarios. Returns list of result dicts with scenario metadata."""
    results = []
    for sc in SCENARIOS:
        result = run_scenario(sc, port_df, held_data, portfolio_beta)
        if result:
            results.append({**sc, **result})
    return results


def fetch_historical_drawdowns(
    scenario_id: str,
    tickers: list[str],
) -> dict[str, float | None]:
    """
    For a scenario with a HISTORICAL_WINDOWS entry, fetch each ticker's
    actual peak-to-trough % during the event window.

    Returns {ticker: pct} where pct is negative for a loss (e.g. -34.5).
    Returns None for a ticker when data is unavailable (IPO after window,
    delisted, or too few trading days).  Returns {} for hypothetical
    scenarios (no window defined).

    Uses yfinance directly with a date-range download — the multi-source
    orchestrator takes period strings, not start/end dates.
    """
    if scenario_id not in HISTORICAL_WINDOWS:
        return {}

    start, end = HISTORICAL_WINDOWS[scenario_id]
    import yfinance as _yf

    results: dict[str, float | None] = {}
    for ticker in tickers:
        try:
            df = yf_watch.watched("stress_drawdowns", _yf.download)(
                ticker, start=start, end=end,
                auto_adjust=True, progress=False, multi_level_index=False,
            )
            if df.empty or len(df) < 5:
                results[ticker] = None
                continue
            close = df["Close"]
            if hasattr(close, "columns"):   # guard against multi-level columns
                close = close.iloc[:, 0]
            close = close.dropna()
            if len(close) < 5:
                results[ticker] = None
                continue
            start_price = float(close.iloc[0])
            if start_price <= 0:
                results[ticker] = None
                continue
            min_price = float(close.min())
            results[ticker] = round((min_price - start_price) / start_price * 100, 1)
        except Exception:
            results[ticker] = None

    return results


# ── Correlation Under Stress — display-only measurement floors ─────────────
# Neither of these is an investment-policy threshold (never moves a
# recommendation or gate) — they only decide whether an awareness-only
# stress-correlation reading is shown vs. withheld as statistically
# meaningless. Kept local to this module rather than constants.py, same
# rationale as account.py's _ANNUALIZE_CAVEAT_MAX_DAYS.
_MIN_STRESS_WINDOW_DAYS = 10          # aligned-return trading-day floor
_EARLIEST_STRESS_START = date(2007, 1, 1)   # just before the oldest preset (GFC 2007-10-09)


def fetch_stress_window_returns(
    tickers: list[str],
    start: str,
    end: str,
) -> pd.DataFrame | None:
    """
    Fetch each ticker's daily Close over [start, end] (ISO date strings) and
    build an aligned daily-return frame across the tickers that produced a
    usable series.

    Mirrors fetch_historical_drawdowns's per-ticker yfinance fetch + <5
    valid-closes exclusion guard, but RETAINS each Close series (instead of
    collapsing to a scalar peak-to-trough %) so the caller can compute a
    correlation matrix across tickers.

    Returns None when every ticker fails / is excluded — the offline
    contract (never an empty DataFrame as a silent "nothing wrong" signal).
    Standalone from fetch_historical_drawdowns by design — this function is
    NOT called by it and does not refactor it.
    """
    import yfinance as _yf

    closes: dict[str, pd.Series] = {}
    for ticker in tickers:
        try:
            df = yf_watch.watched("stress_window", _yf.download)(
                ticker, start=start, end=end,
                auto_adjust=True, progress=False, multi_level_index=False,
            )
            if df.empty or len(df) < 5:
                continue
            close = df["Close"]
            if hasattr(close, "columns"):   # guard against multi-level columns
                close = close.iloc[:, 0]
            close = close.dropna()
            if len(close) < 5:
                continue
            closes[ticker] = close
        except Exception:
            continue

    if not closes:
        return None

    prices = pd.DataFrame(closes)
    returns = prices.pct_change(fill_method=None).dropna()
    if returns.empty:
        return None
    return returns


def stress_correlation_matrix(
    tickers: list[str],
    start: str,
    end: str,
) -> pd.DataFrame | None:
    """Thin wrapper: fetch_stress_window_returns(...).corr().round(3), or
    None when the fetch itself failed / produced nothing usable."""
    returns = fetch_stress_window_returns(tickers, start, end)
    if returns is None:
        return None
    return returns.corr().round(3)


def validate_custom_stress_range(
    start: date | None,
    end: date | None,
    today: date,
) -> tuple[bool, str | None]:
    """
    Pure validator for the Correlation Under Stress custom date-range picker
    (app.py). NOT a decision threshold — same display-floor status as
    _MIN_STRESS_WINDOW_DAYS / _EARLIEST_STRESS_START above, just checked
    before a fetch instead of after. Takes `today` as a parameter rather
    than reading the clock itself, so this stays pure/testable and the
    caller supplies it via market-aware `_today_et()` (never a naive
    date.today()).

    Returns (True, None) when the range is usable, else (False, reason) —
    the caller shows `reason` verbatim rather than silently falling back.

    Order of checks mirrors the layered validation in the plan doc: missing
    dates (transient widget state) -> future end date -> inverted range ->
    the cheap ~14-calendar-day pre-check -> the earliest-supported start.
    This ~14-day check is a fast UX pre-check only; the AUTHORITATIVE floor
    is correlation_regime_delta's `too_short` (computed post-fetch on the
    real aligned trading-day count) — this function cannot guarantee the
    fetched window clears that floor, only that it's not obviously too short.
    """
    if start is None or end is None:
        return False, "Pick both a start and end date."
    if end > today:
        return False, "End date can't be in the future."
    if start >= end:
        return False, "Start date must be before end date."
    if (end - start).days < 14:
        return False, (
            "Pick a range of at least ~2 weeks — shorter windows can't "
            "produce a meaningful correlation."
        )
    if start < _EARLIEST_STRESS_START:
        return False, f"Earliest supported start date is {_EARLIEST_STRESS_START.isoformat()}."
    return True, None


def stress_cache_key(
    scenario_id: str,
    start: str | None = None,
    end: str | None = None,
) -> str:
    """
    Session-state cache-key naming scheme for the Correlation Under Stress
    section (app.py). A preset keeps the unchanged `_stress_corr_{scenario_id}`
    scheme; a custom range gets `_stress_corr_custom_{start}_{end}` — each
    distinct custom range memoizes independently within the session, and
    this can never collide with a preset key (no entry in HISTORICAL_WINDOWS
    is literally the string "custom").
    """
    if scenario_id == "custom":
        return f"_stress_corr_custom_{start}_{end}"
    return f"_stress_corr_{scenario_id}"


def assess_fragility(
    scenario_result: dict,
    portfolio_beta: float | None,
    elevated_beta: float,
    ceiling_beta: float,
    pullback_pct: float,
) -> dict | None:
    """
    Classify how exposed the book is to a ROUTINE pullback, from an already-run
    mild-correction scenario. Pure / UI-free.

    This is *exposure*, not a forecast: it answers "if a normal -10% pullback
    hits, how far does MY book fall?" — knowable in advance, deterministic.

    Severity reuses the portfolio-beta policy bands so the gauge agrees with the
    risk advisor's gating:
      beta >= ceiling_beta  -> "fragile"  (outsized drawdown — flag it)
      beta >= elevated_beta -> "caution"  (more volatile than the market)
      else                  -> "calm"     (moves roughly with the market)

    Returns None when beta or the scenario is unavailable — WITHHOLD rather than
    fabricate a falsely-calm reading (consumers can render an "offline" note).
    """
    if portfolio_beta is None or not scenario_result:
        return None
    implied_move = scenario_result.get("estimated_port_move")  # % the book moves under the shock
    if implied_move is None:
        return None

    if portfolio_beta >= ceiling_beta:
        severity = "fragile"
    elif portfolio_beta >= elevated_beta:
        severity = "caution"
    else:
        severity = "calm"

    # Name the biggest dollar losers — the "why" behind the fragility (concentration).
    exposed = [
        r.get("Ticker")
        for r in (scenario_result.get("most_exposed") or [])[:2]
        if r.get("Ticker")
    ]

    # Effective multiplier vs the market, derived FROM the displayed implied move
    # (not the regression beta) so the two numbers shown to the user always tie
    # out: implied_move ÷ pullback. e.g. -26% book on a -10% market = ~2.6× market.
    mult = round(abs(implied_move / pullback_pct), 1) if pullback_pct else None

    return {
        "severity":     severity,
        "beta":         round(float(portfolio_beta), 2),  # regression portfolio beta — drives severity band
        "mult":         mult,                              # ×-market multiplier — consistent with implied_move
        "pullback_pct": pullback_pct,
        "implied_move": round(float(implied_move), 1),
        "exposed":      exposed,
    }

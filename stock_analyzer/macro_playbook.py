"""
Pre-Event Macro Playbook.

For each upcoming high-impact macro event generates:
  - Portfolio-level exposure score and dollar range (bull/base/bear)
  - Position-level pre-event actions: PROTECT / WATCH / HOLD / OPPORTUNITY
  - Specific rationale and action detail per position
  - Post-event decision rules (what to do the morning the number drops)
"""

import pandas as _pd

from stock_analyzer.market_time import now_et, today_et
from stock_analyzer.macro_release import release_passed, released_text
from stock_analyzer.score_text import composite_score_text
from stock_analyzer.trim_sizing import exact_shares, fmt_shares, fraction_trim_shares, shares_to_trim
from stock_analyzer.text_fmt import share_word

from stock_analyzer.constants import (
    COMPOSITE_HOLD,
    SINGLE_NAME_CEILING,
    MACRO_PROTECT_HALF_TRIM_PCT,
    MACRO_PROTECT_PNL_PCT,
    MACRO_PROTECT_PNL_WINDOW_DAYS,
    MACRO_IMMINENT_DAYS,
    MACRO_PROTECT_BEAR_MOVE,
    MACRO_WATCH_MED_WEIGHT,
    MACRO_WATCH_BEAR_MOVE,
    MACRO_WATCH_LOW_SCORE,
    MACRO_WATCH_LOW_WEIGHT,
    MACRO_OPP_SCORE,
    MACRO_OPP_BULL_MOVE,
    MACRO_OPP_WINDOW_DAYS,
    MACRO_EXPOSURE_CRITICAL_PCT,
    MACRO_EXPOSURE_HIGH_PCT,
    MACRO_EXPOSURE_MEDIUM_PCT,
    MACRO_POST_NFP_BAND_K,
    MACRO_POST_CPI_BAND_PP,
    MACRO_POST_GDP_BAND_PP,
    MACRO_POST_PPI_BAND_PP,
    MACRO_POST_RETAIL_BAND_PP,
    MACRO_TAILWIND_MENTION_MOVE,
    MACRO_PRE_LIMITED_EXPOSURE_MOVE,
    MACRO_SECTOR_MOVE_NOISE_FLOOR,
)

# NOTE: _today_et() used to be redefined here (byte-identical to
# stock_analyzer.market_time.today_et()) -- one of the ~7 duplicate copies
# market_time.py's own module docstring calls out. Closed by importing the
# canonical helper directly, so this module can never independently drift
# from the ET-vs-UTC fix in market_time.py (see the 2026-08-27 CI fix in
# tests/test_macro_playbook.py, which hit exactly this class one layer up,
# in a test fixture rather than here).


def _f(val, default=0.0):
    if val is None:
        return default
    try:
        f = float(val)
        return default if (f != f) else f
    except (TypeError, ValueError):
        return default


# ── Scenario definitions ──────────────────────────────────────────────────────
# The in-line bands in the condition texts are the constants the verdict uses
# (a number format with no trailing zeros: 20 -> "20", 0.05 -> "0.05").
_NFP_BAND = f"{MACRO_POST_NFP_BAND_K:g}"
_CPI_BAND = f"{MACRO_POST_CPI_BAND_PP:g}"
_GDP_BAND = f"{MACRO_POST_GDP_BAND_PP:g}"

# sector_moves: absolute % move for that sector under that scenario
# (positive = gain, negative = loss)
_SCENARIOS: dict = {

    "Non-Farm Payrolls": {
        "bull": {
            "label":      "Strong Beat",
            "icon":       "🐂",
            "condition":  f"Payrolls beat the consensus by more than {_NFP_BAND}K; unemployment holds or falls; upward revisions to prior months",
            "market_pct": +1.2,
            "notes":      "Consumer confidence surges. Rate-cut timeline extends but growth momentum dominates the reaction.",
            "sector_moves": {
                "Consumer Tech": +2.5, "EV & Auto": +2.0, "Financials": +2.5,
                "Semiconductors": +1.0, "AI & Data": +0.5, "AI & Cloud": +0.5,
                "Cybersecurity": +0.5, "Healthcare": +0.5, "Energy": +1.0,
                "Clean Energy": -0.5, "Defense": +0.5,
            },
        },
        "base": {
            "label":      "In-Line",
            "icon":       "📊",
            "condition":  f"Payrolls within ±{_NFP_BAND}K of the consensus; unemployment stable; wage growth near estimates",
            "market_pct": +0.2,
            "notes":      "Muted reaction. Fed stays the course. Market attention shifts to next CPI print.",
            "sector_moves": {k: 0.0 for k in [
                "Consumer Tech", "EV & Auto", "Financials", "Semiconductors",
                "AI & Data", "AI & Cloud", "Cybersecurity", "Healthcare",
                "Energy", "Clean Energy", "Defense",
            ]},
        },
        "bear": {
            "label":      "Miss + Downward Revisions",
            "icon":       "🐻",
            "condition":  f"Payrolls miss the consensus by more than {_NFP_BAND}K, or prior months are revised down sharply; unemployment rate rises",
            "market_pct": -1.8,
            "notes":      "Recession narrative takes hold. Consumer and cyclical sectors hit hardest. Defensive rotation into healthcare and defense.",
            "sector_moves": {
                "Consumer Tech": -2.5, "EV & Auto": -3.0, "Financials": -2.0,
                "Semiconductors": -1.5, "AI & Data": -1.2, "AI & Cloud": -1.0,
                "Cybersecurity": -0.8, "Healthcare": -0.5, "Energy": -1.5,
                "Clean Energy": -1.0, "Defense": -0.3,
            },
        },
    },

    "CPI Inflation": {
        "bull": {
            "label":      "Cool Print",
            "icon":       "🐂",
            "condition":  f"CPI YoY more than {_CPI_BAND} pp below the consensus; shelter costs ease",
            "market_pct": +1.5,
            "notes":      "Rate-cut timeline accelerates. Long-duration growth (AI, clean energy) leads the rally. Bonds rally, dollar weakens.",
            "sector_moves": {
                "AI & Data": +2.5, "AI & Cloud": +2.0, "Semiconductors": +2.0,
                "Clean Energy": +2.5, "EV & Auto": +1.5, "Consumer Tech": +1.5,
                "Cybersecurity": +1.2, "Healthcare": +0.8, "Financials": -0.5,
                "Energy": -0.8, "Defense": +0.3,
            },
        },
        "base": {
            "label":      "In-Line",
            "icon":       "📊",
            "condition":  f"CPI YoY within ±{_CPI_BAND} pp of the consensus; no component surprises",
            "market_pct": +0.1,
            "notes":      "Minimal reaction. Consensus already priced in. Watch shelter and services sub-components for forward signal.",
            "sector_moves": {k: 0.0 for k in [
                "AI & Data", "AI & Cloud", "Semiconductors", "Clean Energy",
                "EV & Auto", "Consumer Tech", "Cybersecurity", "Healthcare",
                "Financials", "Energy", "Defense",
            ]},
        },
        "bear": {
            "label":      "Hot Print",
            "icon":       "🐻",
            "condition":  f"CPI YoY more than {_CPI_BAND} pp above the consensus; shelter or services components sticky",
            "market_pct": -1.5,
            "notes":      "Higher-for-longer narrative returns. Growth tech hit hardest. Rate-cut probability collapses. Financials may outperform.",
            "sector_moves": {
                "AI & Data": -2.5, "AI & Cloud": -2.0, "Semiconductors": -2.0,
                "Clean Energy": -3.0, "EV & Auto": -2.0, "Consumer Tech": -1.5,
                "Cybersecurity": -1.2, "Healthcare": -0.5, "Financials": +0.8,
                "Energy": +0.5, "Defense": -0.3,
            },
        },
    },

    "FOMC Rate Decision": {
        "bull": {
            "label":      "Dovish Surprise",
            "icon":       "🐂",
            "condition":  "Rate cut delivered or clear signal of imminent cut; dovish press conference; lower dot plot",
            "market_pct": +1.8,
            "notes":      "All risk assets rally. Long-duration tech and clean energy lead. Dollar weakens, bond yields fall.",
            "sector_moves": {
                "AI & Data": +2.5, "AI & Cloud": +2.0, "Semiconductors": +2.0,
                "Clean Energy": +3.0, "EV & Auto": +2.0, "Consumer Tech": +1.8,
                "Cybersecurity": +1.5, "Healthcare": +1.0, "Financials": -0.5,
                "Energy": +0.5, "Defense": +0.5,
            },
        },
        "base": {
            "label":      "Hold + Neutral Language",
            "icon":       "📊",
            "condition":  "Hold as expected; statement unchanged; dot plot in-line; non-committal press conference",
            "market_pct": +0.2,
            "notes":      "Status quo. Brief relief rally on 'no surprise' often fades within hours.",
            "sector_moves": {k: 0.0 for k in [
                "AI & Data", "AI & Cloud", "Semiconductors", "Clean Energy",
                "EV & Auto", "Consumer Tech", "Cybersecurity", "Healthcare",
                "Financials", "Energy", "Defense",
            ]},
        },
        "bear": {
            "label":      "Hawkish Hold or Hike",
            "icon":       "🐻",
            "condition":  "Hold with hawkish language; fewer cuts in dot plot; surprise hike",
            "market_pct": -2.0,
            "notes":      "Risk-off across the board. Rate-sensitive growth (AI, clean energy) sell off hardest. Dollar surges.",
            "sector_moves": {
                "AI & Data": -2.8, "AI & Cloud": -2.5, "Semiconductors": -2.2,
                "Clean Energy": -3.5, "EV & Auto": -2.2, "Consumer Tech": -2.0,
                "Cybersecurity": -1.5, "Healthcare": -0.8, "Financials": +0.5,
                "Energy": +0.3, "Defense": -0.5,
            },
        },
    },

    "GDP Advance Estimate": {
        "bull": {
            "label":      "Above-Consensus Growth",
            "icon":       "🐂",
            "condition":  f"GDP beats the consensus by more than {_GDP_BAND} pp (QoQ annualised); PCE price index contained",
            "market_pct": +1.0,
            "notes":      "Risk-on, cyclicals and financials lead. Tempered if PCE deflator is hot — stagflation concern dampens rally.",
            "sector_moves": {
                "Financials": +2.0, "EV & Auto": +1.5, "Consumer Tech": +1.5,
                "Semiconductors": +1.2, "AI & Data": +1.0, "AI & Cloud": +1.0,
                "Energy": +1.5, "Defense": +0.8, "Healthcare": +0.5,
                "Clean Energy": +0.5, "Cybersecurity": +0.5,
            },
        },
        "base": {
            "label":      "In-Line",
            "icon":       "📊",
            "condition":  f"GDP within ±{_GDP_BAND} pp of the consensus; no major composition surprises",
            "market_pct": 0.0,
            "notes":      "Minimal reaction. Market focus returns to earnings and next CPI.",
            "sector_moves": {k: 0.0 for k in [
                "Financials", "EV & Auto", "Consumer Tech", "Semiconductors",
                "AI & Data", "AI & Cloud", "Energy", "Defense", "Healthcare",
                "Clean Energy", "Cybersecurity",
            ]},
        },
        "bear": {
            "label":      "Contraction or Sharp Miss",
            "icon":       "🐻",
            "condition":  f"GDP misses the consensus by more than {_GDP_BAND} pp",
            "market_pct": -1.5,
            "notes":      "Recession narrative dominates. Defensive rotation. Consumer and financials hit hardest.",
            "sector_moves": {
                "EV & Auto": -2.5, "Consumer Tech": -2.0, "Financials": -2.0,
                "Semiconductors": -1.8, "AI & Data": -1.5, "AI & Cloud": -1.5,
                "Energy": -2.0, "Clean Energy": -1.0, "Healthcare": -0.5,
                "Defense": -0.3, "Cybersecurity": -0.8,
            },
        },
    },

    "PPI Producer Prices": {
        "bull": {
            "label":      "Cool PPI",
            "icon":       "🐂",
            "condition":  "Core PPI below consensus — pipeline inflation easing; margin relief ahead",
            "market_pct": +0.6,
            "notes":      "Leads CPI lower. Moderate positive for growth stocks. Less market-moving than CPI.",
            "sector_moves": {
                "AI & Data": +1.0, "Semiconductors": +1.2, "EV & Auto": +1.0,
                "Clean Energy": +0.8, "Consumer Tech": +0.8, "AI & Cloud": +0.8,
                "Cybersecurity": +0.5, "Financials": -0.3, "Healthcare": +0.3,
                "Energy": -0.5, "Defense": +0.2,
            },
        },
        "base": {
            "label":      "In-Line",
            "icon":       "📊",
            "condition":  "PPI matches consensus — no surprise",
            "market_pct": 0.0,
            "notes":      "Minimal market impact. Look ahead to CPI the following day.",
            "sector_moves": {k: 0.0 for k in [
                "AI & Data", "Semiconductors", "EV & Auto", "Clean Energy",
                "Consumer Tech", "AI & Cloud", "Cybersecurity",
                "Financials", "Healthcare", "Energy", "Defense",
            ]},
        },
        "bear": {
            "label":      "Hot PPI",
            "icon":       "🐻",
            "condition":  "Core PPI above consensus — upstream inflation re-accelerating",
            "market_pct": -0.8,
            "notes":      "Signals future CPI risk. Margin compression for sectors that can't pass costs through.",
            "sector_moves": {
                "AI & Data": -1.0, "Semiconductors": -1.5, "EV & Auto": -1.5,
                "Clean Energy": -1.2, "Consumer Tech": -1.0, "AI & Cloud": -0.8,
                "Cybersecurity": -0.5, "Financials": +0.3, "Healthcare": -0.5,
                "Energy": +0.5, "Defense": -0.3,
            },
        },
    },

    "Retail Sales": {
        "bull": {
            "label":      "Strong Consumer",
            "icon":       "🐂",
            "condition":  "Retail sales beat consensus; control group (ex-autos/gas/food) +0.4%+ MoM",
            "market_pct": +0.8,
            "notes":      "Consumer resilience confirmed. Consumer-facing sectors outperform. Reduces near-term recession risk.",
            "sector_moves": {
                "Consumer Tech": +2.0, "EV & Auto": +2.0, "Financials": +1.0,
                "AI & Data": +0.5, "Semiconductors": +0.5, "Healthcare": +0.3,
                "Energy": +0.5, "AI & Cloud": +0.3, "Clean Energy": +0.2,
                "Cybersecurity": +0.3, "Defense": +0.2,
            },
        },
        "base": {
            "label":      "In-Line",
            "icon":       "📊",
            "condition":  "Retail sales near consensus ±0.2%; no major category surprises",
            "market_pct": 0.0,
            "notes":      "Minimal reaction. Consistent with stable but uninspiring consumer picture.",
            "sector_moves": {k: 0.0 for k in [
                "Consumer Tech", "EV & Auto", "Financials", "AI & Data",
                "Semiconductors", "Healthcare", "Energy", "AI & Cloud",
                "Clean Energy", "Cybersecurity", "Defense",
            ]},
        },
        "bear": {
            "label":      "Consumer Slowdown",
            "icon":       "🐻",
            "condition":  "Retail sales miss consensus; control group flat or negative",
            "market_pct": -0.8,
            "notes":      "Consumer stress signal. Discretionary and consumer-facing sectors hit hardest.",
            "sector_moves": {
                "Consumer Tech": -2.5, "EV & Auto": -2.5, "Financials": -1.0,
                "AI & Data": -0.5, "Semiconductors": -0.8, "Healthcare": -0.3,
                "Energy": -0.5, "AI & Cloud": -0.3, "Clean Energy": -0.2,
                "Cybersecurity": -0.3, "Defense": -0.2,
            },
        },
    },
}

# Action thresholds
# PROTECT weight + score gates reconcile with constants.py — the previous
# literal 18.0 contradicted SINGLE_NAME_CEILING (15.0), letting the playbook
# tolerate more concentration than the rest of the app. Similarly 44.0
# matched COMPOSITE_HOLD by coincidence; importing makes the link explicit.
_PROTECT_WEIGHT  = SINGLE_NAME_CEILING   # % — oversized position (hard single-name cap)
_PROTECT_SCORE   = COMPOSITE_HOLD        # composite score — weak fundamentals (below Hold floor)
_PROTECT_BEAR    = MACRO_PROTECT_BEAR_MOVE  # min % sector bear-move to flag PROTECT
_WATCH_WEIGHT    = MACRO_WATCH_MED_WEIGHT   # min weight for WATCH-MEDIUM
_WATCH_BEAR      = MACRO_WATCH_BEAR_MOVE    # min sector bear-move for any WATCH tier
_OPP_SCORE       = MACRO_OPP_SCORE          # min composite score for OPPORTUNITY
_OPP_BULL        = MACRO_OPP_BULL_MOVE      # min sector bull-move for OPPORTUNITY


def _pre_event_action(row, event_name: str, days_until: int) -> tuple:
    """Returns (action, priority, opp_downgraded). `opp_downgraded` is True only
    when every OPPORTUNITY condition held but the release is within
    MACRO_IMMINENT_DAYS and no WATCH branch fired, so the action is HOLD (a
    WATCH that fires first is returned as a normal WATCH, flag False)."""
    score   = _f(row.get("Score"),    50.0)
    signal  = str(row.get("Signal",   ""))
    weight  = _f(row.get("Weight (%)"), 0.0)
    pnl_pct = _f(row.get("P&L (%)"),  0.0)
    sector  = str(row.get("Sector",   ""))

    sc = _SCENARIOS.get(event_name, {})
    bear_move = abs(_f(sc.get("bear", {}).get("sector_moves", {}).get(sector, 0)))
    bull_move =    _f(sc.get("bull", {}).get("sector_moves", {}).get(sector, 0))

    if "Sell" in signal or "Strong Sell" in signal:
        return "PROTECT", "HIGH", False
    if score < _PROTECT_SCORE and bear_move >= _PROTECT_BEAR:
        return "PROTECT", "HIGH", False
    if weight > _PROTECT_WEIGHT and bear_move >= _PROTECT_BEAR:
        return "PROTECT", "HIGH", False
    if (pnl_pct < MACRO_PROTECT_PNL_PCT and bear_move >= _PROTECT_BEAR
            and days_until <= MACRO_PROTECT_PNL_WINDOW_DAYS):
        return "PROTECT", "MEDIUM", False

    opp_in_window = False
    if (score >= _OPP_SCORE and
            ("Buy" in signal or "Strong Buy" in signal) and
            bull_move >= _OPP_BULL and days_until <= MACRO_OPP_WINDOW_DAYS):
        if days_until > MACRO_IMMINENT_DAYS:
            return "OPPORTUNITY", "OK", False
        # Inside the macro window: not shown as an add. Fall through to the
        # WATCH checks; only a plain HOLD carries the downgrade flag.
        opp_in_window = True

    if bear_move >= _PROTECT_BEAR and weight >= _WATCH_WEIGHT:
        return "WATCH", "MEDIUM", False
    if bear_move >= _WATCH_BEAR and (score < MACRO_WATCH_LOW_SCORE or weight >= MACRO_WATCH_LOW_WEIGHT):
        return "WATCH", "LOW", False

    return "HOLD", "OK", opp_in_window


def _build_rationale(row, event_name: str, action: str, opp_downgraded: bool = False) -> str:
    ticker  = str(row.get("Ticker", ""))
    sector  = str(row.get("Sector", ""))
    weight  = _f(row.get("Weight (%)"), 0.0)
    score   = _f(row.get("Score"),      50.0)
    signal  = str(row.get("Signal",     ""))
    pnl_pct = _f(row.get("P&L (%)"),   0.0)

    sc         = _SCENARIOS.get(event_name, {})
    bear_move  = abs(_f(sc.get("bear", {}).get("sector_moves", {}).get(sector, 0)))
    bull_move  =    _f(sc.get("bull", {}).get("sector_moves", {}).get(sector, 0))
    bear_label = sc.get("bear", {}).get("label", "miss scenario")
    bull_label = sc.get("bull", {}).get("label", "beat scenario")

    if action == "PROTECT":
        if "Sell" in signal:
            return (
                f"**{ticker}** already has a Sell signal — heading into a binary event where "
                f"{sector} could move ~{bear_move:.0f}% on a miss is event risk on a broken thesis. "
                f"The worst combination in portfolio management."
            )
        if score < _PROTECT_SCORE:
            return (
                f"**{ticker}** composite score is {composite_score_text(score)}/100 — weak fundamentals compounded "
                f"by a binary event that could move {sector} ~{bear_move:.0f}% on a miss. "
                f"Each risk layer independently justifies reducing size. Both together mandate action."
            )
        if weight > _PROTECT_WEIGHT:
            return (
                f"**{ticker}** is {weight:.0f}% of your portfolio — the institutional rule: "
                f"no single position above {_PROTECT_WEIGHT:.0f}% going into a binary event regardless of conviction. "
                f"A ~{bear_move:.0f}% sector move on a miss creates asymmetric downside at this size."
            )
        return (
            f"**{ticker}** is down {abs(pnl_pct):.0f}% and in a sector with ~{bear_move:.0f}% "
            f"downside in the bear case. An event-driven gap down compounds an existing loss — "
            f"limited upside to holding through the release."
        )

    if action == "OPPORTUNITY" or (action == "HOLD" and opp_downgraded):
        text = (
            f"**{ticker}** is high-conviction (score {composite_score_text(score)}/100, {signal}) in {sector} — "
            f"a sector that could move ~{bull_move:.0f}% on a {bull_label}. "
            f"Analyst rating changes ahead of the release are flagged to watch, not acted on: they size nothing here."
        )
        if action == "HOLD":
            text += (f" With the release within {MACRO_IMMINENT_DAYS} days this isn't shown as an add "
                     "here; any add is Grow Today's call (📈 Analysis).")
        return text

    if action == "WATCH":
        return (
            f"**{ticker}** ({sector}) has ~{bear_move:.0f}% sector exposure in the bear scenario. "
            f"Score {composite_score_text(score)}/100, weight {weight:.1f}%. No pre-event action required — "
            f"but if the bear scenario prints, check the 📊 Post-Event Results tab once the "
            f"number drops for a fresh, outcome-specific action rather than guessing now."
        )

    if bear_move < MACRO_PRE_LIMITED_EXPOSURE_MOVE:
        return f"**{ticker}** has limited direct exposure to this event category. No action needed."
    return (
        f"**{ticker}** — score {composite_score_text(score)}/100, weight {weight:.1f}%. "
        f"Risk/reward of holding through the release is acceptable at current size."
    )


def _action_detail(row, event_name: str, action: str, time_et=None) -> str:
    ticker  = str(row.get("Ticker", ""))
    sector  = str(row.get("Sector", ""))
    weight  = _f(row.get("Weight (%)"), 0.0)
    shares  = exact_shares(row)
    price   = _f(row.get("Price"),  0.0)
    mval    = _f(row.get("Market Value"), 0.0)

    sc        = _SCENARIOS.get(event_name, {})
    bear_move = abs(_f(sc.get("bear", {}).get("sector_moves", {}).get(sector, 0)))

    if action == "PROTECT":
        if weight > _PROTECT_WEIGHT:
            trim_sh    = shares_to_trim(shares, weight, SINGLE_NAME_CEILING)
            if trim_sh < 1:
                return (
                    f"Over the ~{SINGLE_NAME_CEILING:.0f}% line by less than one share at today's price, "
                    "so no trim is sized. Keep stops in place through the release."
                )
            trim_val   = round(trim_sh * (mval / shares)) if shares > 0 else 0
            return (
                f"Trim to ≈{SINGLE_NAME_CEILING:.0f}% weight: **sell {trim_sh:,} {share_word(trim_sh)} (≈${trim_val:,.0f})** before the event. "
                f"Keep the core position for the upside scenario — just cap the binary event risk."
            )
        trim_sh  = fraction_trim_shares(shares, MACRO_PROTECT_HALF_TRIM_PCT)
        if trim_sh < 1:
            return (
                f"A {MACRO_PROTECT_HALF_TRIM_PCT:.0f}% reduction of a {fmt_shares(shares)}-share position is under one share, "
                "so no trim is sized. Keep stops in place through the release."
            )
        trim_val = round(trim_sh * price)
        return (
            f"Reduce {MACRO_PROTECT_HALF_TRIM_PCT:.0f}% before the release: **sell {trim_sh:,} {share_word(trim_sh)} (≈${trim_val:,.0f})**. "
            f"Re-enter from a smaller base if the report clears the risk."
        )

    if action == "OPPORTUNITY":
        # S-D D6: only one sizing path hands out share counts, so no size here.
        return (
            "Positive setup into the event. For an add, check 📈 Analysis — "
            "it shows whether Grow Today is calling one today, and its size."
        )

    return (
        f"Hold current position. Stops in place. "
        + (f"Be at your terminal when the release drops at {time_et} ET."
           if time_et else "Be at your terminal when the release drops.")
    )


def _post_event_rules(row, event_name: str) -> str:
    ticker     = str(row.get("Ticker", ""))
    sector     = str(row.get("Sector", ""))
    sc         = _SCENARIOS.get(event_name, {})
    bear_move  = _f(sc.get("bear", {}).get("sector_moves", {}).get(sector, 0))
    bull_move  = _f(sc.get("bull", {}).get("sector_moves", {}).get(sector, 0))
    bear_label = sc.get("bear", {}).get("label", "miss")
    bull_label = sc.get("bull", {}).get("label", "beat")

    rules = []
    if bear_move < -MACRO_WATCH_BEAR_MOVE:
        rules.append(
            f"**If {bear_label}:** Check {ticker} pre-market. "
            f"If down {abs(bear_move):.0f}%+, confirm thesis holds before staying long — "
            f"gaps bypass stops entirely."
        )
    if bull_move > MACRO_TAILWIND_MENTION_MOVE:
        rules.append(
            f"**If {bull_label}:** Resist chasing the open gap on {ticker}. "
            f"Wait for the first 30-min candle to confirm direction before adding."
        )
    if not rules:
        rules.append(
            f"Monitor {ticker} for secondary spillover in the 24h post-release."
        )
    return "  ·  ".join(rules)


def build_event_playbooks(
    events: list,
    port_df,
    total_val: float,
    now=None,
) -> list:
    """
    Generate a Pre-Event Playbook for each upcoming HIGH-impact event.

    Parameters
    ----------
    events    : list of event dicts from build_macro_calendar (future events only)
    port_df   : enriched portfolio DataFrame
    total_val : total portfolio market value ($)

    Returns list of playbook dicts sorted by date.
    """
    if port_df is None or port_df.empty:
        return []

    now       = now or now_et()
    today     = today_et()
    playbooks = []

    for event in events:
        if event.get("impact") != "HIGH":
            continue

        ev_name    = event["event"]
        ev_date    = event["date"]
        days_until = (ev_date - today).days

        if days_until < 0:
            continue

        sc_def = _SCENARIOS.get(ev_name)
        if not sc_def:
            continue

        time_et            = event.get("time_et")
        released           = release_passed(ev_date, time_et, now) is True
        positions          = []
        total_bear_impact  = 0.0
        total_bull_impact  = 0.0

        for _, row in port_df.iterrows():
            sector    = str(row.get("Sector", ""))
            mval      = _f(row.get("Market Value"), 0.0)

            bull_move = _f(sc_def["bull"]["sector_moves"].get(sector, 0))
            base_move = _f(sc_def["base"]["sector_moves"].get(sector, 0))
            bear_move = _f(sc_def["bear"]["sector_moves"].get(sector, 0))

            if abs(bull_move) < MACRO_SECTOR_MOVE_NOISE_FLOOR and abs(bear_move) < MACRO_SECTOR_MOVE_NOISE_FLOOR:
                continue

            bull_impact = round(mval * bull_move / 100, 0)
            base_impact = round(mval * base_move / 100, 0)
            bear_impact = round(mval * bear_move / 100, 0)
            total_bull_impact += bull_impact
            total_bear_impact += bear_impact

            action, priority, opp_down = _pre_event_action(row, ev_name, days_until)
            rationale        = _build_rationale(row, ev_name, action, opp_down)
            detail           = (released_text(time_et) if released
                                else _action_detail(row, ev_name, action, time_et))
            post_evt         = _post_event_rules(row, ev_name)

            positions.append({
                "ticker":        str(row.get("Ticker", "")),
                "sector":        sector,
                "weight":        _f(row.get("Weight (%)"), 0.0),
                "score":         _f(row.get("Score"),      50.0),
                "signal":        str(row.get("Signal",     "")),
                "pnl_pct":       _f(row.get("P&L (%)"),   0.0),
                "market_value":  mval,
                "shares":        exact_shares(row),
                "price":         _f(row.get("Price"),      0.0),
                "action":        action,
                "priority":      priority,
                "rationale":     rationale,
                "detail":        detail,
                "post_event":    post_evt,
                "bull_impact":   bull_impact,
                "base_impact":   base_impact,
                "bear_impact":   bear_impact,
                "bull_move_pct": bull_move,
                "bear_move_pct": bear_move,
            })

        _order = {"PROTECT": 0, "WATCH": 1, "OPPORTUNITY": 2, "HOLD": 3}
        positions.sort(key=lambda x: (_order.get(x["action"], 4), -x["weight"]))

        # Portfolio exposure = % of portfolio in sectors with high bear sensitivity
        exposed_val  = sum(p["market_value"] for p in positions if abs(p["bear_move_pct"]) >= _PROTECT_BEAR)
        exposure_pct = round(exposed_val / total_val * 100, 1) if total_val > 0 else 0.0

        if exposure_pct >= MACRO_EXPOSURE_CRITICAL_PCT:
            exp_level, exp_color = "CRITICAL", "#ef4444"
        elif exposure_pct >= MACRO_EXPOSURE_HIGH_PCT:
            exp_level, exp_color = "HIGH",     "#f59e0b"
        elif exposure_pct >= MACRO_EXPOSURE_MEDIUM_PCT:
            exp_level, exp_color = "MEDIUM",   "#3b82f6"
        else:
            exp_level, exp_color = "LOW",      "#22c55e"

        protect_count = sum(1 for p in positions if p["action"] == "PROTECT")
        watch_count   = sum(1 for p in positions if p["action"] == "WATCH")
        opp_count     = sum(1 for p in positions if p["action"] == "OPPORTUNITY")

        playbooks.append({
            "event":             ev_name,
            "date":              ev_date,
            "days_until":        days_until,
            "days_label":        event.get("days_label", ""),
            "time_et":           time_et,
            "released":          released,
            "category":          event.get("category", ""),
            "description":       event.get("description", ""),
            "estimate":          event.get("estimate"),
            "previous":          event.get("previous"),
            "context":           event.get("context", ""),
            "watch_for":         event.get("watch_for", []),
            "exposure_pct":      exposure_pct,
            "exposure_level":    exp_level,
            "exposure_color":    exp_color,
            "total_bear_impact": round(total_bear_impact, 0),
            "total_bull_impact": round(total_bull_impact, 0),
            "protect_count":     protect_count,
            "watch_count":       watch_count,
            "opp_count":         opp_count,
            "positions":         positions,
            "scenarios":         sc_def,
        })

    playbooks.sort(key=lambda x: x["date"])
    return playbooks


# ── Post-event scenario classification ────────────────────────────────────────

# Per-event thresholds: how much actual must beat/miss estimate to leave "base"
# higher_is_bull: True = higher actual is bullish (NFP, GDP, Retail Sales)
#                 False = lower actual is bullish (CPI, PPI — lower inflation = good)
# No fallback reference: FRED publishes the result, never the forecast, so a
# verdict needs a consensus the owner enters; FOMC is never classified (FRED's
# FEDFUNDS is a monthly average that never contains the decision). Bands: constants.py.
_SCENARIO_THRESHOLDS: dict = {
    "Non-Farm Payrolls":    {"higher_is_bull": True,  "beat": MACRO_POST_NFP_BAND_K,     "miss": MACRO_POST_NFP_BAND_K},
    "CPI Inflation":        {"higher_is_bull": False, "beat": MACRO_POST_CPI_BAND_PP,    "miss": MACRO_POST_CPI_BAND_PP},
    "GDP Advance Estimate": {"higher_is_bull": True,  "beat": MACRO_POST_GDP_BAND_PP,    "miss": MACRO_POST_GDP_BAND_PP},
    "PPI Producer Prices":  {"higher_is_bull": False, "beat": MACRO_POST_PPI_BAND_PP,    "miss": MACRO_POST_PPI_BAND_PP},
    "Retail Sales":         {"higher_is_bull": True,  "beat": MACRO_POST_RETAIL_BAND_PP, "miss": MACRO_POST_RETAIL_BAND_PP},
}


def _parse_number(val) -> float | None:
    """
    Extract a float from either a raw numeric or a FRED-formatted string.
    Handles strings like 'NFP Chg: +115K', 'CPI YoY: +2.45%', 'GDP QoQ Ann.: -1.6%'.
    Strips commas, then searches for the first signed/unsigned number.
    """
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    import re as _re
    m = _re.search(r'[+-]?\d+\.?\d*', str(val).replace(',', ''))
    if m:
        try:
            return float(m.group())
        except ValueError:
            pass
    return None


def classify_scenario(event_name: str, actual, estimate=None) -> str | None:
    """
    Determine which scenario played out based on actual vs estimate.
    Returns 'bull', 'base', 'bear', or None if data is insufficient.
    Accepts both raw floats and FRED-formatted strings (e.g. 'NFP Chg: +115K').
    Compares actual to the estimate only. There is no fallback reference: with
    no estimate (or one that doesn't parse), or an event with no threshold entry
    (FOMC), the result is None.
    """
    if actual is None:
        return None
    cfg = _SCENARIO_THRESHOLDS.get(event_name)
    if not cfg:
        return None
    a = _parse_number(actual)
    if a is None:
        return None
    ref = _parse_number(estimate)
    if ref is None:
        return None
    beat, miss = cfg["beat"], cfg["miss"]
    if cfg["higher_is_bull"]:
        if a > ref + beat:  return "bull"
        if a < ref - miss:  return "bear"
        return "base"
    else:
        if a < ref - beat:  return "bull"
        if a > ref + miss:  return "bear"
        return "base"


def build_post_event_analysis(
    event: dict,
    port_df,
    total_val: float,
    scenario_key: str,
) -> dict:
    """
    Build post-event portfolio impact analysis for the scenario that played out.

    Parameters
    ----------
    event        : event dict from build_macro_calendar
    port_df      : enriched portfolio DataFrame with Sector, Market Value, etc.
    total_val    : total portfolio market value ($)
    scenario_key : 'bull', 'base', or 'bear'

    Returns dict with scenario details and per-position impacts + actions.
    """
    ev_name = event["event"]
    sc_def  = _SCENARIOS.get(ev_name)
    if not sc_def or scenario_key not in sc_def:
        return {}

    sc = sc_def[scenario_key]
    positions    = []
    total_impact = 0.0

    for _, row in (port_df if port_df is not None else _pd.DataFrame()).iterrows():
        sector      = str(row.get("Sector", ""))
        mval        = _f(row.get("Market Value"), 0.0)
        ticker      = str(row.get("Ticker", ""))
        weight      = _f(row.get("Weight (%)"),  0.0)
        score       = _f(row.get("Score"),       50.0)
        signal      = str(row.get("Signal",      ""))
        pnl_pct     = _f(row.get("P&L (%)"),     0.0)
        shares      = exact_shares(row)
        price       = _f(row.get("Price"),       0.0)

        sector_move   = _f(sc["sector_moves"].get(sector, 0))
        if abs(sector_move) < MACRO_SECTOR_MOVE_NOISE_FLOOR:
            continue
        dollar_impact  = round(mval * sector_move / 100, 0)
        total_impact  += dollar_impact

        if scenario_key == "bull":
            if (sector_move >= MACRO_OPP_BULL_MOVE
                    and score >= MACRO_OPP_SCORE and "Buy" in signal):
                # Uses the pre-event OPPORTUNITY constants (owner 2026-12-15) without
                # its release-window condition, which doesn't apply after the
                # event. Awareness only (PostEventAuto C2, owner
                # Q3): this tier checks only the sector move, score and signal, not
                # the S&P 500 trend hold, the G-07 macro hold, the leverage gate or
                # the single-name ceiling, so it never says "add". Grow Today owns
                # any add.
                action = "TAILWIND"
                detail = (
                    f"Sector tailwind of {sector_move:+.1f}% in this outcome. "
                    f"For an add, check 📈 Analysis — it shows whether Grow Today "
                    f"is calling one today, and its size."
                )
            elif sector_move >= MACRO_TAILWIND_MENTION_MOVE:
                action = "HOLD"
                detail = f"Positive sector tailwind ({sector_move:+.1f}%). No change from this release."
            else:
                action = "HOLD"
                detail = "Limited direct sector exposure. Monitor for indirect spillover."
        elif scenario_key == "bear":
            # Uses the pre-event constants (owner 2026-12-15): PROTECT is
            # MACRO_PROTECT_BEAR_MOVE + MACRO_WATCH_MED_WEIGHT (the pre-event
            # WATCH-MEDIUM weight), WATCH is MACRO_WATCH_BEAR_MOVE with no score or
            # weight gate. sector_move is signed here, the pre-event bear_move is
            # a positive magnitude.
            if (sector_move <= -MACRO_PROTECT_BEAR_MOVE
                    and weight >= MACRO_WATCH_MED_WEIGHT):
                # Same underlying "de-risk around this event" action as the
                # pre-event playbook's PROTECT tier above — kept as one verb
                # across pre/post so the module doesn't split its own vocabulary.
                # No trim size or stop instruction here: the sell and stop checks
                # on 🏠 Act Today own those (the stop is a full conditional exit).
                action = "PROTECT"
                detail = (
                    f"Significant sector headwind ({sector_move:.1f}%) on a {weight:.1f}% position. "
                    f"Review whether the thesis still holds; a sell or stop change "
                    f"comes from the checks on 🏠 Act Today."
                )
            elif sector_move <= -MACRO_WATCH_BEAR_MOVE:
                action = "WATCH"
                detail = (
                    f"Sector headwind ({sector_move:.1f}%). Watch for follow-through selling; "
                    f"a sell or stop change comes from the checks on 🏠 Act Today."
                )
            else:
                action = "HOLD"
                detail = f"Modest sector impact ({sector_move:.1f}%). Hold — limited direct exposure."
        else:
            action = "HOLD"
            detail = "In-line result. No significant sector rotation expected. Hold and reassess at next catalyst."

        positions.append({
            "ticker":        ticker,
            "sector":        sector,
            "weight":        weight,
            "score":         score,
            "signal":        signal,
            "pnl_pct":       pnl_pct,
            "shares":        shares,
            "price":         price,
            "market_value":  mval,
            "sector_move":   sector_move,
            "dollar_impact": dollar_impact,
            "action":        action,
            "action_detail": detail,
        })

    positions.sort(key=lambda x: abs(x["dollar_impact"]), reverse=True)

    return {
        "event":          ev_name,
        "date":           event["date"],
        "scenario_key":   scenario_key,
        "scenario_label": sc["label"],
        "scenario_icon":  sc["icon"],
        "scenario_notes": sc["notes"],
        "market_pct":     sc["market_pct"],
        "total_impact":   round(total_impact, 0),
        "positions":      positions,
    }


def get_scenario_conditions(event_name: str) -> dict:
    """Return {bull_condition, base_condition, bear_condition} strings for an event."""
    sc = _SCENARIOS.get(event_name, {})
    return {
        "bull": sc.get("bull", {}).get("condition", ""),
        "base": sc.get("base", {}).get("condition", ""),
        "bear": sc.get("bear", {}).get("condition", ""),
    }

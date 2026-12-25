"""
Concentration cards that need no risk metrics: unclassified-holdings note, the sector
decision card (No Sector Trim / Buys Held, No Trim / Sector Trim Trigger Reached) and the
single-name ceiling (sell-check batch 3C, chunk C1; docs/plans/sell-check-unread-3c.md).
RiskAdvisorElevatedVsRoom (owner 2026-12-25): the sector card's band is read from the RAW
market-value share (`concentration_band`), not the 1-dp weight column; only
`SECTOR_TRIM_TRIGGER` makes it a trim (HIGH), `SECTOR_CEILING` up to it is the "Buys Held,
No Trim" card (MEDIUM) and below the cap it is the "No Sector Trim" card (OK).

Moved verbatim out of `risk_advisor.build_risk_advisor_recommendations`. These cards
are pure weight arithmetic over `port_df` (weights, sector, score, price), the trade
journal (same-day BUY exclusion) and the portfolio value; they never read beta,
Sharpe, volatility, drawdown or any return series. So they can run when the portfolio
risk metrics cannot be measured (`port_risk` None, e.g. a young listing above
`PORTFOLIO_RISK_UNMEASURED_MAX_PCT`), which is what `build_risk_bundle` and the Brief
use them for. `build_risk_advisor_recommendations` calls `build` and extends its list
with the result in the same position, so a measured book's output is unchanged.

`build` returns None when the list cannot be built (empty `port_df`, no usable
portfolio value; the offline sentinel, never a silent `[]`). A book with a real sector
always carries one sector rec (OK, MEDIUM or HIGH); `[]` is a checked book with no real
sector and nothing else to say.

Plain-text notes only (no markup, no dollar signs); the app escapes at the HTML sink.
"""
from __future__ import annotations

import math
from collections import defaultdict

import pandas as pd

from stock_analyzer import concentration_band
from stock_analyzer import risk_window
from stock_analyzer import sector_trim_size as _sector_trim_size
from stock_analyzer.earnings_advisor import _today_et
from stock_analyzer.constants import (
    SECTOR_CEILING,
    SECTOR_ELEVATED,
    SECTOR_TRIM_TRIGGER,
    SINGLE_NAME_CEILING,
    UNCLASSIFIED_SECTOR,
    WEAK_CONVICTION_SCORE,
)

# The rec types `build` can emit. `filter_full` keeps exactly these from a full advisor list.
CONCENTRATION_TYPES = frozenset({
    "unclassified_holdings",
    "sector_concentration",
    "single_name_concentration",
})

# `risk_coverage["state"]` for a book whose risk metrics could not be measured
# (risk_window's "unmeasured"; the same literal watchlist_offline reads).
_STATE_UNMEASURED = "unmeasured"
# coverage_note's own opening for an unmeasured book; a note that doesn't open with it
# (its generic fallback on a malformed dict) would contradict the line it is put in.
_UNMEASURED_NOTE_OPENS = "Portfolio risk can't be measured"


def _f(val, default=0.0):
    """Safe float conversion: returns default for None / NaN."""
    if val is None:
        return default
    try:
        f = float(val)
        return default if (f != f) else f
    except (TypeError, ValueError):
        return default


def _beta_ok(val):
    """Return the float or None; never coerce None to 0 (a withheld score stays None)."""
    if val is None:
        return None
    try:
        f = float(val)
        return None if (f != f) else f
    except (TypeError, ValueError):
        return None


def _join_and(names: list[str]) -> str:
    """"ANT", "ANT and NEW", "A, B and C"."""
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def bought_today_tickers(trades_df) -> set[str]:
    """Upper-cased tickers with a same-day BUY in `trades_df` (ET calendar day).

    A ticker with a same-day BUY is held back from the sector rec's `trim_candidates`
    (surfaced in `trim_excluded_recent`), and from the beta rec's trim pick: the
    whiplash of Grow Today recommending a buy and, hours later on the same brief, the
    trim plan naming that exact position for a full exit. Moved verbatim from
    `build_risk_advisor_recommendations`, which now calls this for its beta rec.
    """
    _bought_today: set[str] = set()
    if trades_df is not None and not trades_df.empty:
        _today = _today_et()
        for _, _tr in trades_df.iterrows():
            if str(_tr.get("action", "") or "").upper() != "BUY":
                continue
            _ta = _tr.get("traded_at")
            if _ta is None:
                continue
            # traded_at is a Supabase timestamptz (UTC) — must convert to ET
            # before taking the calendar date, or a buy filled after ~8pm ET
            # rolls into "tomorrow" in UTC and silently isn't excluded (the
            # exact whiplash this check exists to prevent). utc=True handles
            # both a raw ISO string and an already-parsed Timestamp.
            _ta_ts = pd.to_datetime(_ta, utc=True, errors="coerce")
            if pd.isna(_ta_ts):
                continue
            _ta_date = _ta_ts.tz_convert("America/New_York").date()
            if _ta_date == _today:
                _bought_today.add(str(_tr.get("ticker", "")).upper())
    return _bought_today


def build(
    port_df: pd.DataFrame,
    held_data: dict,
    portfolio_value: float,
    gate_denom: float | None = None,
    trades_df: pd.DataFrame | None = None,
    *,
    trades_unread: bool = False,
) -> list[dict] | None:
    """The unclassified / sector / single-name concentration recs, in the order
    `build_risk_advisor_recommendations` appends them. None when `port_df` is empty or
    the portfolio value is missing or not positive; `[]` when nothing is breached.

    `held_data` is accepted for signature parity with the advisor and is not read.
    `gate_denom` / `trades_df`: see `build_risk_advisor_recommendations`.
    `trades_unread`: True when the trade journal couldn't be read, so `trades_df` shows no
    same-day BUY by default; the sector rec's `trim_unscored_note` then says a name bought
    today may be listed in the trim (disclosure only, no trim is changed).
    """
    if port_df is None or port_df.empty:
        return None
    # Don't fabricate a $50k portfolio when the real value is missing (see the advisor).
    if portfolio_value is None or portfolio_value <= 0:
        return None
    pv = portfolio_value

    recs: list[dict] = []

    # Same-day BUY tickers (see bought_today_tickers).
    _bought_today = bought_today_tickers(trades_df)

    # ── Concentration-rec basis: whatever `gate_denom` the caller passes ───────
    # This is a basis-agnostic seam: the recs scale weights by _acct_f = pv/gate_denom
    # and size trims off _gd. CURRENT POLICY (2026-07-09, reqs G-19): app.py passes
    # gate_denom = invested equity, so _acct_f = 1.0, _gd = pv → the recs are pure
    # EQUITY-basis (no scaling). The seam is retained so the basis stays a one-line
    # policy choice at the call site (a prior 2026-06-26 policy passed net capital
    # here to tighten under margin; reversed — do not re-tighten without a policy
    # discussion). Only the two concentration recs use it — beta/Sharpe recs keep
    # equity weight (a different risk dimension).
    _acct_f     = (pv / gate_denom) if (gate_denom and 0 < gate_denom < pv) else 1.0
    _acct_basis = _acct_f > 1.0
    _gd         = gate_denom if _acct_basis else pv   # denominator for trim-$ math

    # ── Per-ticker lookup (only the fields the concentration cards read) ──────
    tr_map: dict[str, dict] = {}
    for _, row in port_df.iterrows():
        t  = row["Ticker"]
        tr_map[t] = {
            "weight":       _f(row.get("Weight (%)")),
            "market_value": _f(row.get("Market Value")),
            "price":        _f(row.get("Price")),
            "pnl_pct":      _f(row.get("P&L (%)")),
            "score":        _f(row.get("Score")),
            # None-preserving composite (never coerced to 0.0) — a priced name
            # with a missing score must NOT masquerade as "lowest conviction" in
            # the trim ranking below. `_beta_ok` is a generic None-safe float.
            "score_raw":    _beta_ok(row.get("Score")),
            "sector":       str(row.get("Sector", "Other")).strip(),
        }

    # ── 6. SECTOR CONCENTRATION ──────────────────────────────────────────────
    # Same thresholds Trade Review uses for sector-mix flagging and Grow Today
    # uses for add-to-winner suppression — Risk Advisor now also surfaces them
    # as a first-class portfolio risk so the user gets a coherent story.
    sector_weights: dict[str, float]      = defaultdict(float)
    sector_holdings: dict[str, list[dict]] = defaultdict(list)
    for t, tr in tr_map.items():
        sec = tr.get("sector") or "Other"
        sector_weights[sec]  += tr["weight"]
        sector_holdings[sec].append({
            "ticker":       t,
            "weight":       tr["weight"],
            "market_value": tr["market_value"],
            "price":        tr["price"],
            "pnl_pct":      tr["pnl_pct"],
            "score_raw":    tr["score_raw"],   # None-preserving; for conviction rank
        })

    # The "Other" catch-all is not a real correlated sector — it's the bucket
    # unclassified holdings land in. A hard-cap "breach" on it is a classification
    # artifact, and "trim Other / redeploy" is incoherent advice. Exclude it from
    # the concentration scan (top-sector pick AND redeploy targets); surface it
    # separately as a data-hygiene note so the gap is visible, not silent.
    real_sector_weights = {
        s: w for s, w in sector_weights.items() if s != UNCLASSIFIED_SECTOR
    }
    other_wt = sector_weights.get(UNCLASSIFIED_SECTOR, 0.0)
    if other_wt >= SECTOR_ELEVATED:
        other_names = sorted(
            sector_holdings[UNCLASSIFIED_SECTOR], key=lambda h: -h["weight"]
        )
        other_str = ", ".join(h["ticker"] for h in other_names[:6])
        if len(other_names) > 6:
            other_str += f" +{len(other_names) - 6} more"
        recs.append({
            "priority": "LOW",
            "type":     "unclassified_holdings",
            "title":    f"{other_wt:.1f}% Unclassified — Sector Tags Pending",
            "problem": (
                f"**{other_wt:.1f}% of your portfolio ({other_str})** has no sector "
                "classification, so it sits in the catch-all \"Other\" bucket. "
                "These names are excluded from sector concentration caps until "
                "they're tagged — a real sector overweight could hide here."
            ),
            "recommendation": (
                "These holdings need a sector mapping before concentration caps "
                "can cover them. They are NOT a real sector, so no trim is implied "
                "— this is a data-quality note, not a risk action."
            ),
        })

    if real_sector_weights:
        # RiskAdvisorElevatedVsRoom (B3): the band is read from the RAW market-value
        # share over the gate denominator (== sector_value / pv * 100 * _acct_f), never
        # from the rounded weight column, so a rounded sum can't read the other side of
        # a cap than the dollars do. Falls back to the rounded sum when the frame can't
        # be read raw.
        _tier = concentration_band.raw_sector_pcts(port_df, denom=_gd)
        if not _tier:
            _tier = {s: w * _acct_f for s, w in real_sector_weights.items()}
        top_sec, top_pct = max(_tier.items(), key=lambda x: x[1])
        band = concentration_band.sector_band(top_pct)
        txt = concentration_band.pct_text(top_pct)

        def _top_three():
            _hold = sorted(sector_holdings[top_sec], key=lambda h: -h["weight"])[:3]
            _roots = [
                {
                    "ticker":       h["ticker"],
                    "value":        round(h["weight"] * _acct_f, 1),
                    "weight":       h["weight"] * _acct_f,
                    "market_value": h["market_value"],
                    "label":        f"{h['weight'] * _acct_f:.1f}% weight  ·  P&L {h['pnl_pct']:+.1f}%",
                }
                for h in _hold
            ]
            _names = "  ·  ".join(
                f"**{h['ticker']}** ({h['weight'] * _acct_f:.1f}%)" for h in _hold
            )
            return _roots, _names

        if band == concentration_band.UNDER:
            # Checked and under the cap: the app's decision is "no sector trim", stated.
            recs.append({
                "priority": "OK",
                "type":     "sector_concentration",
                "sector":   top_sec,
                "sector_band": band,
                "sector_pct":  top_pct,
                "title":    f"{top_sec} {txt}% — No Sector Trim",
                "problem": "", "root_cause": "", "root_tickers": [],
                "recommendation": (
                    f"No trim: {top_sec} is {txt}% of your holdings, under your "
                    f"{SECTOR_CEILING:.0f}% sector cap. Any size 🏠 Grow Today, 📋 Watchlist, "
                    f"📈 Analysis, 🏠 Research or a buy email gives a stock keeps its sector at or under "
                    f"{SECTOR_CEILING:.0f}% at the price it was sized at. At "
                    f"{SECTOR_CEILING:.0f}% new buys in a sector are held; at "
                    f"{SECTOR_TRIM_TRIGGER:.0f}% 🏠 Act Today trims your largest sector "
                    f"back to {SECTOR_ELEVATED:.0f}% of what stays invested."
                ),
                "expected_outcome": "",
                "institutional_lens": "",
            })
        elif band == concentration_band.AT_CAP:
            # At or above the cap, under the trim trigger: buys are held, nothing is
            # trimmed (the 15 / 18 single-name pattern). Carries no trim_* payload.
            _band_roots, _band_names = _top_three()
            recs.append({
                "priority": "MEDIUM",
                "type":     "sector_concentration",
                "sector":   top_sec,
                "sector_band": band,
                "sector_pct":  top_pct,
                "title":    f"{top_sec} {txt}% — Buys Held, No Trim",
                "problem": (
                    f"**{txt}% of your portfolio sits in {top_sec}**, at or above your "
                    f"{SECTOR_CEILING:.0f}% sector cap and under the "
                    f"{SECTOR_TRIM_TRIGGER:.0f}% sector trim trigger."
                ),
                "root_cause": f"Largest {top_sec} positions: {_band_names}.",
                "root_tickers": _band_roots,
                "recommendation": (
                    f"No trim: {top_sec} is {txt}% of your holdings, at or above your "
                    f"{SECTOR_CEILING:.0f}% sector cap, so new buys in it are held. "
                    f"🏠 Act Today trims {top_sec} back to {SECTOR_ELEVATED:.0f}% of what "
                    f"stays invested only if it reaches {SECTOR_TRIM_TRIGGER:.0f}%."
                ),
                "expected_outcome": "",
                "institutional_lens": "",
            })

        if band == concentration_band.TRIM:
            root_tickers, top_names_str = _top_three()
            # Reached only at or above SECTOR_TRIM_TRIGGER (band TRIM).
            # SectorTrimCashDenom: the trim is sized on a CASH basis (the sector is at
            # or under SECTOR_ELEVATED after the sale even if the proceeds are not
            # redeployed), not on the old reinvest basis. S = the top sector's market
            # value (the same members as `sector_members`). The equity basis (today)
            # shrinks the denominator with the sale; the dormant net-capital basis does
            # not. X is None when it can't be sized: the card still fires on its weight
            # with no dollar figure (basis-only list), NEVER on the smaller reinvest number.
            sector_value = float(sum(
                _f(h["market_value"]) for h in sector_holdings[top_sec]
            ))
            trim_x = _sector_trim_size.cash_trim_dollars(
                sector_value, _gd, SECTOR_ELEVATED, denom_shrinks=not _acct_basis
            )
            trim_dollar = math.ceil(trim_x) if trim_x is not None else None
            # Share of today's invested holdings (not a weight move: kept as cash the
            # sector's weight falls by less than this).
            trim_pp = round(trim_x / _gd * 100.0, 1) if trim_x is not None else None
            trim_basis = "cash_net_capital" if _acct_basis else "cash_equity"
            if trim_dollar is not None:
                _trim_phrase = (
                    f"by approximately **${trim_dollar:,.0f} "
                    f"({trim_pp:.1f}% of your invested holdings)** to bring it back to "
                    f"{SECTOR_ELEVATED:.0f}% of what stays invested, even if you keep the cash."
                )
                _outcome_phrase = (
                    f"Selling about **${trim_dollar:,.0f}** of {top_sec} brings it from "
                    f"{txt}% to {SECTOR_ELEVATED:.0f}% of what stays invested even if "
                    f"you keep the cash, cutting your single-sector exposure by that amount. "
                    f"Sector-shock loss in a -10% {top_sec} move drops "
                    f"by ≈${round(trim_dollar * 0.10):,.0f}."
                )
            else:
                _trim_phrase = (
                    f"to bring it back to {SECTOR_ELEVATED:.0f}% of what stays invested "
                    "(the dollar size couldn't be computed)."
                )
                _outcome_phrase = (
                    f"Bringing {top_sec} from {txt}% to {SECTOR_ELEVATED:.0f}% "
                    "cuts your single-sector exposure; the dollar size couldn't be computed."
                )
            # Other sectors with low weight — natural redeployment targets (also
            # account-basis so the redeploy figures match the top-sector number).
            under_sectors = sorted(
                [(s, w * _acct_f) for s, w in real_sector_weights.items()
                 if s != top_sec and w * _acct_f < SECTOR_ELEVATED],
                key=lambda x: x[1],
            )[:3]
            under_str = (
                "  ·  ".join(f"{s} ({w:.1f}%)" for s, w in under_sectors)
                if under_sectors else "no under-represented sectors detected"
            )
            # Structured redeploy targets (render layer scores real tickers per
            # sector via the diversification helpers). Account-basis weights match
            # the top-sector figure above.
            redeploy_sectors = [
                {"sector": s, "weight": round(w, 1)} for s, w in under_sectors
            ]
            # Conviction-ranked trim order — the concrete backing for the copy's
            # "trim the lowest-conviction names first." Ranked by composite ASCENDING;
            # names with no real composite (score_raw is None) are EXCLUDED so a
            # missing score can't masquerade as lowest conviction. Account-basis
            # weight, consistent with root_tickers.
            _trim_eligible = sorted(
                (h for h in sector_holdings[top_sec] if h["score_raw"] is not None),
                key=lambda h: h["score_raw"],
            )
            # Same-day BUY names are held back from the trim plan (see trades_df
            # docstring note) — surfaced separately in trim_excluded_recent so a
            # resulting shortfall is explained, not silent.
            trim_candidates = [
                {
                    "ticker":       h["ticker"],
                    "score":        round(float(h["score_raw"]), 0),
                    "weight":       round(h["weight"] * _acct_f, 1),
                    "pnl_pct":      round(h["pnl_pct"], 1),
                    "market_value": h["market_value"],   # for greedy trim allocation
                    "price":        h["price"],
                }
                for h in _trim_eligible
                if h["ticker"].upper() not in _bought_today
            ]
            trim_excluded_recent = [
                {
                    "ticker":       h["ticker"],
                    "score":        round(float(h["score_raw"]), 0),
                    "weight":       round(h["weight"] * _acct_f, 1),
                    "market_value": h["market_value"],
                }
                for h in _trim_eligible
                if h["ticker"].upper() in _bought_today
            ]

            # Additive (brief-consolidation C1): EVERY holding in the sector (not just
            # the top 3 / the trim-eligible), so the Act card can tell which of them
            # today's Act Today call already sells. Sorted by ticker (stable order).
            sector_members = [
                {"ticker": h["ticker"], "market_value": h["market_value"]}
                for h in sorted(sector_holdings[top_sec], key=lambda h: str(h["ticker"]))
            ]

            # Additive (sell-check 3C, U2 + L1): members with no composite score are not in
            # the conviction-ranked trim order above (`_trim_eligible` skips them), so the
            # card says so. L1 (disclosure only, no sizing change): when removing them puts
            # the sector under SECTOR_CEILING they are what takes it over the cap, and the
            # owner must not be steered into selling scored names to make room for an
            # unscored new listing. Decided here; the app never compares.
            _unscored = [
                h for h in sorted(sector_holdings[top_sec], key=lambda h: str(h["ticker"]))
                if h["score_raw"] is None
            ]
            trim_unscored = [
                {
                    "ticker":       h["ticker"],
                    "weight":       round(h["weight"] * _acct_f, 1),
                    "market_value": h["market_value"],
                }
                for h in _unscored
            ]
            trim_unscored_note = None
            if _unscored:
                _un_names = ", ".join(str(h["ticker"]) for h in _unscored)
                trim_unscored_note = (
                    f"Not ranked in the trim order (score withheld): {_un_names}."
                )
                # Same cash basis the card's own trim is sized on (SectorTrimCashDenom):
                # sell the unscored members' market value, keep the cash. `sector_value`,
                # `_gd` and `_acct_basis` are the card's own; the line shows only when
                # that sale would take a HIGH sector under the cap.
                _after = _sector_trim_size.post_sale_pct(
                    sector_value, _gd,
                    sum(_f(h["market_value"]) for h in _unscored),
                    denom_shrinks=not _acct_basis,
                )
                if _after is not None and _after < SECTOR_TRIM_TRIGGER:
                    _one = len(_unscored) == 1
                    _and_names = _join_and([str(h["ticker"]) for h in _unscored])
                    trim_unscored_note += (
                        f" If {_and_names} were sold and the cash kept, "
                        f"the sector would be at {concentration_band.pct_text(_after)}% of "
                        f"what stays invested, under the {SECTOR_TRIM_TRIGGER:.0f}% sector "
                        f"trim trigger: {_and_names} (score withheld) "
                        f"{'is' if _one else 'are'} what {'puts' if _one else 'put'} it over."
                    )

            # TrimSameDayBuyUnread: `trim_unscored_note` now also carries this line (the
            # field is already rendered on Home and Risk Analysis and copied onto the Brief
            # flag). Only when the card names trim candidates; nothing is dropped or resized.
            if trades_unread and trim_candidates:
                _unread_line = ("Today's trades couldn't be read, so a name bought today "
                                "may be listed in this trim.")
                trim_unscored_note = (
                    _unread_line if trim_unscored_note is None
                    else f"{trim_unscored_note} {_unread_line}"
                )

            recs.append({
                "priority": "HIGH",
                "type":     "sector_concentration",
                "sector_members": sector_members,
                # Additive (SecTrig 2026-11-03): the sector this rec is about, so
                # the Signals REDUCE card can defer to it without parsing `title`.
                "sector":   top_sec,
                "sector_band": band,
                "sector_pct":  top_pct,
                "title": f"{top_sec} {txt}% — Sector Trim Trigger Reached",
                "problem": (
                    f"**{txt}% of your portfolio sits in {top_sec}**, at or above the "
                    f"{SECTOR_TRIM_TRIGGER:.0f}% sector trim trigger."
                    + f" A single sector-wide shock (regulatory action, earnings cycle, "
                    f"macro regime change) hits roughly **${top_pct / 100.0 * _gd:,.0f}** of "
                    f"capital at once — diversification breaks down precisely when you need it."
                ),
                "root_cause": f"Largest {top_sec} positions: {top_names_str}.",
                "root_tickers": root_tickers,
                # Rebalance-plan payload (render layer, app.py _render_act_card):
                # trim_candidates = conviction-ranked names to trim first;
                # redeploy_sectors = under-represented targets to score buy names in.
                # trim_target_* = the headline directive's target ($/pp + denom),
                # so the render's greedy allocation adds up to the same figure.
                "trim_candidates":    trim_candidates,
                "trim_excluded_recent": trim_excluded_recent,
                # Additive (sell-check 3C U2 / L1): unscored members and their note.
                "trim_unscored":      trim_unscored,
                "trim_unscored_note": trim_unscored_note,
                "redeploy_sectors":   redeploy_sectors,
                "trim_target_pp":     trim_pp,
                "trim_target_dollar": trim_dollar,
                "trim_target_denom":  _gd,
                # Additive (SectorTrimCashDenom): S and the basis the trim was sized
                # on, so `sector_cap_cover` nets a same-day exit on the same basis.
                "sector_value":       sector_value,
                "trim_basis":         trim_basis,
                "recommendation": (
                    f"Trim {top_sec} exposure {_trim_phrase} Grow Today's room for "
                    f"{top_sec} then reopens up to {SECTOR_CEILING:.0f}%. If you redeploy, "
                    f"under-represented sectors: {under_str}. Trim the lowest-conviction "
                    f"{top_sec} names first — keep your best ideas, prune the marginal ones."
                ),
                "expected_outcome": _outcome_phrase,
                "institutional_lens": "",
            })

    # ── Single-name concentration (conviction-INDEPENDENT overweight) ──────────
    # The weak-large flag (daily_briefing) catches overweight + WEAK names
    # (score < WEAK_CONVICTION_SCORE). It misses overweight + STRONG names — a
    # high-conviction name at 23% trips no alarm today, yet the 15% single-name
    # cap is a RISK limit, not a conviction call. Fill exactly that gap (score ≥
    # WEAK_CONVICTION_SCORE so we never double-surface with weak-large). MEDIUM →
    # Portfolio Tune-up (structural/standing, not Act-Today churn).
    #
    # Trigger uses `score_raw` (None-preserving), NOT `score` (`_f()`-coerced).
    # A withheld/NaN composite (fundamentals unavailable, or an ETF with no cost
    # data) must also fire this card — the 15% ceiling is a pure RISK limit and
    # doesn't depend on conviction being measurable at all. Using the coerced
    # `score` here would read a withheld NaN as 0.0, which is BELOW
    # WEAK_CONVICTION_SCORE and would fail-open (never fire) for an oversized
    # holding mid-data-outage — exactly the fail-open this fix closes (2026-10-02
    # audit H3). The sibling weak-large card (daily_briefing.py) skips withheld
    # rows entirely via "Score Available", so a withheld oversized holding now
    # fires on exactly this one card, never both.
    for t, tr in tr_map.items():
        w = tr["weight"] * _acct_f        # account-basis (== equity when no margin)
        score = tr["score"]
        score_raw = tr["score_raw"]
        _conviction_unmeasured = score_raw is None
        if w >= SINGLE_NAME_CEILING and (score_raw is None or score_raw >= WEAK_CONVICTION_SCORE):
            excess_pp     = w - SINGLE_NAME_CEILING
            excess_dollar = round(excess_pp / 100.0 * _gd)
            # Under one share: no trade is sized (owner decision 2026-10-23).
            # Unknown / non-positive price keeps the trim wording (fail toward
            # the current behaviour).
            _px = tr["price"]
            # DeferSizeBlind: the card's own whole-share size, so a surface can compare it
            # with an Act Today sell. 0 exactly when `_trim_sized` is False; None = unknown
            # (no usable price): an unknown size never fully defers to an Act sell.
            # Floored from the UNROUNDED excess (BriefSkipSizeBlind B-C3 review): the
            # whole-dollar `excess_dollar` above is for display only; flooring it could
            # read one share short and let a smaller Act sell "cover" the card.
            _trim_shares = (int(math.floor(excess_pp / 100.0 * _gd / _px + 1e-9))
                            if (_px and _px > 0) else None)
            _trim_sized = not (_px and _px > 0 and _trim_shares == 0)
            _conviction_clause = (
                "Conviction is unmeasured (fundamentals unavailable — a data "
                "outage or an ETF with no cost data); this is still a SIZE limit."
                if _conviction_unmeasured else
                f"Conviction is fine (score {score:.0f}); this is a SIZE limit."
            )
            _conviction_root_cause = (
                "conviction unmeasured"
                if _conviction_unmeasured else
                f"score {score:.0f}"
            )
            _conviction_label = (
                "conviction unmeasured"
                if _conviction_unmeasured else
                f"score {score:.0f}"
            )
            recs.append({
                "priority": "MEDIUM",
                "type":     "single_name_concentration",
                "title":    f"{t} {w:.1f}% — Single-Name Overweight",
                "problem": (
                    f"**{t} is {w:.1f}% of your book** — above the "
                    f"{SINGLE_NAME_CEILING:.0f}% single-name ceiling. {_conviction_clause}"
                    + f" At this weight one bad "
                    f"print or downgrade on a single name can swing the whole portfolio — "
                    f"roughly **${w / 100.0 * _gd:,.0f}** rides on {t} alone."
                ),
                "root_cause": f"{t} weight {w:.1f}% ({_conviction_root_cause} — a size issue, not a quality one).",
                "root_tickers": [{
                    "ticker":       t,
                    "value":        round(w, 1),
                    "weight":       w,
                    "market_value": tr["market_value"],
                    "label":        f"{w:.1f}% weight  ·  {_conviction_label}",
                }],
                "trim_sized": _trim_sized,
                "trim_shares": _trim_shares,
                # A4 C3a-i (TuneupSellNotDecided): the card sells nothing. 🏠 Act Today owns the one
                # single-name sale (`concentration_trim`), so the sale text is blank at the source
                # and the 🔧 Tune-up / 🔗 Risk Analysis card states its decision from
                # `single_name_decision`. `trim_sized` / `trim_shares` stay for the readers that
                # still use them (`excess_dollar` / `excess_pp` are no longer rendered).
                "recommendation": "",
                "expected_outcome": "",
                "institutional_lens": "",
            })

    return recs


def filter_full(full_recs):
    """The concentration recs of a full advisor list, in the advisor's own order. None
    when `full_recs` is None (the advisor could not run: never a silent `[]`).
    Guaranteed identical to `build(...)` for the same book, because the advisor's list
    is `build`'s output extended in the same position."""
    if full_recs is None:
        return None
    return [r for r in full_recs if r.get("type") in CONCENTRATION_TYPES]


_TUNEUP_METRICS = "beta, Sharpe, volatility, drawdown and tail-risk Tune-up checks"
_TUNEUP_SIZE_LIMITS = "The sector and single-name size limits are still checked."


def coverage_reason(note) -> str | None:
    """The reason in a `risk_window.coverage_note` for an unmeasured book, without its opener.

    `coverage_note` opens "Portfolio risk can't be measured:" or "Portfolio risk can't be
    measured yet:" and then gives the reason; a sentence that already says "can't be
    measured" must not be pasted behind a lead-in that says it too (RaPlanNoteDoubleColon).
    Returns the text after the opener and its colon, stripped; None when `note` isn't a
    str, doesn't start with the opener (the malformed-dict generic note), or has nothing
    after it. Never raises.
    """
    if not isinstance(note, str):
        return None
    for opener in (_UNMEASURED_NOTE_OPENS + " yet:", _UNMEASURED_NOTE_OPENS + ":"):
        if note.startswith(opener):
            return note[len(opener):].strip() or None
    return None


def tuneup_note(risk_recs, conc_recs, risk_coverage, has_holdings) -> str | None:
    """The one-line "Tune-up checks are off" disclosure for Portfolio Tune-up, or None.

    None when the full advisor list exists (`risk_recs` not None, `[]` included: the
    cron's path), or when there are no holdings. Otherwise, the risk metrics did not run:

      - concentration list also None: neither half could be computed;
      - `risk_coverage["state"] == "unmeasured"`: the book can't be measured (a young
        holding above the unmeasured cap), worded with `risk_window.coverage_note`;
      - anything else: the metrics build failed or never ran.

    Plain text; the size-limit cards are still produced from `conc_recs` in the last two.
    """
    if risk_recs is not None or not has_holdings:
        return None
    if conc_recs is None:
        return ("🔧 Portfolio Tune-up couldn't run: neither the risk metrics nor the size "
                "limits could be computed in this build.")
    if isinstance(risk_coverage, dict) and risk_coverage.get("state") == _STATE_UNMEASURED:
        try:
            note = risk_window.coverage_note(risk_coverage)
        except Exception:
            note = None
        reason = coverage_reason(note)
        if reason is not None:
            return (f"🔧 The {_TUNEUP_METRICS} are off because portfolio risk can't be "
                    f"measured: {reason} {_TUNEUP_SIZE_LIMITS}")
        return (f"🔧 The {_TUNEUP_METRICS} are off: portfolio risk can't be measured right "
                f"now. {_TUNEUP_SIZE_LIMITS}")
    return (f"🔧 The {_TUNEUP_METRICS} couldn't run: the portfolio risk metrics couldn't be "
            f"computed in this build. {_TUNEUP_SIZE_LIMITS}")


def beta_unmeasured_note(port_risk, has_holdings) -> str | None:
    """The Tune-up disclosure for a risk build whose portfolio beta couldn't be measured.

    A present but short S&P 500 frame (fewer than `BETA_MIN_RETURNS` joined returns) or a
    zero market variance makes the risk build return a full metrics dict with `beta: None`;
    `risk_advisor` then drops the beta Tune-up card and the HIGH beta alert with no word.
    A str only when there are holdings and `port_risk` is a dict whose beta is None (or
    NaN, or missing); None otherwise, including `port_risk` None, a case `tuneup_note`
    already covers. A Tune-up disclosure, not a sell-check notice. Never raises.
    """
    try:
        if not has_holdings or not isinstance(port_risk, dict):
            return None
        if _beta_ok(port_risk.get("beta")) is not None:
            return None
    except Exception:
        return None
    return ("🔧 The portfolio beta check didn't run: portfolio beta couldn't be measured "
            "from the S&P 500 history in this build, so the beta card and the high-beta "
            "alert are missing. The other Tune-up checks ran.")


def tuneup_count_text(n_cards, note) -> str:
    """The Tune-up count line of Home's "Today's Actions" card (no icon, plain text).

    "N Portfolio Tune-up", with "(some checks off)" appended when `note` (the Brief's
    `tuneup_unchecked_note`) is a non-empty string: a count of 0 beside checks that did
    not run must never read as an all-clear (sell-check 3C, C2b).
    """
    base = f"{n_cards} Portfolio Tune-up"
    if isinstance(note, str) and note:
        return f"{base} (some checks off)"
    return base

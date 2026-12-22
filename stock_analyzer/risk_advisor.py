"""
Institutional-style Risk Advisor.

Reads 7 portfolio-level risk metrics plus per-stock risk data and produces
ranked, evidence-backed action recommendations — each with a problem
statement, root-cause tickers, a specific actionable step, a quantified
expected outcome, and a Institutional Lens teaching moment.
"""

import math

import pandas as pd

from stock_analyzer import trim_sizing as _trim_sizing
from stock_analyzer import beta_trim_size as _beta_trim_size
from stock_analyzer import concentration_recs as _concentration_recs
from stock_analyzer.constants import (
    BETA_TRIM_MAX_FRACTION,
    DRAWDOWN_CONTRIB_MAX,
    PORTFOLIO_BETA_CEILING,
    PORTFOLIO_BETA_ELEVATED,
    PORTFOLIO_BETA_TARGET,
    PORTFOLIO_DRAWDOWN_ACTION_MAX,
    PORTFOLIO_DRAWDOWN_HIGH_MAX,
    PORTFOLIO_DRAWDOWN_OK_MIN,
    PORTFOLIO_VOL_HIGH_PCT,
    PORTFOLIO_VOL_MEDIUM_PCT,
    SHARPE_DRAG_MIN_WEIGHT_PCT,
    SHARPE_DRAG_RELATIVE_MAX,
    SHARPE_HIGH_RISK_MAX,
    SHARPE_MEDIUM_RISK_MAX,
    SHARPE_STRONG_MIN,
    TAIL_RATIO_ACTION_MIN,
    TAIL_RATIO_HIGH_MIN,
)


def _f(val, default=0.0):
    """Safe float conversion — returns default for None / NaN."""
    if val is None:
        return default
    try:
        f = float(val)
        return default if (f != f) else f
    except (TypeError, ValueError):
        return default


def _beta_ok(val):
    """Return the beta float or None — never coerce None to 0."""
    if val is None:
        return None
    try:
        f = float(val)
        return None if (f != f) else f
    except (TypeError, ValueError):
        return None


def capped_beta_reads_just_above_target(
    current_beta, book_fraction, position_beta, shown_beta, target,
) -> bool:
    """True when a CAPPED trim's headline beta must read "just above the target".

    The capped sale does not reach the target, but its new beta is rounded to 2 decimals:
    a true 1.3025 shows as "1.30", which reads as reaching a 1.3 target. This is True when
    the rounded `shown_beta` is at or below `target` while the unrounded figure
    (`(B - f*b) / (1 - f)`, the beta_repair.expected_beta_after_trim formula before its
    rounding) is still above it. False for any missing / out-of-range input."""
    try:
        f, b, pb = float(book_fraction), float(current_beta), float(position_beta)
        shown, t = float(shown_beta), float(target)
    except (TypeError, ValueError):
        return False
    if not all(math.isfinite(v) for v in (f, b, pb, shown, t)) or f < 0 or f > 0.999:
        return False
    return shown <= t < (b - f * pb) / (1 - f)


def sell_pct_label(fraction) -> str:
    """The share of the position a to-target trim sells, for text: "≈N%", or "<1%" when a
    non-zero sale rounds to 0 (never "≈0%")."""
    pct = round(float(fraction) * 100)
    return "<1%" if pct < 1 and float(fraction) > 0 else f"≈{pct}%"


def trim_target_tickers(rec) -> list[str]:
    """The tickers a Tune-up risk rec names as trim targets, upper-cased, in order: its
    `root_tickers` (the attribution top 3 by b*w) and, for the beta card, the name the card
    actually sells (`beta_levers.trim.ticker`, R4 C1: it can rank 4th or lower), so every
    add-blocking set (Grow Today G-01, the Rebalancer) covers the sold name. Tolerant of a
    missing or malformed rec / `beta_levers` / `trim`: returns what it can read, never raises."""
    out: list[str] = []
    if not isinstance(rec, dict):
        return out
    rts = rec.get("root_tickers")
    for rt in (rts if isinstance(rts, (list, tuple)) else []):
        tk = rt.get("ticker") if isinstance(rt, dict) else None
        if isinstance(tk, str) and tk.strip() and tk.strip().upper() not in out:
            out.append(tk.strip().upper())
    if rec.get("type") == "beta":
        bl = rec.get("beta_levers")
        trim = bl.get("trim") if isinstance(bl, dict) else None
        tk = trim.get("ticker") if isinstance(trim, dict) else None
        if isinstance(tk, str) and tk.strip() and tk.strip().upper() not in out:
            out.append(tk.strip().upper())
    return out


def build_risk_advisor_recommendations(
    port_df: pd.DataFrame,
    held_data: dict,
    port_risk: dict,
    h_rets: dict,
    portfolio_value: float,
    gate_denom: float | None = None,
    trades_df: pd.DataFrame | None = None,
    *,
    trades_unread: bool = False,
) -> list[dict] | None:
    """
    Returns a ranked list of recommendation dicts, or None if risk/portfolio
    data isn't available to compute one (offline sentinel — house contract:
    a producer fails to None, never a silently-cached-as-healthy []). A
    healthy portfolio that was actually checked always gets at least one
    ok_* card, so an empty list should not occur in practice; None is
    reserved for the two genuine failure paths below.

    Each dict has:

      priority        : "HIGH" | "MEDIUM" | "OK"
      type            : "beta" | "sharpe" | "volatility" | "drawdown" | "tail_risk" | "ok_*"
      title           : short headline
      problem         : plain-English problem statement with $ impact
      root_cause      : which tickers are driving it (text)
      root_tickers    : [{"ticker", "value", "weight", "label"}]
      recommendation  : the beta card's sized trim, the concentration cards' action text, and
                        the OK cards' one-line "No ... action required."; "" on the sharpe /
                        volatility / drawdown / tail_risk cards (A4 C2, F-363: those state one
                        decision, risk_card_decision's, not advice text)
      expected_outcome: quantified result of the beta / concentration recommendation; "" on the
                        sharpe / volatility / drawdown / tail_risk cards
      institutional_lens    : the beta and concentration cards' teaching note; "" on the
                        sharpe / volatility / drawdown / tail_risk and ok_* metric cards

    trades_df : optional trade log (st.session_state.trades_df shape). When
      supplied, a ticker with a same-day BUY is excluded from the sector
      concentration rec's `trim_candidates` — the whiplash of Grow Today
      recommending a buy and, hours later on the same brief, the trim plan
      naming that exact position for a full exit. Excluded names surface in
      `trim_excluded_recent` instead of vanishing silently; they reappear as
      normal trim candidates once the buy is no longer same-day.

    trades_unread : True when the trade journal couldn't be read (so `trades_df` carries no
      same-day BUY by default, not because there was none). The beta rec's recommendation
      and the sector rec's `trim_unscored_note` then say a trimmed name may have been
      bought today. Disclosure only: no trim is suppressed or resized.
    """
    if not port_risk or port_df.empty:
        return None

    recs: list[dict] = []

    # Same-day BUY tickers — see trades_df docstring note above. The predicate lives in
    # concentration_recs (shared with the sector rec's trim_candidates exclusion).
    _bought_today = _concentration_recs.bought_today_tickers(trades_df)

    # Use None-preserving coercion for every metric that gates a recommendation.
    # Coercing missing data to 0.0 produces confidently-wrong HIGH-priority
    # panels (e.g. "Sharpe 0.00 — Risk Taken Is Not Being Rewarded" when the
    # cache is cold). Each downstream branch now gates on `is not None`.
    port_risk = port_risk or {}  # caller may publish None on a producer failure
    beta    = _beta_ok(port_risk.get("beta"))
    ann_vol = _beta_ok(port_risk.get("ann_volatility"))
    sharpe  = _beta_ok(port_risk.get("sharpe"))
    sortino = _beta_ok(port_risk.get("sortino"))
    var_pct  = _beta_ok(port_risk.get("var_95_pct"))    # negative %
    cvar_pct = _beta_ok(port_risk.get("cvar_95_pct"))   # negative %
    max_dd   = _beta_ok(port_risk.get("max_drawdown"))  # negative %

    # Don't fabricate a $50k portfolio when the real value is missing —
    # every "saving ~$X in a 10% correction" number would otherwise be
    # plausible-shaped but unrelated to the user's actual capital. Bail
    # with the offline sentinel so the caller renders a "portfolio value
    # missing" banner instead of confident wrong-data numbers.
    if portfolio_value is None or portfolio_value <= 0:
        return None
    pv = portfolio_value

    # ── Per-ticker risk lookup ────────────────────────────────────────────────
    tr_map: dict[str, dict] = {}
    for _, row in port_df.iterrows():
        t  = row["Ticker"]
        rm = (held_data.get(t) or {}).get("risk_metrics") or {}
        tr_map[t] = {
            "beta":         _beta_ok(rm.get("beta")),
            "sharpe":       _f(rm.get("sharpe")),
            # True only for a real finite reading: `_f` above turns an unread (None / NaN) per-name
            # Sharpe / drawdown into 0.0, which must never read as a measured value (a Sharpe
            # drag, a drawdown contributor, or an all-clear root_cause).
            "sharpe_read":  _beta_ok(rm.get("sharpe")) is not None,
            "sortino":      _f(rm.get("sortino")),
            "max_drawdown": _f(rm.get("max_drawdown")),
            "dd_read":      _beta_ok(rm.get("max_drawdown")) is not None,
            "var_95":       _f(rm.get("var_95")),
            "weight":       _f(row.get("Weight (%)")),
            "market_value": _f(row.get("Market Value")),
            "price":        _f(row.get("Price")),
            # Held share count for whole-share trim sizing (fractional-aware), the
            # same reader the Brief's trims use (trim_sizing.exact_shares).
            "shares":       _trim_sizing.exact_shares(row),
            "pnl_pct":      _f(row.get("P&L (%)")),
            "score":        _f(row.get("Score")),
            # None-preserving composite (never coerced to 0.0) — a priced name
            # with a missing score must NOT masquerade as "lowest conviction" in
            # the trim ranking below. `_beta_ok` is a generic None-safe float.
            "score_raw":    _beta_ok(row.get("Score")),
            "signal":       str(row.get("Signal", "")),
            "ret_6mo":      _f(h_rets.get(t)),
            "sector":       str(row.get("Sector", "Other")),
        }

    # ── 1. BETA ───────────────────────────────────────────────────────────────
    if beta is not None:
        if beta > PORTFOLIO_BETA_CEILING:
            beta_priority = "HIGH"
        elif beta > PORTFOLIO_BETA_ELEVATED:
            beta_priority = "MEDIUM"
        else:
            beta_priority = "OK"

        if beta_priority in ("HIGH", "MEDIUM"):
            contribs = []
            for t, tr in tr_map.items():
                b = tr["beta"]
                w = tr["weight"]
                if b is not None and b > 0 and w > 0:
                    contribs.append({
                        "ticker":       t,
                        "value":        round(b, 2),
                        "weight":       w,
                        "market_value": tr["market_value"],
                        "label":        f"β {b:.2f}  ·  {w:.1f}% of portfolio",
                        "_contrib":     b * w / 100,
                    })
            contribs.sort(key=lambda x: -x["_contrib"])
            top_beta = contribs[:3]

            target  = PORTFOLIO_BETA_ELEVATED
            excess  = beta - target
            loss_10 = excess * pv * 0.10
            loss_20 = excess * pv * 0.20
            top_names = "  ·  ".join(
                f"**{x['ticker']}** (β {x['value']:.2f})"
                for x in top_beta
            ) if top_beta else "your highest-weight positions"

            # Same-day BUY exclusion (mirrors the sector-concentration rec's
            # trim_candidates/trim_excluded_recent pattern above — see the
            # trades_df docstring note at the top of this function). The beta
            # rec's own trim candidate is a SINGLE top contributor, not a
            # ranked list, so this walks past a same-day-bought contributor
            # to the next one instead of filtering a list; a name skipped
            # here is surfaced in beta_trim_excluded_recent, not silently
            # dropped, so a resulting "no trim today" is explained on-screen.
            # R4 C1 (owner Q1 (a), 2026-12-06): the pick considers the WHOLE contributor
            # list and takes a name only when its own beta is strictly above the
            # book's (unrounded both sides): trimming a name at or below the book
            # beta would not lower it (a lower-beta name leaves the rest of the
            # book weighted higher). A name that is at or below the book is skipped
            # without being listed; a bought-today name is listed only when it would
            # otherwise have been picked. `top_beta` stays the attribution top 3.
            # B2 C2 (BetaTrimNearBookNoop, owner option (b) 2026-12-09): the names above the
            # book rank by weight x (beta - book beta), not beta x weight, so a large name
            # barely above the book no longer beats a small, much higher-beta one; the pick is
            # `beta_trim_size.pick`, shared with the rec_events row.
            _pick = _beta_trim_size.pick(
                [{**_c, "beta": tr_map[_c["ticker"]]["beta"]} for _c in contribs],
                beta, _bought_today)
            trim_row = (None if _pick["row"] is None else
                        {_c["ticker"]: _c for _c in contribs}[_pick["row"]["ticker"]])
            trim_ticker = trim_row["ticker"] if trim_row is not None else None
            beta_trim_excluded_recent = _pick["excluded_recent"]
            _n_below_book = _pick["n_at_or_below_book"]

            # Size the card's trim of the picked contributor: the smaller
            # of BETA_TRIM_MAX_FRACTION of the position and the amount that reaches the target
            # (BetaTrimOvershoot 2026-12-04), and the exact new portfolio beta after it:
            # new_beta = (beta - w_i × b_i × f) / (1 - w_i × f)
            # where w_i is weight as fraction and f is the sell fraction. All of it (the
            # arithmetic in beta_repair.expected_beta_after_trim, the >0.999 guard, the 0.3
            # floor, the to-target clamp) is beta_trim_size.size (R6 C3). The sizing runs here,
            # before the no-trim text, so a trim whose shown drop is 0.00 can be dropped (B2 C2).
            _sz = None
            _noop_ticker = None
            if trim_row is not None:
                _sz = _beta_trim_size.size(
                    beta, pv, target, tr_map[trim_ticker]["beta"], trim_row["market_value"],
                    trim_row["weight"], tr_map[trim_ticker]["price"],
                    tr_map[trim_ticker].get("shares"), BETA_TRIM_MAX_FRACTION,
                )
                if _beta_trim_size.shows_no_change(beta, _sz["new_beta"]):
                    # "1.38 -> 1.38" changes nothing: no trim, said so (display precision)
                    _noop_ticker = trim_ticker
                    trim_row = None
                    trim_ticker = None
                    _sz = None

            # R4 C1: why there is no name to sell (only read when trim_row is None).
            # Every name above the book's beta was bought today -> the original line;
            # some were and the rest sit at or below it -> both reasons; none is above
            # the book's beta -> the "no name lowers it" line; no beta data at all -> "".
            # B2 C2: the pick's own sale would change nothing at 2 dp -> the no-change line.
            # W1 C2 (BetaTrimBoughtTodayWording): when a higher-ranked name was skipped because
            # it was bought today, the pick is the largest excess beta only AMONG the names not
            # bought today, and both lines below say so.
            _skipped_nm = ", ".join(f"**{_x['ticker']}**" for _x in beta_trim_excluded_recent)
            _skip_plural = len(beta_trim_excluded_recent) > 1
            _excess_scope = ("by weight among names not bought today"
                             if beta_trim_excluded_recent else "by weight")
            if _noop_ticker is not None:
                _no_trim_text = (
                    f"Trimming **{_noop_ticker}** (the largest excess beta {_excess_scope}) moves "
                    "portfolio beta by less than 0.01, so no trim is suggested. "
                ) + (
                    f"{_skipped_nm} {'rank higher on that measure but were' if _skip_plural else 'ranks higher on that measure but was'} "
                    f"bought today — giving {'them' if _skip_plural else 'it'} a day to settle "
                    "before suggesting a trim; check back tomorrow. "
                    if beta_trim_excluded_recent else ""
                )
            elif beta_trim_excluded_recent and _n_below_book == 0:
                _no_trim_text = (
                    "Your highest-beta contributors were all bought today — "
                    "giving them a day to settle before suggesting a trim; "
                    "check back tomorrow. "
                )
            elif beta_trim_excluded_recent:
                _no_trim_text = (
                    f"All holdings with a measured beta above your portfolio's beta "
                    f"({beta:.2f}) were bought today — giving them a day to settle "
                    "before suggesting a trim; check back tomorrow. The rest sit at "
                    "or below it, so trimming them wouldn't lower it. "
                )
            elif contribs:
                _no_trim_text = (
                    f"No holding with a measured beta is above your portfolio's beta "
                    f"({beta:.2f}), so trimming any single one wouldn't lower it. "
                )
            else:
                _no_trim_text = ""

            if trim_row is not None:
                _tb   = trim_row["value"]                       # position beta (rounded: labels)
                _tb_raw = tr_map[trim_ticker]["beta"]           # unrounded: all the math below
                _cap_f = BETA_TRIM_MAX_FRACTION                 # most of the position the card sells

                # R6 C3 (RecEventsBetaTrimFraction): the sizing -- the target-reaching amount,
                # the BetaTrimOvershoot to-target / capped choice on whole shares, the new beta
                # (0.3 floor, >0.999 guard, to-target clamp) -- lives in beta_trim_size, shared
                # with the rec_events beta_trim history row (`_sz`, computed above with the pick).
                # This card only words it.
                _full_trim_dollar = _sz["full_trim_dollar"]
                _full_trim_within_position = _sz["full_trim_within_position"]
                _full_trim_pct = _sz["full_trim_pct"]
                _beta_px     = _sz["price"]
                _beta_sh     = _sz["shares"]
                _mv          = trim_row["market_value"]
                _to_target   = _sz["to_target"]
                _sold_dollars = _sz["sold_dollars"]      # whole-share dollars (None = by weight)
                _tf          = _sz["tf"]
                _beta_trim_shares = _sz["trim_shares"]
                _n_target    = _sz["n_target"]
                _book_frac   = _sz["book_frac"]
                _new_beta    = _sz["new_beta"]
                _beta_drop   = _sz["beta_drop"]
                _trim_dollar = _sz["trim_dollar"]
                _sell_label  = sell_pct_label(_tf)
                # capped and priced on whole shares: the label is the fraction actually sold
                # and names the shares, like the to-target form; capped with no usable price
                # (or sub-share) keeps the flat "N%" of the cap constant
                _priced_capped = (not _to_target) and _sold_dollars is not None
                _capped_label = sell_pct_label(_tf) if _priced_capped else f"{round(_cap_f * 100)}%"
                # W1 C2 (SubShareBetaTrimOvershoot): a capped trim that names 0 whole shares
                # (the position is a share or less, so the cap is under one whole share) says so
                _capped_paren = (f"({_beta_trim_shares} sh, ≈${_trim_dollar:,.0f})" if _priced_capped
                                 else f"(≈${_trim_dollar:,.0f}, under one whole share)"
                                 if (not _to_target and _beta_trim_shares == 0)
                                 else f"(≈${_trim_dollar:,.0f})")
                # a capped trim whose rounded beta reads at/below the target while the true
                # one is still above it must say "just above", never show a reached target
                _just_above  = (not _to_target) and capped_beta_reads_just_above_target(
                    beta, _book_frac, _tb_raw, _new_beta, target)
                _beta_after_txt = (f"just above {target:.1f}" if _just_above
                                   else f"{_new_beta:.2f}")
                # a capped trim whose shown beta is already at or below the target (a sub-share
                # position is sized by weight, so the cap can overshoot it) has nothing further
                # to trim: no "Trimming further ... would reach the target" line
                _shown_at_target = (not _to_target) and not _just_above and _new_beta <= target
                # the "Trimming further" total, in the whole shares that reach the target
                # R4 C1 (#9): whole shares round UP, so the count can exceed what is held
                # (10.4 sh needing 10.3 -> 11): then quote the whole position, never more.
                if _n_target is not None and (
                        _n_target > _beta_sh + 1e-9 if _beta_sh > 0
                        else _n_target * _beta_px > _mv + 1e-9):
                    _further_txt = (
                        f"all {_trim_sizing.fmt_shares(_beta_sh)} sh (≈${_mv:,.0f}, "
                        "100% of the position)" if _beta_sh > 0 else
                        f"the whole position (≈${_mv:,.0f}, 100% of the position)")
                elif _n_target is not None:
                    _further_pct = (round(_n_target / _beta_sh * 100) if _beta_sh > 0
                                    else round(_n_target * _beta_px / _mv * 100))
                    _further_txt = (f"{_n_target} sh (≈${_n_target * _beta_px:,.0f}, "
                                    f"≈{_further_pct}% of the position)")
                elif _full_trim_pct is not None:
                    _further_txt = f"≈${_full_trim_dollar:,.0f} (≈{_full_trim_pct:.0f}% of the position)"
                else:
                    _further_txt = ""
                _saved_10    = round(_beta_drop * pv * 0.10)
                _saved_20    = round(_beta_drop * pv * 0.20)

                # Structured payload for the render layer's leverage-side-
                # effect disclosure (beta_repair.leverage_side_effect) — the
                # recommendation/expected_outcome strings above are for
                # display; this is for a caller (app.py's Risk Analysis
                # render) that needs the RAW numbers, not a parsed sentence.
                _beta_levers_trim = {
                    "ticker":            trim_ticker,
                    "position_beta":     _tb,
                    "trim_dollars":      _trim_dollar,
                    "new_beta_after":    _new_beta,
                    "sell_fraction":     _tf,
                    "reaches_target":    _to_target,
                    "market_value":      trim_row["market_value"],
                    "dollars_to_target": _full_trim_dollar,
                    "within_position":   _full_trim_within_position,
                }
            else:
                _new_beta = round(beta * 0.85, 2)
                _beta_drop = round(beta - _new_beta, 2)
                _trim_dollar = _saved_10 = _saved_20 = 0
                _sell_label = ""
                _capped_label = ""
                _capped_paren = ""
                _to_target = False
                _just_above = False
                _shown_at_target = False
                _beta_after_txt = ""
                _further_txt = ""
                _beta_trim_shares = None
                _full_trim_dollar = None
                _full_trim_within_position = False
                _full_trim_pct = None
                # No honest trim candidate today (no beta data at all, every name
                # above the book's beta was bought today, or no name is above the
                # book's beta) — None, not a
                # fabricated dict, so the render layer's leverage disclosure
                # is skipped rather than computed on absent data.
                _beta_levers_trim = None

            recs.append({
                "priority": beta_priority,
                "type":     "beta",
                "title":    f"Portfolio Beta {beta:.2f} — Amplifying Market Risk",
                "problem": (
                    f"Your portfolio moves **{beta:.2f}× the S&P 500**. In a 10% market correction "
                    f"you'd lose approximately **${beta * pv * 0.10:,.0f}** versus "
                    f"**${pv * 0.10:,.0f}** for a market-weight index fund — "
                    f"**${loss_10:,.0f} of unnecessary extra loss** for the same market event. "
                    f"In a 20% bear-market correction that gap widens to **${loss_20:,.0f}**."
                ),
                "root_cause": (
                    f"Highest weighted-beta contributors: {top_names}. "
                    "High-beta names dominate the book, amplifying both rallies and corrections."
                ) + (
                    # B2 C2: the sold name is picked by weight x (beta - book beta), so it can sit
                    # outside the attribution top 3 above: say which name and why.
                    f" The trim falls on **{trim_ticker}** (β {trim_row['value']:.2f} · "
                    f"{trim_row['weight']:.1f}% of portfolio), outside that top three, because it "
                    "has the largest weight × (its beta − your portfolio's beta) among "
                    + ("names not bought today that sit above your portfolio's beta."
                       if beta_trim_excluded_recent else
                       "holdings above your portfolio's beta.")
                    if (trim_row is not None
                        and trim_ticker not in [_x["ticker"] for _x in top_beta]) else ""
                ),
                "root_tickers": top_beta,
                "beta_trim_excluded_recent": beta_trim_excluded_recent,
                # Whole shares of the trim named in `recommendation` (to the target, capped at
                # BETA_TRIM_MAX_FRACTION; None = unknown).
                "trim_shares": _beta_trim_shares,
                # Structured lever data for the render layer's leverage-side-
                # effect disclosure (beta_repair.leverage_side_effect). "trim"
                # is None when there's no honest trim candidate today (no
                # beta data, every name above the book's beta was bought today, or no
                # name is above the book's beta).
                "beta_levers": {
                    "target": target,
                    "trim":   _beta_levers_trim,
                },
                "recommendation": (
                    (
                        f"Sell {_sell_label} of **{trim_ticker}** "
                        f"({_beta_trim_shares} sh, " if _beta_trim_shares is not None else
                        f"Sell {_sell_label} of **{trim_ticker}** ("
                    ) + (
                        f"≈${_trim_dollar:,.0f}): "
                        f"portfolio beta drops **{beta:.2f} → {_new_beta:.2f}**, "
                        f"reaching the {target:.1f} target "
                        f"(saving ≈${_saved_10:,.0f} in a 10% correction). "
                    ) if (trim_ticker and _to_target) else (
                        f"Sell {_capped_label} of **{trim_ticker}** "
                        f"{_capped_paren}: "
                        f"portfolio beta drops **{beta:.2f} → {_beta_after_txt}** "
                        f"(saving ≈${_saved_10:,.0f} in a 10% correction). "
                    ) if trim_ticker else _no_trim_text
                ) + (
                    # TrimSameDayBuyUnread: the same-day-buy exclusion above ran on an
                    # unread journal, so the named trim may be a name bought today.
                    "Today's trades couldn't be read, so this may be a name bought today. "
                    if (trades_unread and trim_ticker) else ""
                ) + (
                    (
                        f"Trimming further into **{trim_ticker}** — selling "
                        f"{_further_txt} in total — would reach the full {target:.1f} "
                        "target on its own. "
                        if (trim_ticker and not _to_target and _full_trim_dollar is not None
                            and _full_trim_within_position and not _shown_at_target) else
                        ""
                        if (trim_ticker and not _to_target and _full_trim_dollar is not None
                            and _full_trim_within_position) else
                        f"Reaching the full {target:.1f} target needs more than "
                        f"{trim_ticker} alone can supply — a second high-beta "
                        "position would need trimming too. "
                        if (trim_ticker and not _to_target and _full_trim_dollar is not None)
                        else ""
                    )
                ) + (
                    # R4 C1: with no name at all to sell (none above the book's beta, or no
                    # beta data), "more capital than a trim needs" contradicts the line
                    # above: the add IS the lever. Bought-today / mixed keep the original
                    # (a trim exists tomorrow).
                    "A cash-funded add of a lower-beta name is the lever that lowers it: "
                    "it dilutes the book rather than removing a source."
                    if ((trim_ticker is None and not beta_trim_excluded_recent)
                        or _noop_ticker is not None) else
                    "A cash-funded add of a defensive name reaches the same target "
                    "only with substantially more new capital than a trim needs, "
                    "since it dilutes the book rather than removing the source of "
                    "the excess beta directly."
                ),
                "expected_outcome": (
                    (
                        f"Trimming {_sell_label} of **{trim_ticker}** reduces portfolio beta "
                        f"from {beta:.2f} to **{_new_beta:.2f}** (the {target:.1f} target) — "
                        f"saving ≈${_saved_10:,.0f} in a 10% correction and ≈${_saved_20:,.0f} "
                        f"in a 20% bear market. "
                    ) if (trim_ticker and _to_target) else (
                        f"Trimming {_capped_label} of **{trim_ticker}** "
                        f"reduces portfolio beta "
                        f"from {beta:.2f} to **{_beta_after_txt}** — "
                        f"saving ≈${_saved_10:,.0f} in a 10% correction and ≈${_saved_20:,.0f} "
                        f"in a 20% bear market. "
                    ) if trim_ticker else ""
                ) + (
                    f"Full reduction to target {target:.1f} eliminates "
                    f"≈${loss_10:,.0f} / ≈${loss_20:,.0f} of extra loss in 10% / 20% corrections."
                ),
                "institutional_lens": (
                    f"Institutional risk teams impose a hard Beta ceiling of {PORTFOLIO_BETA_CEILING:.1f} for managed equity accounts, "
                    f"dropping to {PORTFOLIO_BETA_ELEVATED:.1f} during 'risk-off' macro regimes. Above {PORTFOLIO_BETA_CEILING:.1f}, the asymmetry turns against you: "
                    "high-beta stocks fall faster during corrections than they rise during rallies on a "
                    "risk-adjusted basis. The PM's job is not to eliminate beta — it's to ensure you are "
                    "being paid for it through a Sharpe Ratio that compensates for the extra volatility."
                ),
            })
        else:
            recs.append({
                "priority": "OK",
                "type":     "ok_beta",
                "title":    f"Beta {beta:.2f} — Market Sensitivity Well Managed",
                "problem": "", "root_cause": "", "root_tickers": [],
                "beta_trim_excluded_recent": [],
                "beta_levers": {"target": None, "trim": None},
                "recommendation": "No beta action required.",
                "expected_outcome": "",
                "institutional_lens": "",
            })

    # ── 2. SHARPE / RISK-ADJUSTED RETURN ─────────────────────────────────────
    if sharpe is not None and sharpe < SHARPE_MEDIUM_RISK_MAX:
        sh_priority = "HIGH" if sharpe < SHARPE_HIGH_RISK_MAX else "MEDIUM"

        drags = []
        for t, tr in tr_map.items():
            ts = tr["sharpe"]
            w  = tr["weight"]
            if (tr["sharpe_read"] and ts < sharpe * SHARPE_DRAG_RELATIVE_MAX
                    and w >= SHARPE_DRAG_MIN_WEIGHT_PCT):
                drags.append({
                    "ticker": t,
                    "value":  round(ts, 2),
                    "weight": w,
                    "label": (
                        f"Sharpe {ts:.2f}  ·  {w:.1f}% weight  ·  "
                        f"{tr['ret_6mo']:+.1f}% 6mo return"
                    ),
                    "_drag": (sharpe - ts) * w / 100,
                })
        drags.sort(key=lambda x: x["value"])
        top_drags = drags[:2]

        drag_names = "  ·  ".join(
            f"**{x['ticker']}** (Sharpe {x['value']:.2f})"
            for x in top_drags
        )
        # Names at or above the drag weight floor whose own Sharpe could not be read: said on the
        # card, so a partial (or empty) drag list is never read as a complete check.
        _sh_unread = ", ".join(sorted(
            t for t, tr in tr_map.items()
            if not tr["sharpe_read"] and tr["weight"] >= SHARPE_DRAG_MIN_WEIGHT_PCT))
        _sh_unread_txt = f" {_sh_unread} couldn't be measured." if _sh_unread else ""

        recs.append({
            "priority": sh_priority,
            "type":     "sharpe",
            "title":    f"Sharpe {sharpe:.2f} — Risk Taken Is Not Being Rewarded",
            "problem": (
                f"A Sharpe of **{sharpe:.2f}** means you earn **{sharpe:.2f} units of return "
                f"per unit of risk**. Your portfolio's annualised volatility is "
                f"{f'{ann_vol:.0f}%' if ann_vol is not None else 'unavailable'}."
            ),
            "root_cause": (
                (
                    f"Primary Sharpe drag: {drag_names}. "
                    f"Each has a Sharpe below {SHARPE_DRAG_RELATIVE_MAX:g}× the portfolio's "
                    f"at {SHARPE_DRAG_MIN_WEIGHT_PCT:.0f}% weight or more."
                    + _sh_unread_txt
                ) if top_drags else (
                    f"No measured holding of at least {SHARPE_DRAG_MIN_WEIGHT_PCT:.0f}% weight has a "
                    f"Sharpe below {SHARPE_DRAG_RELATIVE_MAX:g}× the portfolio's;{_sh_unread_txt}"
                    if _sh_unread else
                    f"No holding of at least {SHARPE_DRAG_MIN_WEIGHT_PCT:.0f}% weight has a Sharpe "
                    f"below {SHARPE_DRAG_RELATIVE_MAX:g}× the portfolio's."
                )
            ),
            "root_tickers": top_drags,
            # A4 C2: the decision is risk_card_decision's (stated on the card); no advice text here.
            "recommendation": "",
            "expected_outcome": "",
            "institutional_lens": "",
        })
    elif sharpe is not None and sharpe >= SHARPE_STRONG_MIN:
        recs.append({
            "priority": "OK",
            "type":     "ok_sharpe",
            "title":    f"Sharpe {sharpe:.2f} — Strong Risk-Adjusted Returns",
            "problem": "", "root_cause": "", "root_tickers": [],
            "recommendation": "No Sharpe action required.",
            "expected_outcome": "",
            "institutional_lens": "",
        })

    # ── 3. PORTFOLIO VOLATILITY ───────────────────────────────────────────────
    if ann_vol is None:
        vol_priority = None
    elif ann_vol > PORTFOLIO_VOL_HIGH_PCT:
        vol_priority = "HIGH"
    elif ann_vol > PORTFOLIO_VOL_MEDIUM_PCT:
        vol_priority = "MEDIUM"
    else:
        vol_priority = None

    if vol_priority:
        vol_contribs = []
        for t, tr in tr_map.items():
            v = abs(tr["var_95"])
            w = tr["weight"]
            if v > 0 and w > 0:
                vol_contribs.append({
                    "ticker": t,
                    "value":  round(v, 2),
                    "weight": w,
                    "label":  f"Daily VaR {v:.1f}%  ·  {w:.1f}% of portfolio",
                    "_wt_var": v * w / 100,
                })
        vol_contribs.sort(key=lambda x: -x["_wt_var"])
        top_vol = vol_contribs[:2]

        daily_1sd = ann_vol / 100 / (252 ** 0.5) * pv
        weekly_2sd = daily_1sd * 2 * (5 ** 0.5)

        recs.append({
            "priority": vol_priority,
            "type":     "volatility",
            "title":    f"Annualised Volatility {ann_vol:.0f}% — Elevated Portfolio Turbulence",
            "problem": (
                f"At **{ann_vol:.0f}% annualised volatility**, your portfolio swings "
                f"an average of **±${daily_1sd:,.0f} per day** (1 standard deviation). "
                f"On a bad week (2 standard deviations), that's ±${weekly_2sd:,.0f}."
            ),
            "root_cause": (
                "High-volatility contributors: "
                + "  ·  ".join(
                    f"**{x['ticker']}** (VaR {x['value']:.1f}%, {x['weight']:.0f}% weight)"
                    for x in top_vol
                )
            ),
            "root_tickers": top_vol,
            # A4 C2: the decision is risk_card_decision's (stated on the card); no advice text here.
            "recommendation": "",
            "expected_outcome": "",
            "institutional_lens": "",
        })

    # ── 4. MAX DRAWDOWN ───────────────────────────────────────────────────────
    if max_dd is not None and max_dd < PORTFOLIO_DRAWDOWN_ACTION_MAX:
        dd_priority = "HIGH" if max_dd < PORTFOLIO_DRAWDOWN_HIGH_MAX else "MEDIUM"

        dd_contribs = []
        for t, tr in tr_map.items():
            d = tr["max_drawdown"]
            w = tr["weight"]
            if tr["dd_read"] and d < DRAWDOWN_CONTRIB_MAX and w > 0:
                dd_contribs.append({
                    "ticker": t,
                    "value":  round(d, 1),
                    "weight": w,
                    "label": (
                        f"Max DD {d:.0f}%  ·  {w:.1f}% weight  ·  "
                        f"P&L {tr['pnl_pct']:+.1f}%"
                    ),
                    "_impact": abs(d) * w / 100,
                })
        dd_contribs.sort(key=lambda x: x["value"])
        top_dd = dd_contribs[:2]
        # Held names whose own drawdown could not be read: said on the card (see the Sharpe card).
        _dd_unread = ", ".join(sorted(
            t for t, tr in tr_map.items() if not tr["dd_read"] and tr["weight"] > 0))

        # Recovery math: to recover from -X% you need +X/(1-X)*100%
        rec_needed = round(abs(max_dd) / (1 - abs(max_dd) / 100), 1) if abs(max_dd) < 100 else 999

        recs.append({
            "priority": dd_priority,
            "type":     "drawdown",
            "title":    f"Max Drawdown {max_dd:.0f}% — Portfolio Spent Time Significantly Underwater",
            "problem": (
                f"Your portfolio was **{max_dd:.0f}% below its peak** at its worst point "
                f"within the last 6 months. "
                f"A {abs(max_dd):.0f}% drawdown requires a **{rec_needed:.0f}% rally** just to break even."
            ),
            "root_cause": (
                "  ·  ".join(
                    f"**{x['ticker']}** (DD {x['value']:.0f}%, {x['weight']:.0f}% weight)"
                    for x in top_dd
                ) + (f". {_dd_unread} couldn't be measured." if _dd_unread else "")
                if top_dd else (
                    f"No measured holding's own 6-month max drawdown is deeper than "
                    f"{abs(DRAWDOWN_CONTRIB_MAX):.0f}%; {_dd_unread} couldn't be measured."
                    if _dd_unread else
                    f"No holding's own 6-month max drawdown is deeper than {abs(DRAWDOWN_CONTRIB_MAX):.0f}%."
                )
            ),
            "root_tickers": top_dd,
            # A4 C2: the decision is risk_card_decision's (stated on the card); no advice text here.
            "recommendation": "",
            "expected_outcome": "",
            "institutional_lens": "",
        })
    elif max_dd is not None and max_dd > PORTFOLIO_DRAWDOWN_OK_MIN:
        recs.append({
            "priority": "OK",
            "type":     "ok_drawdown",
            "title":    f"Max Drawdown {max_dd:.0f}% — Well Controlled",
            "problem": "", "root_cause": "", "root_tickers": [],
            "recommendation": "No drawdown action required.",
            "expected_outcome": "",
            "institutional_lens": "",
        })

    # ── 5. TAIL RISK (CVaR / VaR ratio) ──────────────────────────────────────
    if var_pct is not None and cvar_pct is not None and var_pct < 0 and cvar_pct < 0 and abs(var_pct) > 0:
        tail_ratio  = abs(cvar_pct) / abs(var_pct)
        var_dollar  = abs(var_pct  / 100 * pv)
        cvar_dollar = abs(cvar_pct / 100 * pv)

        if tail_ratio > TAIL_RATIO_ACTION_MIN:
            tail_priority = "HIGH" if tail_ratio > TAIL_RATIO_HIGH_MIN else "MEDIUM"
            recs.append({
                "priority": tail_priority,
                "type":     "tail_risk",
                "title":    f"Fat Tail Risk — Crash Days Are {tail_ratio:.1f}× Worse Than Normal Bad Days",
                "problem": (
                    f"On a normal bad day your VaR says you won't lose more than "
                    f"**${var_dollar:,.0f} ({abs(var_pct):.1f}%)**. "
                    f"But your CVaR — the average loss on the *worst* 5% of days — "
                    f"is **${cvar_dollar:,.0f} ({abs(cvar_pct):.1f}%)**. "
                    f"That's **{tail_ratio:.1f}× worse**. "
                    "This fat-tail profile means your portfolio behaves normally most days "
                    "but has unusually severe drawdowns when something goes wrong."
                ),
                # A4 C2: no root-cause prose (it named a "semiconductor-heavy" book) and no advice
                # text: the decision is risk_card_decision's, stated on the card.
                "root_cause": "",
                "root_tickers": [],
                "recommendation": "",
                "expected_outcome": "",
                "institutional_lens": "",
            })

    # ── 6. CONCENTRATION: unclassified note, sector cap, single-name ceiling ──
    # Moved verbatim to stock_analyzer/concentration_recs.py (sell-check 3C C1) so the
    # same cards can run when portfolio risk is unmeasured; they were these sections, in
    # this position, so a measured book's list is unchanged.
    _conc = _concentration_recs.build(
        port_df, held_data, portfolio_value,
        gate_denom=gate_denom, trades_df=trades_df, trades_unread=trades_unread,
    )
    if _conc:
        recs.extend(_conc)

    return recs

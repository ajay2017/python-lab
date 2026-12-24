"""
Quick Research: wraps load_all() output into the FACTS shown under the decision
banner of the Daily Briefing "Research a Stock" feature (Option B C1b,
docs/plans/option-b-research-decides.md). The decision itself (buy / add / not a buy /
no decision) is `stock_analyzer/buy_decision.research_view`; this module states facts
only: no entry-timing tier, no advice verb, no second voice beside the decision.
"""
import pandas as pd

from stock_analyzer import index_move
from stock_analyzer.market_time import today_et
from stock_analyzer.pillar_availability import (
    technical_clause, technical_history_short, unmeasured_pillars, verdict_basis,
    withheld_split,
)
from stock_analyzer.session_dates import session_word


def _position_facts(ticker: str, ctx: dict) -> str:
    """The position-context bullet: facts about this name in the book, no advice.

    Held: shares @ average cost and P&L. Not held: the sector's share of the book and
    the name's beta, whichever of them the context carries. When other held names in
    the same sector are sold by today's Act Today call, that is stated as a fact."""
    if ctx.get("held"):
        shares = ctx.get("held_shares")
        avg    = ctx.get("held_avg_cost")
        pnl    = ctx.get("held_pnl_pct")
        desc   = (f"{shares:.0f} shares @ ${avg:.2f} avg" if (shares and avg) else "Held")
        if pnl is not None:
            desc += f" (P&L {pnl:+.1f}%)"
        out = f"**Your position:** {desc}."
    else:
        parts = []
        sec    = ctx.get("sector_of_ticker", "")
        sec_wt = ctx.get("sector_weight_pct")
        if sec:
            parts.append(f"{sec}: {sec_wt:.0f}% of book" if sec_wt is not None else sec)
        tick_beta = ctx.get("ticker_beta")
        if tick_beta is not None:
            parts.append(f"beta {tick_beta:.1f}")
        out = ("**Portfolio:** " + " · ".join(parts) if parts
               else "**Portfolio:** sector weight and beta not available")
    # Same-sector Act Today sells (owner Q8-4): a fact, no verb.
    sec_acts = ctx.get("sector_act_today", [])
    if ctx.get("sector_of_ticker") and sec_acts:
        _tickers = [str(a.get("ticker", "")) for a in sec_acts if a.get("ticker")]
        _tickers = [t for t in _tickers if t and t != ticker]
        if _tickers:
            _short = ", ".join(_tickers[:3])
            _more  = f" (+{len(_tickers)-3} more)" if len(_tickers) > 3 else ""
            out += (" " if out.endswith(".") else " · ") + (
                f"Same sector: 🏠 Act Today sells {_short}{_more} today.")
    return out


def research_ticker(ticker: str, data: dict, portfolio_ctx: dict | None = None,
                    *, today=None) -> dict:
    """
    ticker:        stock symbol (e.g. "RKLB")
    data:          result dict from load_all(ticker)
    portfolio_ctx: optional dict with held-position and portfolio-level context
    today:         the ET date the 1-day move is named against (default: today in ET)

    Returns the structured facts under the decision banner: the Signal line (label and
    score), one Price line, the Key Context line and, when portfolio_ctx is given, the
    position-facts line (3 bullets, 4 with the position line). No entry-timing call.
    """
    df    = data["df"]
    close = df["Close"]

    # IndexDayChangeSiblings: a day move is ONE NYSE session. A last pair that is not adjacent
    # sessions (Yahoo dropped one) is no "today" move; a 5-session move names the sessions it
    # really spans; a move that can't be measured is None, never a made-up 0.0.
    _today = today if today is not None else today_et()
    _mv    = index_move.ticker_day_move(ticker, df.index, close.values, today=_today)
    _s5    = index_move.session_span(ticker, df.index, close.values, 5)
    _s1m   = index_move.session_span(ticker, df.index, close.values, 21)
    move_1d = float(_mv["pct"]) if _mv["state"] == "ok" else None
    move_5d = float(_s5["pct"]) if _s5 else None
    move_1m = float(_s1m["pct"]) if _s1m else None

    rsi_val = None
    if "RSI" in df.columns:
        r = df["RSI"].iloc[-1]
        if pd.notna(r):
            rsi_val = float(r)

    ma_trend = data["t_signals"].get("MA Trend", "")
    trend_short = (
        "Strong Uptrend" if "strong uptrend" in ma_trend.lower() else
        "Uptrend"        if "bullish"        in ma_trend.lower() else
        "Downtrend"      if "below"          in ma_trend.lower() else
        "Mixed"
    )

    # Technical pillar unmeasured (too little history, or a required reading not
    # computable): RSI is None / warm-up-biased there, so no RSI is shown.
    t_unmeasured = bool(withheld_split(data)[0])
    rec      = data["rec"]
    score    = data["total"]
    price    = data["current_price"]
    fins     = data["financials"]
    revs     = data.get("revisions", {})
    earnings = data.get("earnings")
    # Honor load_all's fundamentals gate (bundle_loader sets fundamentals_available):
    # when company data can't be sourced from ANY provider, `total` is a FABRICATED
    # neutral 50, and showing it as a confident "Hold 50/100" contradicts the Analysis
    # page, which WITHHOLDS the verdict (the PINS/HUBS fundamentals-gate class). Withhold
    # here too so the two surfaces can't disagree on the same name. The price
    # figures below are purely technical and stay valid. (Audit §9 P1.) Also honor the
    # Valuation pillar's own availability flag (2026-08-04 audit finding) — same
    # fabricated-neutral-50 failure mode, just the other 30%-weighted leg.
    # `fundamentals_available` keeps its bq/val-only meaning (it is returned to
    # callers). The verdict decision itself is the shared
    # pillar_availability.verdict_basis, which also requires the Technical
    # pillar (t_available, 2026-10-15) — a separate local, never conflated.
    fundamentals_available = data.get("fundamentals_available", True) and data.get("val_available", True)
    _basis = verdict_basis(data)

    # Item C / D-6: the target the Valuation pillar chose (provider first, saved
    # research only as fallback), never the raw provider target -- a rejected
    # target must not reappear here. No chooser result -> no target shown.
    _pt_choice = data.get("val_pt_choice")
    target     = _pt_choice.get("target") if isinstance(_pt_choice, dict) else None
    _pt_tag    = data.get("upside_tag")
    upside_pct = float((target - price) / price * 100) if target and price else None

    # Bullet 1: overall signal + composite score — withheld when fundamentals
    # absent, UNLESS this is an ETF/fund with a real ETF-specific verdict
    # (etf_scoring, Phase 2 of the ETF-support initiative). fundamentals_available
    # is always False for a fund (it has none of the equity fundamentals fields),
    # so etf_ok is checked as a second chance before falling through to the
    # true withhold — same three-way resolution as portfolio.build_portfolio_df's
    # fund_ok/etf_ok/withheld split. etf_ok is gated on asset_type == "etf" so a
    # stock (which never has this key, or has it set to something else) can
    # never take this branch.
    if _basis == "equity":
        b1 = f"**Signal: {rec['icon']} {rec['label']} ({score:.0f}/100)**"
        sig_label, sig_icon, sig_color, sig_score = rec["label"], rec["icon"], rec["color"], score
    elif _basis == "etf":
        etf_rec = data["etf_rec"]
        etf_score = data["etf_total"]
        b1 = f"**Signal: {etf_rec['icon']} {etf_rec['label']} ({etf_score:.0f}/100)**"
        sig_label, sig_icon, sig_color, sig_score = etf_rec["label"], etf_rec["icon"], etf_rec["color"], etf_score
    else:
        _t_missing, _other_missing = withheld_split(data)
        _tech_clause = technical_clause(data.get("t_bars"))
        # Truthful caveat about the price moves shown below, per cause: a short
        # history still gives real (if thin) moves; a >= floor history whose
        # required reading wasn't computable points at a flat/halted quote.
        _moves_note = (
            "The price moves below are real but cover only the history available."
            if technical_history_short(data.get("t_bars")) else
            "The price moves below are shown as reported."
        )
        if _t_missing and not _other_missing:
            b1 = (
                "**Signal: ❔ Verdict withheld** — "
                f"{_tech_clause}, so a composite score would be guessing rather "
                "than measuring. " + _moves_note
            )
        elif _t_missing:
            b1 = (
                "**Signal: ❔ Verdict withheld** — fundamentals couldn't be sourced "
                f"(company data unavailable from all providers) and {_tech_clause}, "
                "so a composite score would be guessing rather than measuring. "
                + _moves_note
            )
        else:
            b1 = (
                "**Signal: ❔ Verdict withheld** — fundamentals couldn't be sourced "
                "(company data unavailable from all providers), so a composite score "
                "would be guessing rather than measuring. The price figures "
                "below are still valid."
            )
        sig_label, sig_icon, sig_color, sig_score = "Verdict withheld", "❔", "#dc2626", None

    # Bullet 2: the price facts (RSI, the last session's move, 5 sessions, 1 month,
    # trend). A move whose history is too short to measure is left out, never shown as
    # +0.0%. The 1-day move is named against the last bar's session (ResearchTodayOnWeekend:
    # on a weekend or holiday it is the last session's move, not "today").
    if _mv["state"] == "ok":
        _p1 = f"{move_1d:+.1f}% {session_word(_mv['bar_session'], _today)}"
    elif _mv["state"] == "gap":
        _p1 = f"1-day move not read: {_mv['cause']}"
    else:
        _p1 = ""
    b2_parts = [p for p in [
        f"RSI {rsi_val:.0f}" if (rsi_val is not None and not t_unmeasured) else "",
        _p1,
        f"{move_5d:+.1f}% over {_s5['sessions']} sessions" if _s5 else "",
        f"1-month {move_1m:+.1f}%" if _s1m else "",
        trend_short,
    ] if p]
    b2 = "**Price:** " + " · ".join(b2_parts)

    # Bullet 3: key contextual facts (earnings, analyst revisions, price target, short interest)
    b4_parts = []
    if earnings:
        b4_parts.append(f"Earnings {earnings}")
    net = revs.get("net", 0)
    if net >= 2:
        b4_parts.append(
            f"📈 {revs['upgrades_90d']} analyst upgrades in 90 days (net {net:+d})"
        )
    elif net <= -2:
        b4_parts.append(
            f"📉 {revs['downgrades_90d']} analyst downgrades in 90 days (net {net:+d})"
        )
    if upside_pct is not None:
        b4_parts.append(
            f"🎯 Analyst target ${target:.2f}" + (f" ({_pt_tag})" if _pt_tag else "") + f" = {upside_pct:+.0f}% from current price"
        )
    short_pct = fins.get("short_pct_float") or 0
    if short_pct > 15:
        b4_parts.append(
            f"Short interest {short_pct:.0f}% of float"
        )
    # Phase 4 (F-284): ETF/fund thin-AUM awareness. Computed since Phase 2
    # (etf_scoring.etf_aum_thin) but never surfaced anywhere until now.
    # Awareness only — never gates, never touches the composite. False for
    # every stock (asset_type != "etf") and for an ETF where AUM is unknown
    # or above the floor, so this is a no-op for the vast majority of tickers.
    if data.get("asset_type") == "etf" and data.get("etf_aum_thin"):
        b4_parts.append("Small fund by assets under management")
    b4 = "**Key Context:** " + (
        "; ".join(b4_parts) if b4_parts else "No additional signals available"
    )

    bullets = [b1, b2, b4]
    if portfolio_ctx is not None:
        bullets.append(_position_facts(ticker, portfolio_ctx))

    return {
        "ticker":         ticker,
        "name":           data.get("name", ticker),
        "sector":         data.get("sector", ""),
        "price":          price,
        "score":          sig_score,
        "signal":         sig_label,
        "signal_color":   sig_color,
        "signal_icon":    sig_icon,
        "fundamentals_available": fundamentals_available,
        "verdict_basis":  _basis,
        "missing":        unmeasured_pillars(data),
        "bullets":        bullets,
        "move_1d":        move_1d,
        "move_5d":        move_5d,
        "move_1m":        move_1m,
        "rsi":            rsi_val,
        "trend":          trend_short,
        "headlines":      data.get("headlines", [])[:3],
        "upside_pct":     upside_pct,
        "analyst_target": target,
    }

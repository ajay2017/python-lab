"""
Portfolio Rebalancing Advisor.

Measures drift between current and target weights (A4 C3a-iii: the Rebalancer sizes no
sale and no buy). An overweight row relays 🏠 Act Today's decision on the name, the one
`single_name_decision.decide` states (the sale Act Today makes, or why there is no trim
today, or "no decision" when the check couldn't run); an underweight row states drift plus
Grow Today's add call. No share count, no dollar size, no trim totals.
"""

import pandas as pd

from stock_analyzer.score_text import composite_score_text
from stock_analyzer import held_trim_owner, single_name_decision, stale_withhold
# Aliased: build_rebalance_plan's `act_sell_cover` parameter shadows the module name.
from stock_analyzer import act_sell_cover as _asc
from stock_analyzer.constants import (
    COMPOSITE_BUY, SINGLE_NAME_TRIM_TRIGGER, TOLERANCE_OK, TOLERANCE_WATCH,
)


# A6 C6: the `act_read` default, so an explicit None (no verified read) is told from "not passed".
_NO_READ = object()


def _f(val, default=0.0):
    if val is None:
        return default
    try:
        f = float(val)
        return default if (f != f) else f
    except (TypeError, ValueError):
        return default


# Tolerance bands (TOLERANCE_OK / TOLERANCE_WATCH) live in constants.py.


def equal_weights(port_df: pd.DataFrame) -> dict:
    """Return equal target weight for each ticker."""
    n = len(port_df)
    if n == 0:
        return {}
    w = round(100.0 / n, 2)
    return {row["Ticker"]: w for _, row in port_df.iterrows()}


def compute_drift(
    port_df: pd.DataFrame,
    target_weights: dict,
    total_val: float,
) -> pd.DataFrame:
    """
    Returns DataFrame with per-position drift analysis.
    Columns: Ticker, Sector, Current (%), Target (%), Drift (pp),
             Current Value ($), Target Value ($), Drift Value ($),
             Price ($), Shares, Score, Signal, Status

    Status names the drift, never a trade (A4 C3a-iii): "OK" (within TOLERANCE_OK),
    "DRIFTING" (past it, within TOLERANCE_WATCH), "OVERWEIGHT" / "UNDERWEIGHT" (past
    TOLERANCE_WATCH).
    """
    rows = []
    for _, row in port_df.iterrows():
        ticker  = row["Ticker"]
        current = _f(row.get("Weight (%)"))
        target  = _f(target_weights.get(ticker, current))
        drift   = round(current - target, 2)  # positive = overweight
        mval    = _f(row.get("Market Value"))
        price   = _f(row.get("Price"))
        shares  = _f(row.get("Shares"))
        score   = _f(row.get("Score"))
        signal  = str(row.get("Signal", ""))
        sector  = str(row.get("Sector", "Other"))
        score_available = bool(row.get("Score Available", True))

        target_val = target / 100 * total_val
        drift_val  = round(mval - target_val, 0)  # positive = over target, negative = under

        if abs(drift) <= TOLERANCE_OK:
            status = "OK"
        elif abs(drift) <= TOLERANCE_WATCH:
            # "DRIFTING" not "WATCH" — this is a sizing-tolerance band, a
            # different concept from exit_advisor's deterioration WATCH tier
            # (2026-08-04 UX audit CA2).
            status = "DRIFTING"
        else:
            status = "OVERWEIGHT" if drift > 0 else "UNDERWEIGHT"

        rows.append({
            "Ticker":           ticker,
            "Sector":           sector,
            "Current (%)":      round(current, 1),
            "Target (%)":       round(target, 1),
            "Drift (pp)":       drift,
            "Current Value ($)": round(mval, 0),
            "Target Value ($)": round(target_val, 0),
            "Drift Value ($)":  round(drift_val, 0),
            "Price ($)":        round(price, 2),
            "Shares":           int(shares),
            "Score":            score,
            "Signal":           signal,
            "Status":           status,
            "Score Available":  score_available,
        })

    return pd.DataFrame(rows).sort_values("Drift (pp)", ascending=False).reset_index(drop=True)


def drift_bar_color(drift_pp: float) -> str:
    """Bar colour for the drift chart: red = overweight past TOLERANCE_WATCH,
    amber = overweight between the two tolerances, blue = underweight past tolerance,
    gray = in tolerance. Decision lives here, not in app.py."""
    if drift_pp > TOLERANCE_WATCH:
        return "#ff4444"
    if drift_pp > TOLERANCE_OK:
        return "#ffbb33"
    if drift_pp < -TOLERANCE_OK:
        return "#4a9eff"
    return "#888888"




def _above_trigger(port_df) -> list | None:
    """Sorted upper-case tickers of the whole book whose `Weight (%)` is strictly above
    SINGLE_NAME_TRIM_TRIGGER. None (the count can't be stated) when the book is missing /
    empty, lacks the columns, or ANY weight is missing, NaN or non-numeric."""
    try:
        if port_df is None or len(port_df) == 0:
            return None
        if "Ticker" not in port_df.columns or "Weight (%)" not in port_df.columns:
            return None
        out = []
        for _, r in port_df.iterrows():
            w = r["Weight (%)"]
            if isinstance(w, bool) or w is None:
                return None
            w = float(w)
            if w != w or w in (float("inf"), float("-inf")):
                return None
            if w > SINGLE_NAME_TRIM_TRIGGER:
                out.append(str(r["Ticker"]).strip().upper())
        return sorted(out)
    except Exception:
        return None


def _overweight_row(row, inp, decision) -> dict:
    """One overweight / drifting row: the drift measurement plus ONE decision relayed from
    🏠 Act Today (`decision`: `single_name_decision.decide` / `decide_read`, made by the caller).
    Never a share count or a dollar size."""
    ticker = row["Ticker"]
    status = row["Status"]
    drift_pp = row["Drift (pp)"]
    current = row["Current (%)"]
    target = row["Target (%)"]
    score = _f(row["Score"])
    signal = str(row["Signal"])
    # Fail-open True: a legacy drift_df without this column is not treated as withheld.
    _score_ok = bool(row.get("Score Available", True))

    rationale = (f"{ticker} is {current:.1f}% of your book against a {target:.1f}% target "
                 f"({drift_pp:+.1f}pp).")
    if _score_ok:
        rationale += f" Score {composite_score_text(score)}/100"
        if signal:
            rationale += f" · {signal}"
        rationale += "."
    else:
        rationale += " Score withheld: company fundamentals unavailable."

    state = decision.get("state")
    if state in (single_name_decision.STATE_ACT_SELLS, single_name_decision.STATE_CONDITIONAL):
        icon = "🏠"
    elif state in (single_name_decision.STATE_UNREAD, single_name_decision.STATE_UNCHECKED):
        icon = "⚪"
    else:
        icon = "⚖️"

    if status == "OK":
        drift_label = f"within ±{TOLERANCE_OK:.0f}pp of target"
    elif drift_pp > 0:
        drift_label = f"{drift_pp:+.1f}pp over target"
    else:
        drift_label = f"{abs(drift_pp):.1f}pp under target"
    return {
        "ticker":      ticker,
        "sector":      row["Sector"],
        "signal":      signal,
        "score":       score,
        "current_pct": current,
        "target_pct":  target,
        "drift_pp":    drift_pp,
        "status":      status,
        "rationale":   rationale,
        "decision":    decision,
        "icon":        icon,
        "drift_label": drift_label,
        "expanded":    icon in ("🏠", "⚪"),
    }


def build_rebalance_plan(
    drift_df: pd.DataFrame,
    total_val: float,
    news_flags: dict | None = None,
    risk_trim_set: set | None = None,
    reduce_call_set: set | None = None,
    add_verdicts: dict | None = None,
    act_sell_cover: dict | None = None,
    earnings_days: dict | None = None,
    *,
    port_df: pd.DataFrame | None = None,
    conditional=None,
    act_unread: bool = False,
    act_read=_NO_READ,
    add_withheld: str | None = None,
) -> dict:
    """
    A4 C3a-iii: the Rebalancer measures drift and relays 🏠 Act Today; it sizes no sale and
    no buy. Each overweight row carries one decision (`single_name_decision.decide`); each
    underweight row states drift plus Grow Today's add call (S-D C5: no share counts).

    news_flags (optional): {ticker: {"level": "critical"|"warning",
                                     "headline": str, "compound": float}}
       — add rows on flagged tickers get a news_warning attached so the
       rebalancer never presents a position News Intelligence is currently
       flagging negative without that flag.

    risk_trim_set (optional): set of tickers Risk Advisor is recommending the
       user trim (beta or Sharpe drag). Add rows on these tickers are
       suppressed entirely — drift must not override an active
       investment-level recommendation to reduce exposure.

    reduce_call_set (optional): set of tickers under an active Reduce/Exit call
       from today's Daily Brief (stop breach, sell signal, deterioration exit,
       or review-list trim). Add rows on these tickers are suppressed entirely,
       checked BEFORE risk_trim_set (a Brief-driven reduce call is a more
       specific, time-sensitive signal than the portfolio-level beta/Sharpe metric).

    add_verdicts (optional): {UPPERCASE ticker: verdict dict} from
       sizing_path.held_add_verdict ({"state": "add"|"paused"|"not_called"|
       "unknown", "reason", "gate_id", "item"}). A held name's add is Grow Today's
       call, not the Rebalancer's. A "paused" verdict moves the row to
       grow_paused_adds (checked AFTER reduce_call_set and risk_trim_set).
       Surviving add rows carry no share count: they show drift plus Grow Today's
       verdict (grow_call / grow_call_text). None means the cross-check couldn't
       run: every surviving add row reads "unknown".

    act_sell_cover (optional): the cover map of today's live Act Today view
       (`act_sell_cover.view_sell_cover(...)`). None means Act Today couldn't be
       checked: every overweight row then states that ("no decision"), never a
       silent "no trim".

    earnings_days (optional): {UPPER ticker: days to earnings}, read per row.

    port_df (keyword): the enriched book the drift came from. The weight, share count
       and holding count behind each decision come from
       `held_trim_owner.book_inputs(port_df, ticker)`, never from the rounded drift
       columns. None / unreadable = the weight is unread (a decision says so).

    conditional (keyword): `act_sell_cover.conditional_trim_tickers(view)`.
    act_unread (keyword): the Act Today read is stale (the row says so, a refresh is offered).

    act_read (keyword, A6 C6): the verified Act Today read (`_verified_act_today_read()`:
       {"view", "why", "book", "partial"}; None = no read). Passed (anything but the default),
       it replaces the three legacy parameters `act_sell_cover`, `conditional` and `act_unread`,
       which are then IGNORED: each overweight row's decision is
       `single_name_decision.decide_read(...)` (off a CHANGED book byte-identical to `decide`;
       on one, only a standing full exit is stated, everything else is "No decision"), and a
       name Act Today sells (a kept exit, a report-day conditional trim) is a relay row as before.
       Not passed: the legacy parameters apply unchanged.

    add_withheld (keyword, A6 C6): a non-empty str means the whole add side is withheld (the book
       changed after Home's last check, or Act Today couldn't be checked). Every underweight row
       is then an add row with grow_call "withheld" and grow_call_text = this text: the
       reduce-call gate, the risk-trim gate, the add_verdicts read and the Grow-paused routing
       are all skipped, so `reduce_blocked_adds`, `risk_blocked_adds` and `grow_paused_adds`
       stay empty (the G-02 ledger writes nothing from a pre-trade risk set while it is
       withheld). Urgency, rationale, news_warning and the action_detail prefix are as before.
       None or "" is today's behaviour.

    Relay rows (`overweight`): every row with Drift (pp) > 0 and Status != "OK"; plus any
    row, in tolerance or under target, that Act Today sells (its cover, or a report-day
    conditional trim) or whose book weight is above SINGLE_NAME_TRIM_TRIGGER (owner Q5: at
    any weight). Such a row is in neither `ok` nor the add side.

    Returns dict with:
      overweight (rows: ticker, sector, signal, score, current_pct, target_pct, drift_pp,
        status, rationale, decision, icon, drift_label, expanded; drift_pp descending, then
        ticker), overweight_count (rows more than TOLERANCE_OK over target), adds, ok, above_trigger (sorted
        tickers of the whole book above SINGLE_NAME_TRIM_TRIGGER, None when a weight can't
        be read), refresh (any row's decision offers a refresh), news_blocked_adds,
        risk_blocked_adds, risk_blocked_adds_count, reduce_blocked_adds,
        reduce_blocked_adds_count, grow_paused_adds, grow_paused_adds_count
    """
    if drift_df.empty:
        return {"overweight": [], "overweight_count": 0, "adds": [], "ok": [],
                "above_trigger": None, "refresh": False,
                "news_blocked_adds": 0, "risk_blocked_adds_count": 0,
                "risk_blocked_adds": [],
                "reduce_blocked_adds": [], "reduce_blocked_adds_count": 0,
                "grow_paused_adds": [], "grow_paused_adds_count": 0}

    news_flags      = news_flags or {}
    risk_trim_set   = {str(t).upper() for t in (risk_trim_set or set())}
    reduce_call_set = {str(t).upper() for t in (reduce_call_set or set())}

    overweight, adds, ok_list = [], [], []
    risk_blocked_adds_list: list[dict] = []
    reduce_blocked_adds_list: list[dict] = []
    grow_paused_adds_list: list[dict] = []

    for _, row in drift_df.iterrows():
        ticker    = row["Ticker"]
        status    = row["Status"]
        drift_pp  = row["Drift (pp)"]
        drift_val = row["Drift Value ($)"]
        price     = row["Price ($)"]
        score     = _f(row["Score"])
        signal    = str(row["Signal"])
        current   = row["Current (%)"]
        target    = row["Target (%)"]
        sector    = row["Sector"]
        # Fundamentals-withhold consistency (fail-open True: a legacy
        # drift_df built before compute_drift carried this column must not
        # be treated as withheld). See portfolio.build_portfolio_df — when
        # False, `score` above is _f()'s 0.0 coercion of a withheld NaN, not
        # a real measurement, so neither the urgency bump nor the
        # score-mentioning rationale below may treat it as one.
        _score_ok = bool(row.get("Score Available", True))

        # Owner Q5: a row relays 🏠 Act Today's decision whenever Act Today sells the name
        # (a sale in its cover, or a report-day conditional trim), at any weight and on either
        # side of the target, and whenever the book puts the name above the trim trigger (a
        # custom target can read in tolerance, or even under target, while the name is
        # oversized). Every other over-target row relays too; the rest stay in `ok` / the
        # add side.
        inp = held_trim_owner.book_inputs(port_df, ticker)
        w = inp["weight_pct"]
        _tu = str(ticker).strip().upper()
        _ed = (earnings_days or {}).get(_tu)
        if act_read is _NO_READ:
            sold = ((isinstance(act_sell_cover, dict)
                     and _asc.cover_for(act_sell_cover, _tu) is not None)
                    or single_name_decision._in_conditional(conditional, _tu))
        else:
            ri = stale_withhold.relay_input(act_read, _tu, "book")
            sold = ((isinstance(ri["cover"], dict)
                     and _asc.cover_for(ri["cover"], _tu) is not None)
                    or single_name_decision._in_conditional(ri["conditional"], _tu))
        if ((status != "OK" and drift_pp > 0) or sold
                or (w is not None and w > SINGLE_NAME_TRIM_TRIGGER)):
            if act_read is _NO_READ:
                decision = single_name_decision.decide(
                    ticker, inp["weight_pct"], inp["shares"], act_sell_cover,
                    earnings_days=_ed, n_positions=inp["n_positions"],
                    conditional=conditional, unread=act_unread, surface="rebalancer")
            else:
                decision = single_name_decision.decide_read(
                    ticker, inp["weight_pct"], inp["shares"], act_read, earnings_days=_ed,
                    n_positions=inp["n_positions"], surface="rebalancer")
            overweight.append(_overweight_row(row, inp, decision))
            continue

        if status == "OK":
            ok_list.append(ticker)
            continue

        if drift_pp <= 0:  # underweight → add side (every over-target row relays above)
            _withheld = isinstance(add_withheld, str) and bool(add_withheld)
            # Daily Brief reduce-call gate: suppress ADD entirely if today's
            # Brief has an active Reduce/Exit call on this ticker (stop breach,
            # sell signal, deterioration exit, review-list trim). Checked BEFORE
            # the Risk Advisor gate below — a Brief-driven call is more specific
            # and time-sensitive than the portfolio-level beta/Sharpe metric, so
            # if a ticker is in both sets it should report here only (no
            # double-report — this project's "each risk surfaces once" rule).
            if not _withheld and str(ticker).upper() in reduce_call_set:
                reduce_blocked_adds_list.append({
                    "ticker":      ticker,
                    "current_pct": current,
                    "target_pct":  target,
                    "drift_pp":    drift_pp,
                    "score":       score,
                    "signal":      signal,
                    "reason": (
                        f"Today's Brief has an active Reduce/Exit call on {ticker}. "
                        "Rebalance ADD suppressed — resolve that call first."
                    ),
                })
                continue

            # Risk Advisor TRIM gate: suppress ADD entirely if Risk Advisor is
            # recommending the user reduce exposure to this ticker. Drift-driven
            # sizing must not override an active investment-level reduce signal.
            if not _withheld and str(ticker).upper() in risk_trim_set:
                risk_blocked_adds_list.append({
                    "ticker":      ticker,
                    "current_pct": current,
                    "target_pct":  target,
                    "drift_pp":    drift_pp,
                    "score":       score,
                    "signal":      signal,
                    "reason": (
                        f"Add held: {ticker} drives the portfolio's beta or Sharpe flag on "
                        "🔧 Portfolio Tune-up, so the Rebalancer adds nothing to it today."
                    ),
                    # Gate Suppression Ledger (roadmap B2, 2026-09-13) — G-02
                    # capture. All three already in loop scope; no recompute.
                    "price":           price,
                    "composite_score": score,
                    "sector":          sector,
                })
                continue

            # S-D C5: Grow Today owns every buy. If it paused adds to this
            # name today (G-24/G-25/G-26, cooldown, cards ...), don't suggest
            # one here. Grow Today logs its own gate rows: no ledger capture.
            v = None
            if add_verdicts is not None and not _withheld:
                v = add_verdicts.get(str(ticker).strip().upper())
            if isinstance(v, dict) and v.get("state") == "paused":
                grow_paused_adds_list.append({
                    "ticker":      ticker,
                    "current_pct": current,
                    "target_pct":  target,
                    "drift_pp":    drift_pp,
                    "score":       score,
                    "signal":      signal,
                    "gate_id":     v.get("gate_id"),
                    "reason": (v.get("reason")
                               or "Grow Today paused adds to this name today."),
                })
                continue

            _v_state = v.get("state") if isinstance(v, dict) else None
            grow_call = _v_state if _v_state in ("add", "not_called") else "unknown"
            if _withheld:
                # A6 C6: the whole add side is withheld; no pre-trade Grow Today verdict is relayed.
                grow_call = "withheld"
                grow_call_text = add_withheld
            elif grow_call == "add":
                grow_call_text = (
                    f"Grow Today is calling an add on {ticker} today; "
                    "its size is on 🏠 Home → Grow Today."
                )
            elif grow_call == "not_called":
                grow_call_text = "No add call today: " + (
                    v.get("reason")
                    or "Grow Today isn't calling an add on this name today.")
            else:
                grow_call_text = (
                    v.get("reason") if isinstance(v, dict) and v.get("reason")
                    else "Grow Today's add call for today isn't available — "
                         "open 🏠 Home to build it.")
            action_detail = (
                f"Underweight by ≈${abs(drift_val):,.0f} "
                f"({current:.1f}% vs a {target:.1f}% target). "
                "The Rebalancer measures drift; it doesn't size buys. "
                + grow_call_text
            )

            # Add urgency: high-conviction underweight names first
            urgency = 0
            if score >= COMPOSITE_BUY:
                urgency += 30
            if "Buy" in signal or "Strong Buy" in signal:
                urgency += 20
            if abs(drift_pp) > TOLERANCE_WATCH:
                urgency += 30
            elif abs(drift_pp) > TOLERANCE_OK:
                urgency += 10

            if score >= COMPOSITE_BUY and ("Buy" in signal):
                rationale = (
                    f"{ticker} is {abs(drift_pp):.1f}pp below target weight. "
                    f"Score {score:.0f}/100 · {signal}."
                )
            elif not _score_ok:
                # Fundamentals unavailable: the urgency legs just above are
                # already naturally dormant here (score coerced to 0.0 by _f(),
                # signal carries no "Buy" substring), but this fallback
                # rationale still asserted a fabricated "Score 0/100" -- fixed
                # here, not just the leg that gates whether the add fires.
                rationale = (
                    f"{ticker} is {abs(drift_pp):.1f}pp underweight vs target. "
                    "Conviction unmeasured — fundamentals unavailable for this "
                    "holding, so this reflects drift only, not a scored recommendation."
                )
            else:
                rationale = (
                    f"{ticker} is {abs(drift_pp):.1f}pp below target weight. "
                    f"Score {score:.0f}/100 · {signal}."
                )

            # Cross-check against active News Intelligence flags. Adding to a
            # position while critical/warning news is live is a coordination bug
            # the rebalancer cannot see on its own.
            news_warning = None
            nf = news_flags.get(ticker) or news_flags.get(str(ticker).upper())
            if nf:
                _level    = nf.get("level", "warning")
                _headline = str(nf.get("headline", ""))[:140]
                _compound = _f(nf.get("compound"))
                if _level == "critical":
                    # Drop urgency to bottom — the drift list should not rank
                    # a position absorbing a critical negative catalyst first.
                    # The message gives no add advice: Grow Today owns adds.
                    urgency = min(urgency, 5)
                    news_warning = {
                        "level":    "critical",
                        "headline": _headline,
                        "compound": _compound,
                        "message": (
                            "⛔ Active critical news flag "
                            f"(sentiment {_compound:+.2f}): \"{_headline}\". "
                            "Any add goes through Grow Today's entry check."
                        ),
                    }
                else:
                    news_warning = {
                        "level":    "warning",
                        "headline": _headline,
                        "compound": _compound,
                        "message": (
                            "⚠ Negative news flag "
                            f"(sentiment {_compound:+.2f}): \"{_headline}\". "
                            "Grow Today weighs this before calling any add."
                        ),
                    }

            adds.append({
                "ticker":        ticker,
                "sector":        sector,
                "signal":        signal,
                "score":         score,
                "current_pct":   current,
                "target_pct":    target,
                "drift_pp":      drift_pp,
                "drift_val":     abs(drift_val),
                "price":         price,
                "urgency":       urgency,
                "status":        status,
                "rationale":     rationale,
                "action_detail": action_detail,
                "grow_call":     grow_call,
                "grow_call_text": grow_call_text,
                "news_warning":  news_warning,
            })

    overweight.sort(key=lambda r: (-r["drift_pp"], str(r["ticker"])))
    adds.sort(key=lambda x: x["urgency"], reverse=True)

    return {
        "overweight":              overweight,
        "overweight_count":        sum(1 for r in overweight if r["status"] != "OK" and r["drift_pp"] > 0),
        "adds":                    adds,
        "ok":                      ok_list,
        "above_trigger":           _above_trigger(port_df),
        "refresh":                 any(bool(r["decision"].get("refresh")) for r in overweight),
        "news_blocked_adds":       sum(1 for a in adds if a.get("news_warning")),
        "risk_blocked_adds":       risk_blocked_adds_list,
        "risk_blocked_adds_count": len(risk_blocked_adds_list),
        "reduce_blocked_adds":       reduce_blocked_adds_list,
        "reduce_blocked_adds_count": len(reduce_blocked_adds_list),
        "grow_paused_adds":          grow_paused_adds_list,
        "grow_paused_adds_count":    len(grow_paused_adds_list),
    }

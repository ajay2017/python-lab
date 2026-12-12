"""How much of the book a holding that couldn't be priced is, and what that does to the
buy-side beta gate (R7 C3: RiskNoPriceShare, UnpricedBookBeta's G-06 leg;
docs/plans/r7-failed-reads.md section 3a).

A holding the price feeds couldn't read drops out of the priced frame
(`portfolio.build_portfolio_df`), so the book's risk (beta, volatility) is measured on
the priced part only. The sell side keeps that survivor figure and SAYS what it was
measured on (the disclosure and the sell-side note below). The buy side may not lean on
it: when the unpriced weight, counted with the young holdings the risk window already
leaves out, is more of the book than `PORTFOLIO_RISK_UNMEASURED_MAX_PCT`, the book beta
is treated as unmeasured, exactly as for an over-cap young holding today (`book_returns`
returns None, the beta is None, G-06 reads `beta_unknown`).

  priced_value(port_df)                 the priced frame's total Market Value, or None
  estimate(holdings_rows, unpriced, priced_value)
                                        {"pct", "names", "unknown"} (cost basis, an estimate)
  combined_unmeasured(coverage, est)    the young share rescaled onto the whole book + the estimate
  over_cap(coverage, est)               THE one predicate (disclosure and G-06 both read it)
  beta_fit(port_risk, held_rows, port_df, *, cost_rows=None)
                                        {"portfolio_beta", "fit_state", "beta_unpriced"}: THE
                                        one producer of the pair every G-06 consumer takes
  book_estimate(held_rows, port_df, *, cost_rows=None)
                                        the estimate for a book (None = not a ready, partly
                                        priced book), for the render sites
  disclosure(coverage, est, *, measured=True)   the Home / Risk Analysis caption
  sell_note(est, coverage=None)         the sell-side "measured on about X%" line

The share is judged on COST (shares x average cost), because a name nobody could price has
no price to value it at; cost understates a big winner's real weight (owner-noted). A name
whose shares or cost can't be used reads UNKNOWN and fails closed (owner Q6, 2026-12-12).

THE HOLD IS AN ABSTENTION. `beta_fit` blanks only `portfolio_beta`; it never changes
`fit_state`, never mutates `port_risk`, and nothing on the sell side (risk-off arming, the
Tune-up beta card, `fragility`, any card size) reads it.

Pure: no clock (a weekend or holiday visit judges on the last close plus cost, the same as a
weekday), no streamlit, no db; inputs are never mutated; nothing here raises. No dollar signs
or bold markers in any string it builds (the renderers interpolate them as markdown / HTML).
"""
from __future__ import annotations

import math

import pandas as pd

from stock_analyzer import buy_check_state
from stock_analyzer.constants import PORTFOLIO_RISK_UNMEASURED_MAX_PCT

# Float tolerance only (a share of exactly the cap must count as at the cap even after a
# float sum such as 6.1 + 3.9); not a decision value. Same as risk_window._SHARE_EPS.
_SHARE_EPS = 1e-9


# ── helpers ──────────────────────────────────────────────────────────────────
def _num(v) -> "float | None":
    """A finite float, else None (None / NaN / inf / bool / non-numeric)."""
    try:
        if v is None or isinstance(v, bool):
            return None
        f = float(v)
        return f if math.isfinite(f) else None
    except Exception:
        return None


def _rows(holdings_rows) -> "list | None":
    """The holdings as a list of rows, else None."""
    if holdings_rows is None:
        return None
    if hasattr(holdings_rows, "to_dict") and hasattr(holdings_rows, "columns"):
        return holdings_rows.to_dict("records")
    if isinstance(holdings_rows, (list, tuple)):
        return list(holdings_rows)
    return None


def _risk_get(port_risk, key):
    """`port_risk[key]`, None when `port_risk` is None / not a dict / lacks the key (the
    offline sentinel is kept, never collapsed to an empty container)."""
    return port_risk.get(key) if isinstance(port_risk, dict) else None


def _join(names) -> str:
    """"A", "A and B", "A, B and C"."""
    t = list(names)
    if len(t) <= 1:
        return "".join(t)
    return ", ".join(t[:-1]) + " and " + t[-1]


def _cap_text() -> str:
    return f"{PORTFOLIO_RISK_UNMEASURED_MAX_PCT:.0f}"


# ── the numbers ──────────────────────────────────────────────────────────────
def priced_value(port_df) -> "float | None":
    """The priced frame's total `Market Value`, or None when the frame has no usable
    column or the total is not finite or not above zero. Never raises."""
    try:
        if port_df is None or not hasattr(port_df, "columns") or "Market Value" not in port_df.columns:
            return None
        total = _num(pd.to_numeric(port_df["Market Value"], errors="coerce").sum())
        return total if total is not None and total > 0 else None
    except Exception:
        return None


def _unpriced_names(unpriced) -> "list | None":
    """Sorted upper-cased tickers of an `unpriced` map, or None when it isn't a map."""
    if not isinstance(unpriced, dict):
        return None
    return sorted({str(t).strip().upper() for t in unpriced} - {"", "NAN"})


def estimate(holdings_rows, unpriced, priced_value) -> "dict | None":
    """{"pct", "names", "unknown"} for the holdings the priced frame left out.

    `unpriced` is `buy_check_state.fit_state(...)["unpriced"]` ({TICKER: sector}); None
    returns None (the book wasn't read as ready, so the fit hold already speaks); `{}`
    returns pct 0.0 with no names. `holdings_rows` takes the shapes `unpriced_holdings`
    does (a list of dicts, or a frame); shares come from `Shares` / `shares`, cost from
    `Avg Cost ($)` / `avg_cost`. `pct` = sum(shares x cost) / (priced value + that sum) x
    100 over the unpriced names: an estimate, labelled so. A name whose shares or cost
    can't be used (missing, not finite, not above zero), a ticker string row (no cost),
    or any name when `priced_value` is None or not above zero, goes to `unknown`, and then
    `pct` is None. Never raises: a failure reads every name unknown."""
    names = None
    try:
        names = _unpriced_names(unpriced)
        if names is None:
            return None
        if not names:
            return {"pct": 0.0, "names": [], "unknown": []}
        wanted = set(names)
        lots: dict = {}
        rows = _rows(holdings_rows)
        for r in (rows if rows is not None else []):
            if not isinstance(r, dict):
                continue
            raw_tk = r["Ticker"] if "Ticker" in r else r.get("ticker")
            tk = str(raw_tk).strip().upper() if raw_tk is not None else ""
            if tk not in wanted:
                continue
            shares = _num(r["Shares"] if "Shares" in r else r.get("shares"))
            cost = _num(r["Avg Cost ($)"] if "Avg Cost ($)" in r else r.get("avg_cost"))
            lots.setdefault(tk, []).append((shares, cost))
        pv = _num(priced_value)
        known_pv = pv is not None and pv > 0
        total = 0.0
        unknown: list = []
        for tk in names:
            tk_lots = lots.get(tk)
            if not tk_lots or not known_pv:
                unknown.append(tk)
                continue
            value = 0.0
            usable = True
            for sh, c in tk_lots:
                if sh is None or sh <= 0 or c is None or c <= 0:
                    usable = False
                    break
                value += sh * c
            if usable:
                total += value
            else:
                unknown.append(tk)
        if unknown:
            return {"pct": None, "names": names, "unknown": unknown}
        return {"pct": total / (pv + total) * 100.0, "names": names, "unknown": []}
    except Exception:
        if names:
            return {"pct": None, "names": names, "unknown": list(names)}
        return None


def combined_unmeasured(coverage, est) -> "float | None":
    """The share of the WHOLE book that isn't measured: the young share
    (`coverage["unmeasured_pct"]`, judged on the priced denominator) rescaled onto the
    book that includes the unpriced estimate, plus the estimate:
    young x (1 - pct/100) + pct. None when either side is unknown (coverage not a dict,
    its share missing or not finite, or `est["pct"]` None). Never raises."""
    try:
        if not isinstance(coverage, dict) or not isinstance(est, dict):
            return None
        young = _num(coverage.get("unmeasured_pct"))
        pct = _num(est.get("pct"))
        if young is None or pct is None:
            return None
        return young * (1.0 - pct / 100.0) + pct
    except Exception:
        return None


def _young_share(coverage) -> "float | None":
    """The young share (`coverage["unmeasured_pct"]`) as a finite float, else None
    (coverage not a dict, the key missing or not finite)."""
    return _num(coverage.get("unmeasured_pct")) if isinstance(coverage, dict) else None


def over_cap(coverage, est) -> bool:
    """THE predicate the disclosure and G-06 both read: is more of the book unmeasured
    than `PORTFOLIO_RISK_UNMEASURED_MAX_PCT`, with an unpriced holding in play?

    True when `est` has names AND any of: `unknown` is non-empty, the combined share is
    unknown (coverage missing, or its share not a number), or the combined share is above
    the cap (inclusive at the cap, like `risk_window`: at-cap is still measured, with a
    float tolerance). False when there are no names or `est` is None (then `fit_state` is
    not ready and G-06 already holds as `fit_unknown`). Never raises; an error reads True."""
    try:
        if not isinstance(est, dict) or not est.get("names"):
            return False
        if est.get("unknown"):
            return True
        combined = combined_unmeasured(coverage, est)
        if combined is None:
            return True
        return combined > PORTFOLIO_RISK_UNMEASURED_MAX_PCT + _SHARE_EPS
    except Exception:
        return True


# ── the G-06 producer ────────────────────────────────────────────────────────
_UNKNOWN_FIT = {"state": buy_check_state.FIT_UNKNOWN, "unpriced_sectors": None, "unpriced": None}


def _estimate_for(fs, held_rows, port_df, cost_rows) -> "dict | None":
    """The estimate for a READY fit state with unpriced holdings, else None."""
    if not isinstance(fs, dict) or fs.get("state") != buy_check_state.FIT_READY:
        return None
    unpriced = fs.get("unpriced")
    if not isinstance(unpriced, dict) or not unpriced:
        return None
    return estimate(cost_rows if cost_rows is not None else held_rows, unpriced,
                    priced_value(port_df))


def book_estimate(held_rows, port_df, *, cost_rows=None) -> "dict | None":
    """The unpriced-share estimate for a book, or None when it isn't a ready book with an
    unpriced holding (nothing to disclose). Same inputs `beta_fit` reads. Never raises."""
    try:
        return _estimate_for(buy_check_state.fit_state(held_rows, port_df),
                             held_rows, port_df, cost_rows)
    except Exception:
        return None


def beta_fit(port_risk, held_rows, port_df, *, cost_rows=None) -> dict:
    """{"portfolio_beta", "fit_state", "beta_unpriced"}: the pair every G-06 consumer takes,
    from the ONE place that builds it (Home's Brief, the Watchlist, Analysis, the redeploy
    buy check, the cron picks and Watchlist lanes).

    `portfolio_beta` is `port_risk["beta"]` (None = unread) and `fit_state` is
    `buy_check_state.fit_state(held_rows, port_df)`, both as before. Only when the beta is
    readable, the fit is ready and a holding is unpriced is the unpriced share estimated
    (`cost_rows` supplies the shares and cost when `held_rows` are bare ticker strings; the
    NAME set always comes from `held_rows` / `port_df`). When `over_cap`, `portfolio_beta`
    is blanked to None and `beta_unpriced` is {"names", "unknown", "pct", "combined_pct"};
    otherwise `beta_unpriced` is None. `fit_state` is never modified and `port_risk` never
    mutated. Any exception blanks the beta (fails closed). Never raises."""
    try:
        pb = buy_check_state.beta_or_none(_risk_get(port_risk, "beta"))
        fs = buy_check_state.fit_state(held_rows, port_df)
    except Exception:
        return {"portfolio_beta": None, "fit_state": dict(_UNKNOWN_FIT), "beta_unpriced": None}
    unpriced_info = None
    try:
        if (pb is not None and isinstance(fs, dict)
                and fs.get("state") == buy_check_state.FIT_READY and fs.get("unpriced")):
            est = _estimate_for(fs, held_rows, port_df, cost_rows)
            coverage = _risk_get(port_risk, "coverage")
            if est is None or over_cap(coverage, est):
                pb = None
                est_ok = isinstance(est, dict)
                unpriced_info = {
                    "names": list(est["names"]) if est_ok else sorted(fs["unpriced"]),
                    "unknown": list(est["unknown"]) if est_ok else [],
                    "pct": est["pct"] if est_ok else None,
                    "combined_pct": combined_unmeasured(coverage, est),
                }
    except Exception:
        pb = None
        unpriced_info = None
    return {"portfolio_beta": pb, "fit_state": fs, "beta_unpriced": unpriced_info}


# ── the words ────────────────────────────────────────────────────────────────
def disclosure(coverage, est, *, measured: bool = True) -> "str | None":
    """The caption beside `risk_window.display_note` on Home and Risk Analysis, or None
    when no holding is unpriced (or `est` is None).

    `measured` True (the book's risk WAS measured, on the priced part): "Portfolio risk is
    measured on the priced part of the book (about N%). NAME couldn't be priced; its weight,
    estimated from cost, is about P%." plus, when `over_cap`, one of three sentences by the
    young share: above zero "Together with holdings too new to measure, more of the book is
    unmeasured than the C% limit, ..."; zero "That is more of the book than the C% limit
    allows to go unmeasured, ..."; unreadable "The share of holdings too new to measure
    couldn't be read, ...", each ending "so treat beta and volatility as incomplete." A name
    whose cost can't be read gets a line saying its weight can't be estimated instead (fail
    closed); only the names in `est["unknown"]` are called cost-unreadable. `measured` False (the risk build itself said it
    can't be measured; `risk_window.display_note` already says why) keeps only the NAME / weight
    sentence. Never raises."""
    try:
        if not isinstance(est, dict) or not est.get("names"):
            return None
        names = _join(est["names"])
        plural = len(est["names"]) > 1
        its_weight = "their weight" if plural else "its weight"
        pct = _num(est.get("pct"))
        if pct is None:
            _unk = est.get("unknown")
            _unk = set(_unk) if isinstance(_unk, (list, tuple, set)) else set()
            unknown = [t for t in est["names"] if t in _unk]
            if not unknown:
                # The names' costs were fine; the priced part's value couldn't be read.
                reason = (f"{names} couldn't be priced, and the priced part's value couldn't "
                          "be read, so the unpriced weight can't be estimated")
            elif len(unknown) == len(est["names"]):
                reason = (f"{names} couldn't be priced, and "
                          f"{'their costs' if plural else 'its cost'} couldn't be read, so "
                          f"{its_weight} can't be estimated")
            else:
                reason = (f"{names} couldn't be priced, and the "
                          f"{'costs' if len(unknown) > 1 else 'cost'} of {_join(unknown)} "
                          f"couldn't be read, so {its_weight} can't be estimated")
            if not measured:
                return reason + "."
            return ("Portfolio risk is measured on the priced part of the book. "
                    + reason + "; treat beta and volatility as incomplete.")
        weight = (f"{names} couldn't be priced; {its_weight}, "
                  f"estimated from cost, is about {pct:.1f}%.")
        if not measured:
            return weight
        text = (f"Portfolio risk is measured on the priced part of the book "
                f"(about {100.0 - pct:.0f}%). {weight}")
        if over_cap(coverage, est):
            young = _young_share(coverage)
            if young is None:
                text += (" The share of holdings too new to measure couldn't be read, so "
                         "treat beta and volatility as incomplete.")
            elif young > 0:
                text += (f" Together with holdings too new to measure, more of the book is "
                         f"unmeasured than the {_cap_text()}% limit, so treat beta and "
                         "volatility as incomplete.")
            else:
                text += (f" That is more of the book than the {_cap_text()}% limit allows to "
                         "go unmeasured, so treat beta and volatility as incomplete.")
        return text
    except Exception:
        return None


def sell_note(est, coverage=None) -> "str | None":
    """The sell-side line for a card whose beta was measured on the priced part of the
    book: "Measured on about X% of the book; NAME couldn't be priced." X is 100 minus the
    unpriced estimate; when `coverage` is given, X is 100 minus `combined_unmeasured`
    (the young holdings the risk window left out count too), and when the young share is
    above zero the line ends "..., and holdings too new to measure are left out." A name
    whose cost can't be read, or a `coverage` whose combined share can't be read, has no X:
    "Measured on the priced part of the book; ...". None when no holding is unpriced.
    Never raises."""
    try:
        if not isinstance(est, dict) or not est.get("names"):
            return None
        names = _join(est["names"])
        pct = _num(est.get("pct"))
        left_out = f"{names} couldn't be priced."
        if coverage is None:
            if pct is None:
                return f"Measured on the priced part of the book; {left_out}"
            return f"Measured on about {100.0 - pct:.0f}% of the book; {left_out}"
        combined = combined_unmeasured(coverage, est)
        if pct is None or combined is None:
            return f"Measured on the priced part of the book; {left_out}"
        young = _young_share(coverage)
        if young is not None and young > 0:
            left_out = f"{names} couldn't be priced, and holdings too new to measure are left out."
        return f"Measured on about {100.0 - combined:.0f}% of the book; {left_out}"
    except Exception:
        return None

"""📈 Analysis withholds the size on a portfolio-fit hold (Batch 4b, AnalysisSizesHeld;
docs/plans/analysis-sizes-held-4b-spec.md, owner Batch 4 plan Q1 2026-11-29).

For a NOT-HELD Buy / Strong Buy the page runs `entry_eligibility.analysis_entry_decision`
(stale / tone / macro / news / earnings / journal). The 📋 Watchlist's portfolio-fit
holds (G-05 sector cap, an unknown or unpriced sector, G-06 beta, fit / beta that
couldn't be checked) come from `watchlist_advisor._portfolio_risk_gate`, which Analysis
never called: the size printed beside a red "Sector cap" tile or a G-06 breach. This
module applies the SAME function (through `watchlist_advisor.portfolio_fit_hold`, parity
by construction) to an Analysis decision:

  portfolio_ctx(sctx, beta_fit)   the Watchlist-shaped fit context for one ticker
  hold(gate, ...)                 a hard gate result -> the plain-text Analysis hold
  apply(decision, ...)            the decision with a fit hold applied (a NEW dict)
  apply_group(decision, ...)      the same for the correlated-group cap (ClusterWeightUncapped C2b)

Only a HARD gate result holds (soft concerns change nothing). Only a not-held name's
decision (`entry_checked` True) on a readable book (`holdings_state` "ready" / "flat")
is touched; a held name's add (Grow Today's call, F-310), a sold-today / unpriced-self /
holdings-unknown decision and every non-Buy verdict stay as they are. A failed fit check
withholds (fails CLOSED).

Pure: no clock, no streamlit, no I/O; inputs are never mutated; nothing here raises. Every
threshold is formatted from `constants.py`. No text contains a dollar sign or a bold
marker (`analysis_hold_banner` interpolates them into raw HTML through `safe_html`).
"""
from __future__ import annotations

from stock_analyzer import beta_fit_gate, buy_check_state, redeploy_buy_check, sector_unpriced
from stock_analyzer import group_cap, group_cap_surfaces
from stock_analyzer import watchlist_advisor
from stock_analyzer.asset_type import ASSET_TYPE_ETF
from stock_analyzer.constants import (
    PORTFOLIO_BETA_CEILING, SECTOR_CEILING, TICKER_BETA_CRITICAL,
)

CHECK_FIT_FAILED = "fit_check_failed"

_FIT_FAILED = {
    "check": CHECK_FIT_FAILED,
    "reason": "the portfolio-fit check couldn't run",
    "clears_when": "the page reloads",
    "gate_value": None,
}

# The Analysis banner reads "Clears when: {clears_when}.", so a clear condition here
# is a bare condition ("{Sector} is back under 35% of your book"), never "when ...".
_CLEARS_BETA_UNKNOWN = "at the next 🏠 Home build that can read it"
_CLEARS_FIT_UNKNOWN = "at the next 🏠 Home build that can read them"
_CLEARS_SECTOR_UNKNOWN = "its sector can be identified"


# An ETF's fit hold is the beta leg only (what 🏠 Grow Today applies to a fund pick), so
# its banner names Grow Today, not the Watchlist (whose sector legs a fund never meets).
_ETF_SAME_CHECK = "🏠 Grow Today applies the same check to fund picks."


def _plain(text) -> str:
    """No dollar sign and no bold marker survives into a text."""
    return str(text if text is not None else "").replace("**", "").replace("$", "").strip()


def _no_stop(text) -> str:
    """A reason without its trailing full stop (the banner adds its own)."""
    t = _plain(text)
    return t[:-1].rstrip() if t.endswith(".") else t


def _failed() -> dict:
    return dict(_FIT_FAILED)


def _state(beta_fit) -> dict:
    fs = beta_fit.get("fit_state") if isinstance(beta_fit, dict) else None
    if isinstance(fs, dict):
        return fs
    return {"state": buy_check_state.FIT_UNKNOWN, "unpriced_sectors": None, "unpriced": None}


def portfolio_ctx(sctx, beta_fit) -> dict:
    """The Watchlist-shaped context for `watchlist_advisor._portfolio_risk_gate`, from a
    `sector_fit.sector_gate_context` result and `redeploy_buy_check.beta_fit_inputs(...)`.

    `sector_of_ticker` is the sector when classified else "" (as the Watchlist builds
    it). `fit_state` is always present, so the "couldn't be checked" abstentions are
    live; an unreadable `beta_fit` reads as an unknown fit. No high-alert / Grow Today
    sector keys: those are soft concerns, which change nothing here. Never raises."""
    try:
        s = sctx if isinstance(sctx, dict) else {}
        classified = bool(s.get("classified", False))
        sector = s.get("sector")
        weight = s.get("weight_pct")
        return {
            "sector_of_ticker": (str(sector) if classified and sector else ""),
            "sector_weight_pct": 0.0 if weight is None else weight,
            "sector_classified": classified,
            "sector_label_source": s.get("label_source"),
            "sector_provider_label": s.get("provider_label"),
            "portfolio_beta": beta_fit.get("portfolio_beta") if isinstance(beta_fit, dict) else None,
            "fit_state": _state(beta_fit),
        }
    except Exception:
        return {"sector_of_ticker": "", "sector_weight_pct": 0.0, "sector_classified": False,
                "portfolio_beta": None,
                "fit_state": {"state": buy_check_state.FIT_UNKNOWN,
                              "unpriced_sectors": None, "unpriced": None}}


def hold(gate, *, sector, portfolio_beta, ticker_beta, unpriced) -> "dict | None":
    """A hard `_portfolio_risk_gate` result as the Analysis hold
    ``{"check", "reason", "clears_when", "gate_value"}`` (plain text), else None.

    `check` is "fit_" + the gate's kind (kinds already starting "fit_" keep their name):
    fit_sector, fit_sector_unknown, fit_beta, fit_unknown, fit_unpriced, fit_beta_unknown.
    A hard kind this module doesn't know still holds, with the gate's own reason (fails
    CLOSED). Never raises: any error reads as `fit_check_failed`."""
    try:
        if not isinstance(gate, dict) or gate.get("severity") != "hard":
            return None
        kind = str(gate.get("kind") or "")
        check = kind if kind.startswith("fit_") else "fit_" + kind
        gv = gate.get("gate_value")
        name = _plain(sector) or "this sector"
        if kind == "sector":
            reason = (f"{name} is already {float(gv):.0f}% of your book, at or above the "
                      f"{SECTOR_CEILING:.0f}% sector cap")
            clears = f"{name} is back under {SECTOR_CEILING:.0f}% of your book"
        elif kind == "sector_unknown":
            reason = "its sector couldn't be classified, so the sector cap couldn't be checked"
            clears = _CLEARS_SECTOR_UNKNOWN
        elif kind == "beta":
            pb = buy_check_state.beta_or_none(portfolio_beta)
            tb = buy_check_state.beta_or_none(gv)
            reason = (f"your book's beta is {pb:.2f} (over {PORTFOLIO_BETA_CEILING:.1f}) and "
                      f"this name's beta is {tb:.2f} (over {TICKER_BETA_CRITICAL:.1f})")
            clears = f"your book's beta is back at or under {PORTFOLIO_BETA_CEILING:.1f}"
        elif kind == "fit_unknown":
            reason = ("your holdings couldn't be loaded or priced, so how it fits your "
                      "book couldn't be checked")
            clears = _CLEARS_FIT_UNKNOWN
        elif kind == "fit_unpriced":
            d = sector_unpriced.decide(sector, unpriced, lane="watchlist")
            if d is not None:
                reason, clears = d["reason"], d["clears_when"]
            else:
                reason, clears = gate.get("reason"), _CLEARS_FIT_UNKNOWN
        elif kind == "beta_unknown":
            # The shared clause already ends "…so the portfolio-beta check couldn't
            # run" when neither beta was read; prefix it only when it doesn't.
            _why = watchlist_advisor.beta_unknown_why(portfolio_beta, ticker_beta)
            reason = (_why if "portfolio-beta check couldn't run" in _why
                      else "the portfolio-beta check couldn't run: " + _why)
            clears = _CLEARS_BETA_UNKNOWN
        else:
            reason = gate.get("reason") or "held by the portfolio-fit check"
            clears = "at the next scan or page load"
        return {"check": check, "reason": _no_stop(reason), "clears_when": _plain(clears),
                "gate_value": gv}
    except Exception:
        return _failed()


def _is_etf(bundle) -> bool:
    """The bundle is a fund (same test as `redeploy_buy_check`). Never raises."""
    try:
        return isinstance(bundle, dict) and bundle.get("asset_type") == ASSET_TYPE_ETF
    except Exception:
        return False


def etf_hold(bundle, beta_fit) -> "dict | None":
    """The hold on a not-held ETF Buy: ONLY the beta leg, the decision 🏠 Grow Today's
    ETF lane applies (`beta_fit_gate.decide` with the book beta and fit state). A fund has
    no provider sector, so the Watchlist's sector legs would hold every fund with a false
    reason. None on PASS. blocked -> `fit_beta` (G-06 wording with both betas); an
    unread beta -> `fit_beta_unknown`; an unreadable fit -> `fit_unknown`. Carries
    `same_check` for the banner. Never raises (an error holds as `fit_check_failed`)."""
    try:
        bf = beta_fit if isinstance(beta_fit, dict) else {}
        t_beta = redeploy_buy_check.bundle_beta(bundle)
        pb = bf.get("portfolio_beta")
        d = beta_fit_gate.decide(port_beta=pb, ticker_beta=t_beta,
                                 fit_state=bf.get("fit_state"))
        if d.get("state") == beta_fit_gate.STATE_PASS:
            return None
        kind = d.get("kind") if d.get("kind") in ("beta", "beta_unknown") else "fit_unknown"
        fit = hold({"severity": "hard", "kind": kind, "gate_value": d.get("gate_value")},
                   sector=None, portfolio_beta=pb, ticker_beta=t_beta, unpriced=None)
    except Exception:
        fit = _failed()
    if isinstance(fit, dict):
        fit["same_check"] = _ETF_SAME_CHECK
    return fit


def apply(decision, *, ticker, bundle, sctx, beta_fit, holdings_state) -> dict:
    """The decision with the Watchlist's hard portfolio-fit holds applied (a NEW dict).

    Acts only when ``decision["entry_checked"]`` is True (a not-held Buy) and
    `holdings_state` is "ready" or "flat" (an "unknown" book already withholds every
    size); anything else comes back unchanged (a copy). On a hard fit hold:
      * the decision was offering a size -> `offer_size` False, `hold` = the fit hold,
        `holds` = [the fit hold], `reason_if_no_size` = its reason;
      * it was already held -> the fit hold joins `holds` (the banner lists it under
        "Also:"); the binding hold is unchanged.
    A failed check (any exception) withholds with `fit_check_failed`. A fund (ETF bundle)
    meets only the beta leg (`etf_hold`), never the Watchlist's sector legs. Never raises."""
    if not isinstance(decision, dict):
        return decision
    out = dict(decision)
    for _k in ("holds", "unchecked", "passed"):
        v = out.get(_k)
        if isinstance(v, list):
            out[_k] = list(v)
    try:
        if out.get("entry_checked") is not True or holdings_state not in ("ready", "flat"):
            return out
        if _is_etf(bundle):
            fit = etf_hold(bundle, beta_fit)
        else:
            ctx = portfolio_ctx(sctx, beta_fit)
            t_beta = redeploy_buy_check.bundle_beta(bundle)
            gate = watchlist_advisor.portfolio_fit_hold(t_beta, ctx, ticker)
            if gate is None:
                return out
            fit = hold(gate, sector=ctx["sector_of_ticker"] or None,
                       portfolio_beta=ctx["portfolio_beta"], ticker_beta=t_beta,
                       unpriced=ctx["fit_state"].get("unpriced"))
    except Exception:
        fit = _failed()
        if _is_etf(bundle):
            fit["same_check"] = _ETF_SAME_CHECK
    if fit is None:
        return out
    prior = out.get("holds")
    prior = list(prior) if isinstance(prior, (list, tuple)) else []
    if out.get("offer_size") is True:
        out["offer_size"] = False
        out["hold"] = fit
        out["holds"] = [fit]
        out["reason_if_no_size"] = fit["reason"]
    else:
        out["holds"] = prior + [fit]
    return out


# The banner's "same check" line for a group hold: a stock meets it on 📋 Watchlist and in
# 🏠 Grow Today; a fund only in Grow Today (a fund never reaches the Watchlist's Enter Now step).
_GROUP_SAME_CHECK = "📋 Watchlist and 🏠 Grow Today apply the same check."


def apply_group(decision, *, ticker, candidate, group_read) -> dict:
    """The decision with the correlated-group cap applied as the LAST step (a NEW dict).

    A no-op (the decision as given) unless a size is on offer (``offer_size`` True: an earlier
    hold stands untouched, the group step never runs behind it) and a read is wired
    (`group_read` not None). `candidate` is the ticker's held_data-shaped bundle (its close
    frame decides which holdings it moves with; a longer history than the page's gives more
    daily returns). A CLEAR decision comes back as a copy that only gains `group_room` (the
    `group_cap.room_stamp` the post-trade room reads). Otherwise a copy with `offer_size` False
    and a hold shaped like the fit holds ({"check", "reason", "clears_when", "gate_value"}):
    `check` is "group" (a firm hold, gate_value = the group's weight) or "group_unmeasured" /
    "group_unread" (no decision); `reason` is the decision's text without its lead, so the
    banner reads "Not an entry today — held: {reason}" and "Clears when: {clears_when}.".
    The returned copy (CLEAR or held) also carries `group_decision` (A8 C1-a): the
    `group_cap_surfaces.decide_for` dict, or None when the step raised. The key is also set by
    `note_group` behind an earlier hold (always a dict there, never None); absent = neither step ran.
    Any exception withholds with `fit_check_failed`. Never raises."""
    if not isinstance(decision, dict) or group_read is None or decision.get("offer_size") is not True:
        return decision
    etf = _is_etf(candidate)
    try:
        d = group_cap_surfaces.decide_for(group_read, ticker, candidate)
        if d["decision"] == group_cap.CLEAR:
            # ClusterWeightUncapped C5c: a CLEAR decision carries the group stamp the post-trade room
            # reads (`cap_room.meta_of`); nothing else about it changes. A copy, never the input.
            cleared = dict(decision)
            for _k in ("holds", "unchecked", "passed"):
                v = cleared.get(_k)
                if isinstance(v, list):
                    cleared[_k] = list(v)
            cleared["group_room"] = group_cap.room_stamp(
                d, group_read.get("as_of") if isinstance(group_read, dict) else None)
            # A8 C1-a: the decision itself rides along, so the report states the group's call
            # (three-state: key absent = the step didn't run, None = it couldn't, dict = it ran).
            cleared["group_decision"] = d
            return cleared
        hold_ = {"check": d["check"], "reason": _no_stop(group_cap_surfaces.clause(d)),
                 "clears_when": _plain(d["clears_when"]), "gate_value": d.get("lo")}
        d_out = d
    except Exception:
        hold_ = _failed()
        d_out = None
    hold_["same_check"] = _ETF_SAME_CHECK if etf else _GROUP_SAME_CHECK
    out = dict(decision)
    for _k in ("holds", "unchecked", "passed"):
        v = out.get(_k)
        if isinstance(v, list):
            out[_k] = list(v)
    out["offer_size"] = False
    out["hold"] = hold_
    out["holds"] = [hold_]
    out["reason_if_no_size"] = hold_["reason"]
    out["group_decision"] = d_out
    return out


def also_hold(d) -> "dict | None":
    """The "Also:" entry for a correlated-group decision `d` behind an earlier hold (GroupCapUnnamed
    BehindHold C1): None for a CLEAR decision; else a hold-shaped dict ({"check", "reason",
    "clears_when", "gate_value"}) worded by the SAME text path `apply_group` uses for its hold
    (`_no_stop(clause(d))`, `_plain(d["clears_when"])`), so the two can never differ. A firm HELD
    decision carries `gate_value` = the group's weight; an unmeasured / unread one carries None.
    A non-dict, or a decision with no clause, reads as the unread decision (`group_unread`, never
    `fit_check_failed`: `research_report._r_fit` keys on that). Never a size, never binding. Never
    raises."""
    try:
        if isinstance(d, dict) and d.get("decision") == group_cap.CLEAR:
            return None
        c = group_cap_surfaces.clause(d) if isinstance(d, dict) else None
        if isinstance(d, dict) and isinstance(c, str) and c and d.get("check") and d.get("clears_when"):
            return {"check": d["check"], "reason": _no_stop(c), "clears_when": _plain(d["clears_when"]),
                    "gate_value": d.get("lo") if d.get("decision") == group_cap.HELD else None}
    except Exception:
        pass
    u = group_cap._unread_decision(None, group_cap._DIDNT_COMPLETE)
    return {"check": u["check"], "reason": _no_stop(group_cap_surfaces.clause(u)),
            "clears_when": _plain(u["clears_when"]), "gate_value": None}


def note_group(decision, *, ticker, candidate, group_read) -> dict:
    """The correlated-group cap's call joins the "Also:" list of a not-held Buy an EARLIER check
    already holds (GroupCapUnnamedBehindHold C1; owner 2026-12-28 U1 = A). A NEW dict; the input is
    never mutated. A no-op (the decision as given) unless a read is wired (`group_read` not None),
    the name isn't sized (``offer_size`` not True: `apply_group` owns that case) and an entry check
    stands with a binding hold (``entry_checked`` True, ``hold`` a dict), and `group_decision` isn't
    already set. Then the `group_cap_surfaces.decide_for` dict is stored as `group_decision` (a
    failed step stores the unread decision, NEVER None: None would make `research_report._r_fit`
    read a real `fit_check_failed` hold as a pass) and, unless CLEAR, `also_hold(d)` is appended
    to `holds`. `offer_size`, `hold`, `reason_if_no_size`, `group_room` and the binding hold's
    `clears_when` are never touched. Never raises."""
    if (not isinstance(decision, dict) or group_read is None or "group_decision" in decision
            or decision.get("offer_size") is True or not isinstance(decision.get("hold"), dict)
            or decision.get("entry_checked") is not True):
        return decision
    try:
        d = group_cap_surfaces.decide_for(group_read, ticker, candidate)
        if not isinstance(d, dict):
            raise ValueError("no group decision")
    except Exception:
        d = group_cap._unread_decision(group_cap._norm(ticker), group_cap._DIDNT_COMPLETE)
    out = dict(decision)
    for _k in ("holds", "unchecked", "passed"):
        v = out.get(_k)
        if isinstance(v, list):
            out[_k] = list(v)
    h = also_hold(d)
    if h is not None:
        prior = out.get("holds")
        out["holds"] = (list(prior) if isinstance(prior, (list, tuple)) else []) + [h]
    out["group_decision"] = d
    return out

"""The largest correlated group, read for the 🏠 Home notices (N1 C6).

One question, answered with a state the caller can render without deciding
anything: "which holdings move together, and how much of the book is that?"
Nothing here gates, resizes or reorders a recommendation. The app has no cap on a correlated
group yet, and the cluster text says so as a decision ("No group decision: ...", batch 1d,
AwarenessOnlyText), not as a disclaimer; the cap itself is ClusterWeightUncapped B / C.

Why a new module instead of the 🕸 tab's own call: that tab reads
`portfolio_intelligence.correlation_clusters`, which returns `[]` on ANY
exception, counts a holding missing from the weights as 0 and lets a NaN weight
poison the sum. A Home line built on it would say "no group" when the truth is
"couldn't measure" and would understate a group's weight. So this module:

  * never reads `[]` as "none" until the matrix is measured (not withheld, not
    all-NaN) and a cross-check agrees (no pair at or over the line while the
    clusters came back empty);
  * recomputes the combined weight STRICTLY (None, never 0.0, when any member's
    weight is missing / NaN / non-numeric or the weights are not a mapping);
  * says "none" as a finding only when `portfolio.correlation_claim_verified`
    holds AND no holding was left out of the matrix; otherwise it names what is
    unmeasured and says the reading isn't verified.

Membership and average correlation come from `correlation_clusters` with its
DEFAULT thresholds, so the group is the same one the 🕸 tab shows. The tier is
the tab's own (`danger` when any link in the group is at or over
CORR_DANGER_PAIRS_THRESHOLD, else `warning`).

Pure: pandas / numpy / constants and the sibling pure modules only. No clock,
no streamlit, no db. Never raises.
"""
from __future__ import annotations

import math
import numbers
from collections.abc import Mapping

import numpy as np
import pandas as pd

from stock_analyzer import corr_window, portfolio_intelligence
from stock_analyzer.constants import CORR_HIGH_PAIRS_THRESHOLD, SECTOR_CEILING
from stock_analyzer.portfolio import correlation_claim_verified

_HEAD = "🕸 Largest correlated group:"

# Short reasons for the unmeasured state (plain text, no tickers).
_R_NO_DATA = "correlation data didn't load"
_R_ALL_NAN = "the correlations couldn't be computed from the price data"
_R_CROSS = "the group check disagreed with the pair data"
_R_ERROR = "the group check didn't complete"


def _unmeasured(reason: str) -> dict:
    return {"state": "unmeasured", "reason": reason}


# ── helpers ──────────────────────────────────────────────────────────────────
def _real(x) -> bool:
    """True for a finite real number that is not a bool."""
    try:
        return (
            not isinstance(x, (bool, np.bool_))
            and isinstance(x, numbers.Real)
            and math.isfinite(float(x))
        )
    except Exception:
        return False


def _combined_weight(tickers, weights):
    """Sum of the members' weights (1 dp, summed in sorted order like the 🕸
    tab), or None when `weights` is not a mapping or ANY member's weight is
    missing / None / NaN / non-numeric. Never 0.0 for an unknown weight."""
    if not isinstance(weights, Mapping):
        return None
    total = 0.0
    for t in tickers:
        if t not in weights:
            return None
        v = weights[t]
        if not _real(v):
            return None
        total += float(v)
    return round(total, 1)


def _off_diagonal(corr_df) -> list[tuple]:
    """[(t1, t2, value)] over the upper triangle (the pairs correlation_clusters
    walks), skipping NaN. Raises on a non-numeric cell (caller treats it as
    unmeasured)."""
    out = []
    tickers = corr_df.index.tolist()
    for i, t1 in enumerate(tickers):
        for t2 in tickers[i + 1:]:
            if t1 not in corr_df.columns or t2 not in corr_df.columns:
                continue
            v = float(corr_df.loc[t1, t2])
            if not math.isnan(v):
                out.append((t1, t2, v))
    return out


def _strongest(corr_df, members):
    best = None
    for i, t1 in enumerate(members):
        for t2 in members[i + 1:]:
            try:
                v = float(corr_df.loc[t1, t2])
            except Exception:
                continue
            if math.isnan(v):
                continue
            if best is None or v > best["corr"]:
                best = {"pair": (t1, t2), "corr": v}
    return best


def _shortest(coverage, members):
    """{"ticker", "n_returns"} for the member with the fewest daily returns
    (coverage lengths are CLOSES, so returns = closes - 1), or None when the
    lengths are missing / unreadable for every member."""
    lengths = coverage.get("lengths") if isinstance(coverage, dict) else None
    if not isinstance(lengths, dict):
        return None
    best = None
    for t in sorted(members):
        n = lengths.get(t)
        if not _real(n) or n < 1:
            continue
        if best is None or int(n) < best[1]:
            best = (t, int(n))
    return None if best is None else {"ticker": best[0], "n_returns": best[1] - 1}


def _withheld_reason(coverage) -> str:
    need = corr_window.need_of(coverage)
    n = coverage.get("n_obs") if isinstance(coverage, dict) else None
    if _real(n) and int(n) == 0:
        return "fewer than 2 holdings have enough price history to pair"
    if _real(n):
        n = int(n)
        return f"only {n} shared daily return{'' if n == 1 else 's'}, {need} needed"
    return f"too few shared daily returns, {need} needed"


def _is_empty_matrix_not_applicable(coverage) -> bool:
    """Matrix empty AND the coverage itself says fewer than 2 holdings have
    prices with nothing left out."""
    if not isinstance(coverage, dict):
        return False
    nt = coverage.get("n_tickers")
    if isinstance(nt, bool) or not isinstance(nt, numbers.Integral) or int(nt) >= 2:
        return False
    return not corr_window.raw_left_out(coverage)


# ── the read ─────────────────────────────────────────────────────────────────
def largest_cluster_read(corr_df, weights, corr_coverage, corr_unchecked) -> dict:
    """The largest correlated group among the held names, as a state dict.

    States (see the module doc):
      unmeasured      {"state", "reason"}: never reads as "no group".
      not_applicable  {"state"}: fewer than two holdings have prices.
      none_verified   {"state"}: no pair at the line and the claim is verified.
      none_unverified {"state", "left_out", "unchecked_rest", "unchecked_unknown",
                       "sample_unknown", "need"}: no pair at the line, but a
                       holding is unmeasured or the sample/unchecked list is unknown.
      cluster         {"state", "tickers", "combined_weight_pct" (None = unknown),
                       "weight_unknown", "avg_corr", "tier", "strongest",
                       "shortest", "left_out", "unchecked_rest",
                       "unchecked_unknown", "sample_unknown", "need", "others"}.
    Never raises (any exception reads as unmeasured)."""
    try:
        if not isinstance(corr_df, pd.DataFrame):
            return _unmeasured(_R_NO_DATA)

        if corr_df.empty:
            if not isinstance(corr_coverage, dict):
                return _unmeasured(_R_NO_DATA)
            if _is_empty_matrix_not_applicable(corr_coverage):
                return {"state": "not_applicable"}
            view = corr_window.view_state(corr_df, corr_coverage, corr_unchecked)
            if view["state"] == "withheld":
                return _unmeasured(_withheld_reason(corr_coverage))
            return _unmeasured(_R_NO_DATA)

        view = corr_window.view_state(corr_df, corr_coverage, corr_unchecked)
        if view["state"] == "withheld":
            return _unmeasured(_withheld_reason(corr_coverage))

        pairs = _off_diagonal(corr_df)
        if not pairs:
            return _unmeasured(_R_ALL_NAN)

        try:
            clusters = portfolio_intelligence.correlation_clusters(corr_df)
        except Exception:
            return _unmeasured(_R_ERROR)
        if not isinstance(clusters, list):
            return _unmeasured(_R_ERROR)
        if not clusters and any(v >= CORR_HIGH_PAIRS_THRESHOLD for _a, _b, v in pairs):
            return _unmeasured(_R_CROSS)

        items = corr_window.left_out_items(corr_coverage)
        rest = view.get("unchecked_rest")
        common = {
            "left_out": [dict(x) for x in items],
            "unchecked_rest": list(rest) if isinstance(rest, list) else [],
            "unchecked_unknown": rest is None,
            "sample_unknown": view["state"] == "unknown",
            "need": corr_window.need_of(corr_coverage),
        }

        if not clusters:
            verified = (
                correlation_claim_verified(corr_unchecked, corr_coverage)
                and not items
                and view["state"] == "full"
            )
            if verified:
                return {"state": "none_verified"}
            return dict(common, state="none_unverified")

        groups = []
        for c in clusters:
            members = sorted(c["tickers"])
            groups.append({
                "tickers": members,
                "avg": float(c["avg_internal_corr"]),
                "tier": c["tier"],
                "weight": _combined_weight(members, weights),
            })
        weight_unknown = any(g["weight"] is None for g in groups)
        if weight_unknown:
            # Can't rank by weight: size ordering, and no group states a weight.
            groups.sort(key=lambda g: (-len(g["tickers"]), -g["avg"], tuple(g["tickers"])))
        else:
            groups.sort(key=lambda g: (-g["weight"], -g["avg"], -len(g["tickers"]),
                                       tuple(g["tickers"])))
        top, others = groups[0], groups[1:]
        return dict(
            common,
            state="cluster",
            tickers=top["tickers"],
            combined_weight_pct=None if weight_unknown else top["weight"],
            weight_unknown=weight_unknown,
            avg_corr=top["avg"],
            tier=top["tier"],
            strongest=_strongest(corr_df, top["tickers"]),
            shortest=_shortest(corr_coverage, top["tickers"]),
            others=[
                {"tickers": g["tickers"],
                 "combined_weight_pct": None if weight_unknown else g["weight"]}
                for g in others
            ],
        )
    except Exception:
        return _unmeasured(_R_ERROR)


# ── the text ─────────────────────────────────────────────────────────────────
def _join(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def _names(read: dict, key: str) -> list:
    """read[key] when it is a list, else [] (the text builder only NAMES
    holdings). `None` is not "couldn't check" here: that case is the separate
    `unchecked_unknown` flag, which the text words on its own."""
    v = read.get(key)
    return list(v) if isinstance(v, (list, tuple)) else []


def _unverified_reasons(read: dict) -> list[str]:
    """Clauses naming what is unmeasured; shared by none_unverified and the
    cluster's "could belong" sentence."""
    out = []
    items = _names(read, "left_out")
    if items:
        names = ", ".join(str(x["ticker"]) for x in items)
        try:
            why = corr_window.unconfirmed_reasons(items, need=read.get("need"))
        except Exception:
            why = "its history is too short to measure"
        out.append(f"{names} could belong to one: {why}")
    rest = _names(read, "unchecked_rest")
    if rest:
        out.append(f"{', '.join(str(t) for t in rest)} failed to load price data and could belong to one")
    if read.get("unchecked_unknown"):
        out.append("whether every holding was checked couldn't be confirmed")
    if read.get("sample_unknown"):
        out.append("the number of shared daily returns couldn't be read")
    return out


def _cluster_text(read: dict) -> str:
    names = ", ".join(read["tickers"])
    link = f"linked by pairs at {CORR_HIGH_PAIRS_THRESHOLD:.2f} or more"
    strongest = read.get("strongest")
    if strongest:
        a, b = strongest["pair"]
        link += f"; strongest {a}–{b} {strongest['corr']:.2f}"
    avg = read["avg_corr"]
    w = read.get("combined_weight_pct")
    if w is not None:
        body = f"{names} · {w:.1f}% of holdings value · average correlation {avg:.2f} ({link})"
    else:
        body = (f"{names} move together (average correlation {avg:.2f}; {link}); "
                "their combined weight couldn't be read this run")
    sh = read.get("shortest")
    if sh:
        n = sh["n_returns"]
        body += f" · shortest history: {sh['ticker']}, {n} daily return{'' if n == 1 else 's'}"
    text = f"{_HEAD} {body}."

    others = _names(read, "others")
    if others:
        def _o(g):
            gw = g.get("combined_weight_pct")
            tail = f" ({gw:.1f}% of holdings value)" if gw is not None else ""
            return f"{', '.join(g['tickers'])}{tail}"
        text += f" {'Another group' if len(others) == 1 else 'Other groups'}: {'; '.join(_o(g) for g in others)}."

    # Reading limits, not findings about the group: holdings left out of the
    # matrix (young or failed download) could belong to it.
    notes = []
    unmeasured = ([str(x["ticker"]) for x in _names(read, "left_out")]
                  + [str(t) for t in _names(read, "unchecked_rest")])
    if unmeasured:
        notes.append(f"Not measured: {', '.join(unmeasured)} could belong to this group")
    if read.get("unchecked_unknown"):
        notes.append("Whether every holding was checked couldn't be confirmed")
    if read.get("sample_unknown"):
        notes.append("The number of shared daily returns couldn't be read, so treat this as unconfirmed")
    if notes:
        text += " " + ". ".join(notes) + "."

    text += (
        " No group decision: the app has no cap on correlated groups yet."
        f" Your own override rule uses the {SECTOR_CEILING:g}% sector-cap level."
    )
    return text


def cluster_read_text(read) -> str:
    """Plain text for st.caption (no `$`, no markdown, no HTML). No comparison of
    the group's weight against the sector cap, and no advice: the 35% level is
    named only as the owner's own override rule, in the cluster state. Never
    raises."""
    try:
        state = read.get("state") if isinstance(read, dict) else None
        if state == "cluster":
            return _cluster_text(read)
        if state == "none_verified":
            return (f"{_HEAD} none. No two holdings have a correlation of "
                    f"{CORR_HIGH_PAIRS_THRESHOLD:.2f} or more.")
        if state == "none_unverified":
            reasons = _unverified_reasons(read) or ["some holdings couldn't be confirmed"]
            return ("🕸 No correlated group among the measured holdings, but this "
                    f"isn't verified: {'; '.join(reasons)}.")
        if state == "not_applicable":
            return f"{_HEAD} not applicable, fewer than two priced holdings."
        reason = read.get("reason") if isinstance(read, dict) else None
        reason = reason if isinstance(reason, str) and reason else _R_ERROR
        return (f"{_HEAD} couldn't be measured this run ({reason}). "
                "This is not a finding that no group exists.")
    except Exception:
        return (f"{_HEAD} couldn't be measured this run ({_R_ERROR}). "
                "This is not a finding that no group exists.")

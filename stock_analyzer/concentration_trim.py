"""Gate module: the >18% Act Today single-name trim (A4 C3b-1,
docs/plans/tuneup-sell.md "C3 build spec").

A held name strictly above `SINGLE_NAME_TRIM_TRIGGER` is trimmed back to
`SINGLE_NAME_CEILING` on 🏠 Act Today (the Brief's Review list), whatever its gain or
its score. Owner rules:

  * T2 (2026-12-21): no gain condition; the size limit is the whole reason.
  * Q1 (2026-12-22): the trim fires on a risk-off pace-held name and beside a risk-off /
    deterioration trim done today. It is sized from CURRENT holdings on the pre-trade gross
    book (`trim_sizing.shares_to_trim`), so after a logged sale the holding and its weight
    are smaller and the card sizes only the remainder: it nets a logged sale itself, with no
    journal read.
  * Inside earnings week (`trim_sizing.in_earnings_window`) the earnings section of
    `daily_briefing._review_list` owns the name (its own floor and target), so this module
    adds no card there. An unknown earnings date fires this (smaller) sale.

  decide(weight_pct, shares, earnings_days) -> dict
      state: unread | in_window | none | trim | subshare (in that order), with
      weight_pct, trim_shares, target_pct, landing_weight.
  review_items(port_df, earnings_days, *, full_exit, fold_tickers, now_et) -> list[dict]
      The Review cards: a sized TRIM_TO_TARGET (`reason_key "concentration"`), or a WATCH
      "No trim today" when the excess is under one share. A full-exit name gets no card; a
      partial-reduce name's card is tagged `act_trim_fold.FOLD_KEY` so the larger of the two
      sales is the one on the Act card.

Pure: no streamlit, no I/O, never raises (an unreadable input is "unread" / no card).
Every threshold is imported from `constants.py`.
"""
from __future__ import annotations

import math
from numbers import Integral

from stock_analyzer import act_trim_fold
from stock_analyzer import act_window
from stock_analyzer import trim_landing
from stock_analyzer import trim_sizing
from stock_analyzer.constants import SINGLE_NAME_CEILING, SINGLE_NAME_TRIM_TRIGGER

REASON_KEY = "concentration"


def _pos(x) -> float | None:
    """Finite float > 0, else None (bool, None, NaN, inf, non-numeric, <= 0)."""
    if isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v > 0 else None


def _days(x) -> int | None:
    """Earnings days as an int (any integral type, e.g. a numpy int), else None (bool, float,
    garbage)."""
    if isinstance(x, bool) or not isinstance(x, Integral):
        return None
    return int(x)


def _result(state, w=None, n=0, landing=None) -> dict:
    return {"state": state, "weight_pct": w, "trim_shares": n,
            "target_pct": SINGLE_NAME_CEILING, "landing_weight": landing}


def decide(weight_pct, shares, earnings_days) -> dict:
    """The single-name trim decision for one holding (see the module doc). Never raises."""
    try:
        w, s = _pos(weight_pct), _pos(shares)
        if w is None or s is None:
            return _result("unread")
        if trim_sizing.in_earnings_window(_days(earnings_days)):
            return _result("in_window", w)
        if w <= SINGLE_NAME_TRIM_TRIGGER:
            return _result("none", w)
        n = trim_sizing.shares_to_trim(s, w, SINGLE_NAME_CEILING)
        if n >= 1:
            return _result("trim", w, n, trim_landing.landing_weight(s, w, n))
        return _result("subshare", w)
    except Exception:  # noqa: BLE001 — a decision helper never raises into the Brief
        return _result("unread")


def _trim_card(ticker, w, n, price, landing, now_et, fold_tag) -> dict:
    trig, ceil = SINGLE_NAME_TRIM_TRIGGER, SINGLE_NAME_CEILING
    return {
        "priority": "medium", "icon": "✂️", "ticker": ticker,
        "headline": f"over the {trig:.0f}% single-name trim trigger — {w:.1f}% weight",
        "action": {"type": "TRIM_TO_TARGET", "trim_shares": n,
                   "trim_dollars": round(n * price, 0),
                   "from_weight": w, "target_weight": ceil,
                   "landing_weight": landing, "reason_key": REASON_KEY},
        "why": (f"Weight {w:.1f}% is over the {trig:.0f}% single-name trim trigger, so it is "
                f"trimmed back to the {ceil:.0f}% single-name ceiling. "
                "A size limit, whatever the score."),
        "trigger": (f"Sell {act_window.act_by_phrase(now_et)}. After it, adds stay held while "
                    f"it is at or above {ceil:.0f}%; it is trimmed again only if it is above "
                    f"{trig:.0f}%."),
        "weight": w, "_u6_kind": "concentration", **fold_tag,
    }


def _subshare_card(ticker, w, fold_tag) -> dict:
    trig, ceil = SINGLE_NAME_TRIM_TRIGGER, SINGLE_NAME_CEILING
    return {
        "priority": "medium", "icon": "✂️", "ticker": ticker,
        "headline": f"over the {trig:.0f}% single-name trim trigger — {w:.1f}% weight",
        "action": {"type": "WATCH"},
        "why": (f"No trim today: weight {w:.1f}% is over the {trig:.0f}% single-name trim "
                f"trigger, but its excess over the {ceil:.0f}% ceiling is under one share at "
                "today's price."),
        "trigger": f"Adds stay held while it is at or above {ceil:.0f}%; re-checked each build.",
        "weight": w, "_u6_kind": "concentration", **fold_tag,
    }


def review_items(port_df, earnings_days, *, full_exit, fold_tickers, now_et) -> list[dict]:
    """The Review cards for every held name over the trim trigger (see the module doc).
    [] for a missing / empty / non-DataFrame book; a bad row is skipped, never raised."""
    try:
        if port_df is None or not hasattr(port_df, "iterrows") or len(port_df) == 0:
            return []
        days_map = {str(k).upper(): v for k, v in (earnings_days or {}).items()}
        exits = {str(t).upper() for t in (full_exit or ())}
        folds = {str(t).upper() for t in (fold_tickers or ())}
    except Exception:  # noqa: BLE001
        return []
    items: list[dict] = []
    for _, row in port_df.iterrows():
        try:
            ticker = str(row["Ticker"])
            up = ticker.upper()
            if up in exits:
                continue
            price = _pos(row.get("Price"))
            if price is None:
                continue
            d = decide(row.get("Weight (%)"), trim_sizing.exact_shares(row), days_map.get(up))
            if d["state"] not in ("trim", "subshare"):
                continue
            fold_tag = {act_trim_fold.FOLD_KEY: up} if up in folds else {}
            w = d["weight_pct"]
            if d["state"] == "trim":
                items.append(_trim_card(ticker, w, d["trim_shares"], price,
                                        d["landing_weight"], now_et, fold_tag))
            else:
                items.append(_subshare_card(ticker, w, fold_tag))
        except Exception:  # noqa: BLE001 — a bad row is skipped
            continue
    return items

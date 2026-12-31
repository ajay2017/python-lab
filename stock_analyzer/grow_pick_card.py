"""What a 🏠 Grow Today pick card (and an ➕ add card) states: its call, badge, band and the
count line above the cards (GrowCardNotABuy, owner 2026-12-29).

2026-12-29: a pick with no order today (the leverage limit held it, the day budget was used, a
position cap, or a check behind its size couldn't run) still wore a green "✅ Go" badge, a
"High Conviction" badge and a "firm" chip, sat under "★ STRONG BUY" and was counted as a buy in
"★ 1 Strong Buy · sorted by composite ↓", with a one-liner saying "not sized today" beside
them: two voices on one card.  Owner decision: a card that is not a buy today shows no Go
badge; the hold is the badge; it is not under BUY and not counted as a buy.

The call is ``entry_day_view.pick_kind`` (a pick is a buy only with an order line, and only when
``watchlist_card_call.decide`` agrees, so the email card, 🏠 Home's lane card and this card
never disagree).  This module turns that call into what the card prints: the badge text and
colours, whether the conviction and firmness badges show, the band, the order of the cards
and the summary line.  A buy keeps today's look exactly; the bands and the summary live here
(not in ``entry_day_view``, which may not name a policy value) because a buy's band is read
off the Strong Buy composite bar.

Pure: no clock, no streamlit, no db, no network.  Never raises, never mutates its input, and
every value it returns is JSON-safe.  Plain text out (the callers escape it at the HTML sink).
"""
from __future__ import annotations

import math

from stock_analyzer import entry_day_view, watchlist_card_call
from stock_analyzer.constants import COMPOSITE_STRONG_BUY

KIND_BUY = entry_day_view.KIND_BUY
KIND_NOT_TODAY = entry_day_view.KIND_NOT_TODAY
KIND_NO_DECISION = entry_day_view.KIND_NO_DECISION

BAND_STRONG_BUY = "strong_buy"
BAND_BUY = "buy"
BAND_ETF = "etf"
BAND_NOT_TODAY = KIND_NOT_TODAY
BAND_NO_DECISION = KIND_NO_DECISION

BADGE_NOT_TODAY = "⏸ " + watchlist_card_call.BADGE_NOT_TODAY
BADGE_NO_DECISION = "🔍 " + watchlist_card_call.BADGE_NO_DECISION

_COLOR_BUY = "#22c55e"
_COLOR_NOT_TODAY = "#fbbf24"
_COLOR_NO_DECISION = "#94a3b8"
_ADD_BUY_BORDER = "#4ade80"
_ADD_BUY_BG = "#052e16"
_ADD_HELD_BG = "#111827"

_RANK = {KIND_BUY: 0, KIND_NOT_TODAY: 1, KIND_NO_DECISION: 2}
_BADGE = {KIND_NOT_TODAY: BADGE_NOT_TODAY, KIND_NO_DECISION: BADGE_NO_DECISION}
_COLOR = {KIND_NOT_TODAY: _COLOR_NOT_TODAY, KIND_NO_DECISION: _COLOR_NO_DECISION}


def _num(v) -> float:
    """A finite float, else 0.0 (a bool, NaN, inf or non-number reads as 0)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return 0.0
    return float(v) if math.isfinite(v) else 0.0


def _str(v) -> str:
    return v if isinstance(v, str) else ""


def _kind(item, day, kind="pick") -> str:
    k = entry_day_view.pick_kind(item, day, kind)
    return k if k in _RANK else KIND_NO_DECISION


def _verdict(item) -> tuple:
    """A buy's ``(badge text, colour)``: the reconciliation engine's, else the legacy ``xref``
    fields, else "" and green (what the card printed before)."""
    xref = item.get("xref") if isinstance(item, dict) else None
    xref = xref if isinstance(xref, dict) else {}
    rec = xref.get("verdict_reconciled")
    rec = rec if isinstance(rec, dict) else {}
    label = _str(rec.get("label")) or _str(xref.get("verdict_label"))
    color = _str(rec.get("color")) or _str(xref.get("verdict_color")) or _COLOR_BUY
    return label, color


def _buy_band(item) -> str:
    if item.get("asset_type") == "etf":
        return BAND_ETF
    return BAND_STRONG_BUY if _num(item.get("composite_score")) >= COMPOSITE_STRONG_BUY else BAND_BUY


def pick_card_view(item, day) -> dict:
    """What a Grow Today pick card prints: ``kind`` (buy / not_today / no_decision),
    ``badge_text`` / ``badge_color`` / ``border_color`` (a buy keeps the reconciled label and
    colour; a hold reads "⏸ Not a buy today" in amber, a check that couldn't run "🔍 No
    decision" in grey), ``line`` (``card_one_liner``) and ``line_color``, ``show_conviction`` /
    ``show_firmness`` (a buy only: a hold drops both badges) and ``band`` (``etf`` /
    ``strong_buy`` / ``buy`` for a buy, else the kind).  A buy whose own chart reads WATCH
    (``item["chart_watch"]``, `own_chart_hold.watch_line`, D1 C6) ends its line with that clause as
    one sentence ("Its own chart is ... short of the EXIT line that would hold it."); a card that
    is not a buy never carries it.  JSON-safe; never raises."""
    try:
        kind = _kind(item, day)
        line = entry_day_view.card_one_liner(item, day)
        if kind == KIND_BUY:
            label, color = _verdict(item)
            w = item.get("chart_watch")
            if isinstance(w, str) and w:
                s = w[0].upper() + w[1:] + "."
                line = f"{line} {s}" if line else s
            return {"kind": kind, "badge_text": label, "badge_color": color,
                    "border_color": color, "line": line, "line_color": color,
                    "show_conviction": True, "show_firmness": True, "band": _buy_band(item)}
        color = _COLOR[kind]
        return {"kind": kind, "badge_text": _BADGE[kind], "badge_color": color,
                "border_color": color, "line": line, "line_color": color,
                "show_conviction": False, "show_firmness": False, "band": kind}
    except Exception:
        return {"kind": KIND_NO_DECISION, "badge_text": BADGE_NO_DECISION,
                "badge_color": _COLOR_NO_DECISION, "border_color": _COLOR_NO_DECISION,
                "line": "", "line_color": _COLOR_NO_DECISION, "show_conviction": False,
                "show_firmness": False, "band": BAND_NO_DECISION}


def _sort_key(item, day) -> tuple:
    if not isinstance(item, dict):
        return (3, False, 0.0, 0.0)       # a non-dict card sorts last
    return (_RANK[_kind(item, day)], item.get("asset_type") == "etf",
            -_num(item.get("composite_score")), -_num(item.get("score")))


def order_picks(picks, day) -> list:
    """A NEW list of the pick cards, stably sorted: buys first, then not-a-buy-today, then no
    decision; within each, stocks before ETFs, then composite descending, then momentum
    descending (a missing or non-finite number reads as 0).  A non-dict sorts last.  A
    non-list gives [].  Never raises; never mutates ``picks``."""
    if not isinstance(picks, list):
        return []
    try:
        return sorted(picks, key=lambda p: _sort_key(p, day))
    except Exception:
        return list(picks)


def tier_summary(picks, day) -> "str | None":
    """The line above the pick cards: the parts, in order and each only when its count is
    above zero, ``"★ {n} Strong Buy"``, ``"{n} Buy"``, ``"{n} not a buy today"``,
    ``"{n} no decision"``, then `` · sorted by composite ↓`` when every card has the same
    kind, else `` · buys first, then by composite ↓``.  A buy is Strong Buy when its composite
    clears the Strong Buy bar (an ETF pick included, as the line always counted it); a card
    that is not a buy is never counted as one, whatever its composite.  A non-dict is a
    no-decision card.  None when there are no cards (or ``picks`` is not a list)."""
    if not isinstance(picks, list):
        return None
    try:
        sb = b = nt = nd = 0
        for p in picks:
            k = _kind(p, day)
            if k == KIND_BUY:
                if _num(p.get("composite_score")) >= COMPOSITE_STRONG_BUY:
                    sb += 1
                else:
                    b += 1
            elif k == KIND_NOT_TODAY:
                nt += 1
            else:
                nd += 1
        parts = []
        if sb:
            parts.append(f"★ {sb} Strong Buy")
        if b:
            parts.append(f"{b} Buy")
        if nt:
            parts.append(f"{nt} not a buy today")
        if nd:
            parts.append(f"{nd} no decision")
        if not parts:
            return None
        one_kind = sum(1 for n in (sb + b, nt, nd) if n) == 1
        tail = "sorted by composite ↓" if one_kind else "buys first, then by composite ↓"
        return " · ".join(parts) + " · " + tail
    except Exception:
        return None


def add_card_view(item, day) -> dict:
    """What an ➕ add card prints: ``kind``, ``badge_text`` / ``badge_color`` (None for a buy:
    no badge, today's card), ``border_color`` and ``bg_color``.  An add is a buy when it is
    sized (no order line needed); any other add reads "⏸ Not a buy today" or "🔍 No
    decision" like a pick.  JSON-safe; never raises."""
    try:
        kind = _kind(item, day, "add")
        if kind == KIND_BUY:
            return {"kind": kind, "badge_text": None, "badge_color": None,
                    "border_color": _ADD_BUY_BORDER, "bg_color": _ADD_BUY_BG}
        return {"kind": kind, "badge_text": _BADGE[kind], "badge_color": _COLOR[kind],
                "border_color": _COLOR[kind], "bg_color": _ADD_HELD_BG}
    except Exception:
        return {"kind": KIND_NO_DECISION, "badge_text": BADGE_NO_DECISION,
                "badge_color": _COLOR_NO_DECISION, "border_color": _COLOR_NO_DECISION,
                "bg_color": _ADD_HELD_BG}

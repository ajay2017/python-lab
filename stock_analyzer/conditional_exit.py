"""Gate module: a "watch the close" stop is a CONDITIONAL exit, not a sale (B1,
docs/plans/b1-conditional-exit.md; bug-register rows StopIntradayHidesExit,
ExitBoxIntradayLabel, RaSectorCapCoverParity).

A breached stop whose `stop_breach_timing` decision is WATCH_CLOSE (below the stop only on
today's live price, the last completed close above it) sells nothing today: it still shows,
still blocks buying, and a definite same-name sell (deterioration EXIT, Sell, deterioration
TRIM) owns the card, with the stop's watch-the-close sentence riding on it. This module is
the ONE predicate every "is this a sale today?" reader asks.

Only `kind == "stop_breach"` with `stop_breach_timing.is_watch_close(item["breach_timing"])`
is conditional. Unknown, missing or malformed timing, NO_CLOCK, CHECK_CLOSE, TODAY_OPEN,
NEXT_OPEN and SELL_NOW are NOT conditional (they fail toward a sale: today's behaviour).

  STOP_WATCH                     pseudo-kind label for a conditional stop (not a threshold;
                                 in no sale set)
  is_conditional(item)           True for a conditional stop item
  sale_kind(item)                STOP_WATCH for a conditional item, else item["kind"]
  conditional_tickers(items)     upper-cased tickers of the conditional stop items
  definite_breach_tickers(items) upper-cased tickers of the stop items that are a sale
  rider_text(timing)             the one sentence that rides on the owner card ("" when the
                                 timing is not conditional, or its clause lost "only if")
  fold(items)                    drop a conditional stop item whose name has a definite
                                 same-name sell, and carry its rider on that sell card
  mover_badge(item)              "sell" | "risk" | "act": the pre-market movers badge
  sell_log_offer(item)           {"shares", "caption"}: the 📒 Log-this-sell offer

mover_badge mapping (app.py movers block, `_act_badge`):
  "sell" -> the red "⚠ SELL SIGNAL" badge   (action has "SELL" or "Stop")
  "risk" -> the amber "⚠ Act Today" badge   (action has "RISK", not the above)
  "act"  -> the neutral "⚠ Act Today" badge (anything else, and every conditional item)

`stop_breach_timing` imports `stock_analyzer.data`, and `decision_bucket` (light) will import
this module, so it is imported lazily inside the functions that need it.

Pure: no streamlit, no I/O, no clock, no new constants. Inputs are never mutated; nothing here
raises. No `$`, `**` or HTML in any produced text.
"""
from __future__ import annotations

import copy
import math

from stock_analyzer import sell_card_owner

STOP_WATCH = "stop_watch"

_STOP_KIND = "stop_breach"
# The Act kinds that can own a name beside a conditional stop, and their owner_kind inputs.
_EXIT_KIND = "deterioration_exit"
_SELL_KIND = "sell_signal"
# SellSignalEitherOr: a Strong Sell before earnings is a full exit built from the Sell signal, so
# it holds the `_SELL_KIND` slot of `owner_kind` (it never shares a name with a deterioration EXIT).
_SELL_EXIT_KIND = "sell_signal_exit"
_TRIM_KIND = "deterioration_trim"
_DISPUTE_KEY = "stop_dispute"   # == stop_price_dispute.RECORD_KEY (test-pinned; no import: decision_bucket imports this module light)
_OWNER_KINDS = (_EXIT_KIND, _SELL_KIND, _SELL_EXIT_KIND, _TRIM_KIND)
# Cards that Log-this-sell offers a share count for (app.py, unchanged by this module).
_LOGGABLE_KINDS = (_STOP_KIND, _EXIT_KIND, _SELL_EXIT_KIND)

_RIDER_LEAD = ("Stop: the price went below the stop today but not at a completed close; "
               "for any shares you keep, ")
# `stop_breach_timing.clause` falls back to the unconditional "sell at the next open" on an
# exception; a conditional rider must carry the condition or be left out.
_CONDITION = "only if"
_NO_SALE_CAPTION = (
    "No sale to log yet: the stop rule sells only on a close below the stop. If you sell "
    "anyway, log it in 📒 Trade Journal; it is recorded as your own call.")


def _norm(t) -> str:
    return str(t).strip().upper() if t is not None else ""


def _timing_is_watch(timing) -> bool:
    try:
        from stock_analyzer import stop_breach_timing  # lazy: it imports stock_analyzer.data
        return stop_breach_timing.is_watch_close(timing) is True
    except Exception:
        return False


def is_conditional(item) -> bool:
    """True only for a stop-breach item whose `breach_timing` is WATCH_CLOSE. Anything else
    (a non-dict, another kind, missing / malformed / other timing) is False. Never raises."""
    try:
        return (isinstance(item, dict) and item.get("kind") == _STOP_KIND
                and _timing_is_watch(item.get("breach_timing")))
    except Exception:
        return False


def sale_kind(item):
    """STOP_WATCH for a conditional item, else the item's `kind` (None for a non-dict).
    STOP_WATCH is in no sale set, so a reader keyed on sale kinds treats it as no sale."""
    try:
        if not isinstance(item, dict):
            return None
        return STOP_WATCH if is_conditional(item) else item.get("kind")
    except Exception:
        return None


def _tickers(items, want_conditional: bool) -> frozenset:
    out: set = set()
    try:
        if isinstance(items, (list, tuple)):
            for it in items:
                if (isinstance(it, dict) and it.get("kind") == _STOP_KIND
                        and is_conditional(it) is want_conditional):
                    t = _norm(it.get("ticker"))
                    if t:
                        out.add(t)
    except Exception:
        return frozenset()
    return frozenset(out)


def conditional_tickers(items) -> frozenset:
    """Upper-cased tickers of the conditional stop items in `items`."""
    return _tickers(items, True)


def definite_breach_tickers(items) -> frozenset:
    """Upper-cased tickers of the stop items in `items` that are a sale (not conditional)."""
    return _tickers(items, False)


def rider_text(timing) -> str:
    """The sentence that rides on an owner card for a conditional stop, built from
    `stop_breach_timing.clause`: "Stop: the price went below the stop today but not at a
    completed close; for any shares you keep, sell at <next open> only if it closes below the
    stop." It stays true whatever the live price does afterwards. "" when `timing` is not a
    WATCH_CLOSE decision, or when the clause lost its "only if" condition (a fallback to the
    unconditional sale wording): `fold` then leaves the stop card owning. No `$`, `**` or
    share count."""
    try:
        if not _timing_is_watch(timing):
            return ""
        from stock_analyzer import stop_breach_timing
        clause = stop_breach_timing.clause(timing)
        if _CONDITION not in clause:
            return ""
        return f"{_RIDER_LEAD}{clause}."
    except Exception:
        return ""


def _pick_owner(items, ticker):
    """The same-ticker Act item that owns the name beside a conditional stop, or None.
    Uses `sell_card_owner.owner_kind(breach_conditional=True)` so the order is the one
    both builders read: deterioration_exit > sell_signal > deterioration_trim."""
    by_kind: dict = {}
    for it in items:
        if (isinstance(it, dict) and it.get("kind") in _OWNER_KINDS
                and _norm(it.get("ticker")) == ticker):
            by_kind.setdefault(_SELL_KIND if it["kind"] == _SELL_EXIT_KIND else it["kind"], it)
    tier = "EXIT" if _EXIT_KIND in by_kind else "TRIM" if _TRIM_KIND in by_kind else None
    kind = sell_card_owner.owner_kind(
        breached=True, sell_signal=_SELL_KIND in by_kind, det_tier=tier,
        breach_conditional=True)
    return by_kind.get(kind)


def fold(items) -> list:
    """Fold each conditional stop item into its same-name definite owner card.

    For a conditional stop whose ticker has a definite owner (deterioration EXIT, Sell,
    deterioration TRIM, in that order), the stop item is dropped and the owner is returned as
    a COPY carrying ``stop_watch = {"breach_timing", "text"}`` with the text appended to its
    `trigger` (once: a second conditional stop on the name, or an owner already carrying a
    `stop_watch`, adds no second rider). A price-dispute watch (XcheckStraddleStop S2b, its item
    carries `stop_dispute`) folds with `stop_price_dispute.rider_text` and keeps the record on the
    `stop_watch`; a record whose rider is empty does not fold. A conditional stop with no owner, any definite stop,
    and every other item are kept as they are, in order. A name that also has a definite stop item is left alone.
    Inputs are never mutated; always returns a new list ([] for a non-list input). On any
    exception returns the items unchanged."""
    try:
        if not isinstance(items, (list, tuple)):
            return []
        src = list(items)
        definite = definite_breach_tickers(src)
        folded: dict = {}      # id(owner item) -> replacement copy
        drop: set = set()      # ids of the stop items to drop
        for it in src:
            if not is_conditional(it):
                continue
            tk = _norm(it.get("ticker"))
            if not tk or tk in definite:
                continue
            owner = _pick_owner(src, tk)
            if owner is None:
                continue
            dispute = it.get(_DISPUTE_KEY)
            if isinstance(dispute, dict):
                # XcheckStraddleStop (S2b): a price-dispute watch rides with its own sentence (no
                # "went below the stop today": the primary may read above it). Empty = no fold.
                from stock_analyzer import stop_price_dispute   # lazy, like stop_breach_timing
                text = stop_price_dispute.rider_text(dispute)
            else:
                text = rider_text(it.get("breach_timing"))
            if not text:
                continue
            base = folded.get(id(owner))
            if base is None:
                base = copy.copy(owner)
            if "stop_watch" in base:
                # a second conditional stop on the name, or an owner that already carries
                # the rider: one rider only, the extra stop item is dropped
                drop.add(id(it))
                continue
            base["stop_watch"] = {"breach_timing": it.get("breach_timing"), "text": text}
            if isinstance(dispute, dict):
                base["stop_watch"][_DISPUTE_KEY] = dict(dispute)
            trig = str(base.get("trigger") or "").strip()
            base["trigger"] = f"{trig} {text}".strip()
            folded[id(owner)] = base
            drop.add(id(it))
        return [folded.get(id(it), it) for it in src if id(it) not in drop]
    except Exception:
        try:
            return list(items)
        except Exception:
            return []


def mover_badge(item) -> str:
    """The pre-market movers badge for the Act Today item on a mover: "sell", "risk" or "act".

    Today's app rule on the action text: "SELL" or "Stop" in it -> "sell"; else "RISK" in it ->
    "risk"; else "act". A conditional stop item is "act" even though its action text
    ("WATCH THE CLOSE — Below Stop Intraday") contains "Stop". A non-dict is "act"."""
    try:
        if not isinstance(item, dict):
            return "act"
        if is_conditional(item):
            return "act"
        # a MAYBE-state report-day card ("if it hasn't reported yet, ...") sells nothing definite,
        # whatever its label says (a conditional Strong Sell exit reads "SELL —")
        from stock_analyzer import report_window
        if report_window.is_conditional_trim(item):
            return "act"
        a = str(item.get("action", ""))
        if "SELL" in a or "Stop" in a:
            return "sell"
        if "RISK" in a:
            return "risk"
        return "act"
    except Exception:
        return "act"


def sell_log_offer(item) -> dict:
    """What the Act card's 📒 Log-this-sell area offers: ``{"shares", "caption"}``.

    A conditional stop: no share count (no sale to log) and the explanatory caption. A
    stop-breach or deterioration-EXIT card: its `shares` when a finite positive number, else
    None. Any other kind or a non-dict: ``{"shares": None, "caption": None}``. The caller
    shows the button when `shares` is set and the caption when it is not None."""
    none = {"shares": None, "caption": None}
    try:
        if not isinstance(item, dict):
            return none
        if is_conditional(item):
            return {"shares": None, "caption": _NO_SALE_CAPTION}
        if item.get("kind") not in _LOGGABLE_KINDS:
            return none
        try:
            sh = float(item.get("shares"))
        except (TypeError, ValueError):
            return none
        if not math.isfinite(sh) or sh <= 0:
            return none
        return {"shares": sh, "caption": None}
    except Exception:
        return none

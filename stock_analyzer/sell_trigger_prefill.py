"""
The "why did you sell" text for a manual SELL in the Log Trade journal.

Why: the E3 audit (docs/sql/impossible-states-audit.sql) found SELLs marked
"followed the app" against a Buy composite. The journal's `signal_seen` field was
pre-filled with today's composite whatever the app had actually told the owner about
that name, so a sale made on the app's own stop / exit / trim call read as a sale
against the composite. This module gives the field the call the app made instead.

  default_for_sell   the app's reduce call on the name, as the text to pre-fill; None
                     when there is no fresh, mapped call for a trade dated today.
  prefill_for        the whole pre-fill decision: the reduce call, else the composite
                     text for today, blank for another day.
  keep_at_save       the save-time guard: a "Sell trigger ..." text, or any other text
                     default_for_sell can produce, survives only on a SELL dated today,
                     so a date change or a flip to BUY after the pre-fill can't carry it
                     into the record.
  signal_seen_for_save  the value the save writes (None when blank or dropped).

The fallback the app applies when default_for_sell gives None: "Composite: {Signal} ·
Score {n}/100" for a trade dated today, and BLANK for a backdated trade (today's
composite is not the backdated day's; blank beats a forced guess). It is enforced at
save (keep_at_save, called where the trade record is built), not only at the pre-fill.

Pure: no Streamlit, no DB, no clock (the dates come in), never raises.
"""

from __future__ import annotations

from datetime import date, datetime

from stock_analyzer import conditional_exit, coord_freshness
from stock_analyzer.broker_qty_check import REVIEW_TRIM_TYPES

SELL_TRIGGER_PREFIX = "Sell trigger"
BRIEF_TRIM_LABEL = "Sell trigger: Brief trim"
# B1: a "watch the close" stop is a conditional exit, so a manual SELL of it is the owner's own
# call, not "stop breach". Same "Sell trigger" prefix, so `keep_at_save` drops it on a BUY and a
# backdated sell exactly as it does the mapped texts.
CONDITIONAL_STOP_TEXT = "Sell trigger: stop below intraday (before the close)"

# Act-item `kind` -> the text. decision_bucket's reduce kinds, one each.
_TEXT_BY_KIND = {
    "stop_breach":        "Sell trigger: stop breach",
    "deterioration_exit": "Sell trigger: deterioration EXIT",
    "deterioration_trim": "Sell trigger: deterioration TRIM",
    "risk_off_derisk":    "Sell trigger: risk-off trim",
    "sell_signal":        "Sell signal (composite)",
    "sell_signal_exit":   "Sell signal before earnings",
}
# An Act `risk` card is deliberately NOT mapped: its ticker is an attribution, not a sale
# of that name (a sector Hard Cap card names the sector's largest holding, which the trim
# plan may not trim), so a SELL of it falls back to the composite text.
_UNMAPPED_KINDS = frozenset({"risk"})

_PREFILL_TEXTS_LOWER = frozenset(
    {t.lower() for t in _TEXT_BY_KIND.values()} | {BRIEF_TRIM_LABEL.lower(),
                                                  CONDITIONAL_STOP_TEXT.lower()})


def _as_date(v) -> "date | None":
    """A date, a datetime or an ISO 'YYYY-MM-DD...' string as a date; None otherwise."""
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, str) and len(v) >= 10:
        try:
            return date.fromisoformat(v[:10])
        except ValueError:
            return None
    return None


def _same_day(a, b) -> bool:
    da, db = _as_date(a), _as_date(b)
    return da is not None and db is not None and da == db


def _text_for_item(item) -> "str | None":
    if not isinstance(item, dict):
        return None
    kind = item.get("kind")
    if isinstance(kind, str) and kind in _UNMAPPED_KINDS:
        return None
    if conditional_exit.is_conditional(item):
        return CONDITIONAL_STOP_TEXT
    if isinstance(kind, str) and kind in _TEXT_BY_KIND:
        return _TEXT_BY_KIND[kind]
    action = item.get("action")
    if isinstance(action, dict):
        typ = action.get("type")
        if isinstance(typ, str) and typ in REVIEW_TRIM_TYPES:
            return BRIEF_TRIM_LABEL
    return None


def default_for_sell(ticker, trade_date, today_et, reduce_calls, reduce_fresh) -> "str | None":
    """The text to pre-fill for a SELL of `ticker`, or None.

    Text only when the trade is dated today (`trade_date == today_et`), `reduce_fresh`
    is True (the reduce-call cache is fresh), `reduce_calls` is the
    `decision_bucket.reduce_call_items` map ({TICKER: item}) and the name's item maps:
    an act item by its `kind`, a review item by `action.type` (the Brief's trim types).
    Anything else, including malformed input, gives None."""
    try:
        if reduce_fresh is not True or not isinstance(reduce_calls, dict):
            return None
        if not _same_day(trade_date, today_et):
            return None
        if not isinstance(ticker, str) or not ticker.strip():
            return None
        return _text_for_item(reduce_calls.get(ticker.strip().upper()))
    except Exception:
        return None


def prefill_for(action, ticker, trade_date, today_et, reduce_calls, reduce_fresh,
                composite_text) -> str:
    """The text the "Signal at time of trade" box starts with.

    A trade dated before today (or after it): blank, because today's composite is not
    that day's. A SELL dated today: the app's reduce call on the name when
    `default_for_sell` has one, else `composite_text`. Anything else (a BUY, a trade
    whose date isn't picked yet): `composite_text`. Never None, never raises."""
    try:
        comp = composite_text if isinstance(composite_text, str) else ""
        if trade_date is not None and not _same_day(trade_date, today_et):
            return ""
        if isinstance(action, str) and action.strip().upper() == "SELL":
            hit = default_for_sell(ticker, trade_date, today_et, reduce_calls, reduce_fresh)
            if hit:
                return hit
        return comp
    except Exception:
        return ""


def reduce_fresh(cache_state, brief_offline, freshness) -> bool:
    """True only when the `_reduce_calls` cache can be trusted for a pre-fill: its
    coordination state is "ready", the Daily Brief isn't offline (a crashed Brief
    fail-opens the cache to {}) and its freshness reads FRESH. Anything else is False."""
    try:
        return (cache_state == "ready" and not brief_offline
                and freshness == coord_freshness.FRESH)
    except Exception:
        return False


def staged_context(kind, directive) -> str:
    """The `signal_context` a "Log this sell" / trim button stages: the mapped
    "Sell trigger ..." label for the item's `kind`, ": " and the directive, capped at 140
    characters AFTER the prefix. A kind with no mapped label stages the directive alone
    (capped the same way)."""
    try:
        d = directive if isinstance(directive, str) else ""
        label = _TEXT_BY_KIND.get(kind) if isinstance(kind, str) else None
        return (f"{label}: {d}" if label else d)[:140]
    except Exception:
        return ""


DROP_NOTICE = ("This sell-trigger text is kept only on a sell dated today, so it will be "
               "saved blank; put it in Notes if you want it on record.")


def drop_notice(text, action, trade_date, today_et) -> "str | None":
    """The visible line for a text `signal_seen_for_save` will drop: DROP_NOTICE when the
    text is non-blank and `keep_at_save` says no, else None."""
    try:
        if not isinstance(text, str) or not text.strip():
            return None
        return None if keep_at_save(text, action, trade_date, today_et) else DROP_NOTICE
    except Exception:
        return None


def _is_prefill_text(text) -> bool:
    """True for a text the app itself pre-fills for a SELL: any "Sell trigger ..." text
    (case-insensitive prefix) or an exact (case-insensitive, stripped) value of
    `default_for_sell`'s mapping, such as "Sell signal (composite)"."""
    if not isinstance(text, str):
        return False
    t = text.strip().lower()
    if t.startswith(SELL_TRIGGER_PREFIX.lower()):
        return True
    return t in _PREFILL_TEXTS_LOWER


def keep_at_save(text, action, trade_date, today_et) -> bool:
    """True when `text` may be saved as the record's `signal_seen`.

    Any text `default_for_sell` can produce, and any text starting "Sell trigger"
    (case-insensitive), is kept only for a SELL dated today; on a BUY or a backdated
    SELL it is dropped (False: the caller saves None). This covers "Sell signal
    (composite)" too: it has no "Sell trigger" prefix, but on a BUY marked followed it
    is what the E3 audit counts (signal_seen ILIKE '%sell%' and not '%buy%'). Any other
    text, and None, is kept."""
    try:
        if not _is_prefill_text(text):
            return True
        is_sell = isinstance(action, str) and action.strip().upper() == "SELL"
        return bool(is_sell and _same_day(trade_date, today_et))
    except Exception:
        # Can't decide: fail toward dropping an app-written text, never toward saving one.
        return not _is_prefill_text(text)


def signal_seen_for_save(text, action, trade_date, today_et) -> "str | None":
    """The `signal_seen` value the save writes: the stripped text, or None when it is
    blank or `keep_at_save` drops it. The one place the record-building step decides."""
    try:
        t = text.strip() if isinstance(text, str) else ""
        if not t:
            return None
        return t if keep_at_save(t, action, trade_date, today_et) else None
    except Exception:
        return None

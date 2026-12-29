"""The S&P 500 trend hold on new entries (entry-holds Batch A1; owner 2026-11-29).

docs/plans/entry-holds-batch-a.md A1-2. Rule A of docs/plans/entry-regime-check.md
(``entry_regime.decide(read, "A")``: the S&P 500 F-319 trend label is in
``ENTRY_REGIME_HOLD_SPX_LABELS``) is now WIRED into the entry check: while the last
completed session's S&P 500 label reads Weakening or Falling, every new entry is held
(Grow Today new picks, ETF picks and adds; the Watchlist; the pick emails; the Analysis
add size). The label is the session before today, all day, so the read is the same at
09:45, mid-day and evening.

Three states, never collapsed: ``"hold"`` / ``"clear"`` / ``"unknown"``. An unreadable
trend (no result, a result for another session, no S&P 500 label) is ``"unknown"``,
never ``"clear"``, and holds as the abstention ``trend_unread``. ``trend_state`` None
means NOT WIRED (a caller that doesn't pass it, every test before A1) and holds nothing:
the ``check_journal`` precedent.

The trend hold is deliberately the LAST entry check: a bear-day tone (G-29), an imminent
macro event (G-28) and every other hold bind first, so no existing ledger series changes.
G-37 (Watchlist) / G-37g (Grow Today) rows are written only when the trend is the SOLE
hold, so the hold cell of the entry-regime readout equals the pre-registered "would have
been an Enter Now" population.

Wording carries no probability and no beat-SPY figure: the hold is a policy call from a
trend label, not a forecast. It is distinct from "🛡️ Protect Mode" (the one-day tone).

Pure: no clock (``now_et`` is passed in), no streamlit, no db, no network, no margin. It
must NOT import ``entry_eligibility`` (that module imports this one). Every cut-off lives
in ``constants.py`` (read through ``entry_regime``); nothing is compared here.
"""
from __future__ import annotations

import math

from stock_analyzer import entry_regime, market_trend
from stock_analyzer.constants import ENTRY_REGIME_HOLD_SPX_LABELS

CHECK_TREND = "trend"
CHECK_UNREAD = "trend_unread"

# Grow Today's ledger id for this hold (the Watchlist's id, "G-37", comes from the
# calling surface through the entry context's `gate_ids["trend"]`).
GROW_GATE_ID = "G-37g"

STATE_HOLD = entry_regime.HOLD
STATE_CLEAR = entry_regime.CLEAR
STATE_UNKNOWN = entry_regime.UNKNOWN
_STATES = (STATE_HOLD, STATE_CLEAR, STATE_UNKNOWN)

_LABEL_TEXT = {"weakening": "Weakening", "falling": "Falling",
               "steady": "Steady", "rising": "Rising"}

# "Weakening or Falling" / "Steady or Rising", read from the rule's own label set so the
# wording follows the constant (a label the rule holds never reads as a clearing one).
_HOLD_TEXT = " or ".join(l.capitalize() for l in ENTRY_REGIME_HOLD_SPX_LABELS)
HOLD_LABELS_TEXT = _HOLD_TEXT      # public: "Weakening or Falling", for the cron's log wording
_CLEAR_TEXT = " or ".join(l.capitalize() for l in ("steady", "rising")
                          if l not in ENTRY_REGIME_HOLD_SPX_LABELS)

_CLEARS_HOLD = f"on the first day after an S&P 500 close that reads {_CLEAR_TEXT}"
# "within a few minutes": the page reads the trend through a 5-minute cache (Q9 fold, round (b) C1).
_CLEARS_UNREAD = ("the S&P 500 trend can be read — re-checked within a few minutes "
                  "when you open this page")
_UNREAD_REASON = "the S&P 500 trend couldn't be read"
# After the close the trend read is still the session BEFORE today (by design: one read
# all day), so an evening "as of Mon Nov 30 close" says when today's close is read.
# TrendAsOfEveningWording (2026-12-01). The one place this fragment is typed.
_AFTER_CLOSE_READ = "today's close is read tomorrow"
_AFTER_CLOSE_SENTENCE = f"{_AFTER_CLOSE_READ[0].upper()}{_AFTER_CLOSE_READ[1:]}."


# ── the state ────────────────────────────────────────────────────────────────

def _unknown_state(as_of_iso) -> dict:
    return {"state": STATE_UNKNOWN, "as_of": as_of_iso, "spx_label": None,
            "spx_reason": None, "rule_version": None, "label_text": None,
            "close_text": None if as_of_iso is None else _close_text_of(as_of_iso)}


def _close_text_of(as_of_iso) -> "str | None":
    try:
        from datetime import date
        return f"{market_trend.fmt_session(date.fromisoformat(str(as_of_iso)[:10]))} close"
    except Exception:
        return None


def state_from(trend_result, now_et, cause=None) -> dict:
    """``{"state", "as_of", "spx_label", "spx_reason", "rule_version", "label_text",
    "close_text"}`` (plus ``"cause_text"`` on an unknown state that has a matching cause)
    for the S&P 500 trend as of the last completed session before
    ``now_et`` (``market_trend.as_of_session``: Sat / Sun / Mon -> Friday, Thanksgiving
    Thursday and Friday -> Wednesday; a tz-aware clock is read in ET first).

    ``state`` is entry_regime rule A's verdict with VIX passed as None (rule C isn't
    live). A ``trend_result`` of None, one computed for another session, or one with no
    S&P 500 label is ``"unknown"``, never ``"clear"``. ``as_of`` is an ISO string (JSON
    safe); every value is a string or None. Never raises: a clock it can't read is an
    unknown state with no as-of.

    ``cause`` (IndexReadMissingSession C4: ``index_move.trend_cause``'s dict, from
    ``market_trend_fetch.fetch_read``) is used ONLY when the state is unknown AND the cause
    is about this as-of session: it adds the display-only key ``cause_text`` ("Yahoo has no
    S&P 500 close for Tue Dec 22"). ``state``, ``reason`` strings, ``signature`` and every
    persisted field are exactly what they are without it."""
    out = _state_core(trend_result, now_et)
    try:
        if (out.get("state") == STATE_UNKNOWN and isinstance(cause, dict)
                and cause.get("session") is not None
                and cause["session"].isoformat() == out.get("as_of")):
            from stock_analyzer import index_move           # lazy: pulls in the provider package
            text = index_move.trend_cause_text(cause)
            if text:
                out["cause_text"] = text
    except Exception:
        pass
    return out


def _state_core(trend_result, now_et) -> dict:
    try:
        as_of = market_trend.as_of_session(now_et)
    except Exception:
        return _unknown_state(None)
    try:
        read = entry_regime.read(trend_result, None, as_of)
        verdict = entry_regime.decide(read, "A")
    except Exception:
        return _unknown_state(as_of.isoformat())
    state = verdict["state"] if verdict.get("state") in _STATES else STATE_UNKNOWN
    label = read.get("spx_label") if read.get("read_state") == entry_regime.READ_OK else None
    return {
        "state": state,
        "as_of": as_of.isoformat(),
        "spx_label": label,
        "spx_reason": read.get("spx_reason") if label is not None else None,
        "rule_version": verdict.get("rule_version"),
        "label_text": _LABEL_TEXT.get(label) if label is not None else None,
        "close_text": f"{market_trend.fmt_session(as_of)} close",
    }


def _state_of(trend_state) -> "str | None":
    """None when not wired (not a dict); else hold / clear / unknown. A dict with a
    state it doesn't recognise reads as unknown (fail closed)."""
    if not isinstance(trend_state, dict):
        return None
    s = trend_state.get("state")
    return s if s in _STATES else STATE_UNKNOWN


def status(trend_state) -> "str | None":
    """None when not wired, else "hold" / "clear" / "unknown" (a dict it doesn't
    recognise reads as unknown). The one public read of the state for other modules."""
    return _state_of(trend_state)


def _label(ts: dict) -> str:
    return ts.get("label_text") or _HOLD_TEXT


def _close(ts: dict) -> str:
    return ts.get("close_text") or "the last completed session"


def _hold_reason(ts: dict) -> str:
    return f"S&P 500 trend is {_label(ts)} (as of {_close(ts)})"


def _unread_reason_long() -> str:
    return (f"{_UNREAD_REASON}, so the app can't tell whether it is {_HOLD_TEXT}")


def _cause(ts) -> "str | None":
    """The display-only cause of an UNKNOWN trend state (``cause_text``: "Yahoo has no
    S&P 500 close for Tue Dec 22"), else None. Used only in banner / detail wording, never in
    a reason, a clears-when or the signature (those can reach ledger rows)."""
    if not isinstance(ts, dict) or _state_of(ts) != STATE_UNKNOWN:
        return None
    c = ts.get("cause_text")
    return c.strip() if isinstance(c, str) and c.strip() else None


# ── per-name hold (the shared entry check) ───────────────────────────────────

def entry_hold(trend_state) -> "dict | None":
    """The per-name hold ``check_trend`` returns, else None. ``hold`` -> check
    ``"trend"`` (gate_id None here: the calling surface's ``gate_ids["trend"]`` is put
    on by ``check_trend``); ``unknown`` -> the abstention ``"trend_unread"`` (never a
    gate id); ``clear`` / not wired -> None."""
    st = _state_of(trend_state)
    if st == STATE_HOLD:
        return {"kind": "hold", "check": CHECK_TREND, "gate_id": None,
                "reason": _hold_reason(trend_state), "clears_when": _CLEARS_HOLD,
                "gate_value": None, "gate_threshold": None}
    if st == STATE_UNKNOWN:
        out = {"kind": "hold", "check": CHECK_UNREAD, "gate_id": None,
               "reason": _unread_reason_long(), "clears_when": _CLEARS_UNREAD,
               "gate_value": None, "gate_threshold": None}
        if _cause(trend_state):
            out["cause"] = _cause(trend_state)      # additive, display only
        return out
    return None


def source_line(trend_state) -> "str | None":
    """Where the read came from, for a banner's source line; None when not wired."""
    st = _state_of(trend_state)
    if st is None:
        return None
    if st == STATE_UNKNOWN:
        c = _cause(trend_state)
        return f"The S&P 500 trend couldn't be read: {c}." if c else "The S&P 500 trend couldn't be read."
    return f"S&P 500 trend read as of the {_close(trend_state)} ({_label(trend_state)})."


# ── Grow Today ───────────────────────────────────────────────────────────────

def grow_hold(trend_state) -> "dict | None":
    """Grow Today's whole-day hold dict (strings only: JSON-safe for the Lock snapshot),
    the shape of ``macro_read.grow_hold``; None unless hold / unknown."""
    st = _state_of(trend_state)
    if st == STATE_HOLD:
        reason = _hold_reason(trend_state)
        spx = trend_state.get("spx_reason")
        why = f" ({spx})" if spx else ""
        return {
            "check": CHECK_TREND, "reason": reason, "clears_when": _CLEARS_HOLD,
            "banner": (f"📉 Trend hold — S&P 500 is {_label(trend_state)} "
                       f"(as of {_close(trend_state)}). New picks, ETF picks and adds are "
                       f"held while the S&P 500's trend label is {_HOLD_TEXT}{why}. "
                       f"Clears {_CLEARS_HOLD}."),
            "session": None,
        }
    if st == STATE_UNKNOWN:
        c = _cause(trend_state)
        if c:
            # IndexReadMissingSession C4: the cause is named and no return is promised (the
            # S&P 500 close for the as-of session is the same all day). `cause` is additive.
            return {
                "check": CHECK_UNREAD, "reason": _UNREAD_REASON, "clears_when": _CLEARS_UNREAD,
                "banner": (f"⏸ New picks, ETF picks and adds are held: {c}, so the "
                           f"S&P 500 trend couldn't be read and Grow Today can't tell "
                           f"whether it is {_HOLD_TEXT}."),
                "session": None,
                "cause": c,
            }
        return {
            "check": CHECK_UNREAD, "reason": _UNREAD_REASON, "clears_when": _CLEARS_UNREAD,
            "banner": (f"⏸ New picks, ETF picks and adds are held: {_UNREAD_REASON}, so "
                       f"Grow Today can't tell whether it is {_HOLD_TEXT}. They return "
                       f"when {_CLEARS_UNREAD}."),
            "session": None,
        }
    return None


def also_clause(trend_state, after_close: bool = False) -> "str | None":
    """The sentence appended to an early-return day's banner (the day is already held
    by tone / macro / journal): the trend hold outlasts that hold, so the banner must
    not promise a return at the open. None unless hold / unknown.

    ``after_close`` (the day is held because the session has closed, round (b) C1): the
    next session's trend check reads TODAY's close (``market_trend.as_of_session``), so
    "stay held after this clears" would be a forecast; the variant states the read as
    it stands and when THAT hold clears, never what tomorrow will say."""
    st = _state_of(trend_state)
    if st == STATE_HOLD and after_close:
        return (f"Also held by the market trend: the S&P 500 read {_label(trend_state)} "
                f"(as of {_close(trend_state)}; {_AFTER_CLOSE_READ}); that hold clears "
                f"{_CLEARS_HOLD}.")
    if st == STATE_HOLD:
        return (f"Also held by the market trend: the S&P 500 is {_label(trend_state)} "
                f"(as of {_close(trend_state)}), so new entries stay held after this "
                f"clears, until an S&P 500 close reads {_CLEAR_TEXT}.")
    if st == STATE_UNKNOWN:
        c = _cause(trend_state)
        if c:
            return (f"Also held: the S&P 500 trend couldn't be read ({c}), so new "
                    "entries stay held.")
        return ("Also held: the S&P 500 trend couldn't be read, so new entries stay "
                "held until it can be.")
    return None


def also_clears(trend_state) -> "str | None":
    """The matching fragment for the early-return hold's ``clears_when``
    ("<existing>, and <this>"). None unless hold / unknown."""
    st = _state_of(trend_state)
    if st == STATE_HOLD:
        return _CLEARS_HOLD
    if st == STATE_UNKNOWN:
        return "when the S&P 500 trend can be read"
    return None


# ── Grow Today's greyed held cards, hero line and bear caption (round (b) C3) ─────────

def grow_held_heading(kind, n) -> "str | None":
    """The heading over the greyed held cards: ``"picks"`` / ``"adds"``; anything else
    None. Never says "Ready" (a held name is not a buy call)."""
    if kind == "picks":
        return f"Would otherwise be today's picks ({n}) — no size, not buy calls"
    if kind == "adds":
        return f"Would otherwise be today's adds ({n}) — no size, not buy calls"
    return None


def held_chip(trend_state) -> "str | None":
    """The first chip of a greyed held card; None unless hold / unknown."""
    st = _state_of(trend_state)
    if st == STATE_HOLD:
        return "📉 Held — market trend"
    if st == STATE_UNKNOWN:
        return "⏸ Held — trend unread"
    return None


def card_hold_sentence(trend_state) -> "str | None":
    """The sentence that replaces a held card's "Cleared to act" line; None unless
    hold / unknown."""
    st = _state_of(trend_state)
    if st == STATE_HOLD:
        return f"Not a buy today: the {_hold_reason(trend_state)}."
    if st == STATE_UNKNOWN:
        return "Not a buy today: the S&P 500 trend couldn't be read."
    return None


def hero_clause(trend_state, lead: bool = False, after_close: bool = False) -> "str | None":
    """The trend sentence in the hero tone card: appended to another hold's reason
    (``lead`` False: "... also holds them") or leading a bear day's line (``lead`` True:
    "... also holds new entries"). None unless hold / unknown.

    ``after_close`` (an after-close day, TrendAsOfEveningWording): a hold adds
    ``_AFTER_CLOSE_READ`` inside the as-of parentheses."""
    st = _state_of(trend_state)
    tail = "new entries" if lead else "them"
    if st == STATE_HOLD:
        late = f"; {_AFTER_CLOSE_READ}" if after_close else ""
        return (f"The S&P 500 trend also holds {tail} ({_label(trend_state)}, as of "
                f"{_close(trend_state)}{late}).")
    if st == STATE_UNKNOWN:
        return f"The S&P 500 trend couldn't be read, which also holds {tail}."
    return None


def bear_caption(trend_state) -> "str | None":
    """A bear day's caption when the trend also holds (display only, no ledger row; plan
    Q3). None unless hold / unknown."""
    st = _state_of(trend_state)
    if st == STATE_HOLD:
        return (f"Also held by the market trend: the S&P 500 is {_label(trend_state)} "
                f"(as of {_close(trend_state)}); that hold clears {_CLEARS_HOLD}.")
    if st == STATE_UNKNOWN:
        return ("Also held: the S&P 500 trend couldn't be read, so new entries stay "
                "held until it can be.")
    return None


# The per-row Watchlist membership tag for the overflow box on a trend-hold day. The
# buying-day tag ("... check Ready to Enter there") points at a Watchlist section the
# trend also holds, so the held variant states membership only.
HELD_WATCHLIST_TAG = "📋 On your Watchlist"


def overflow_footer(trend_state) -> "str | None":
    """The closing caption of Grow Today's 'Also cleared every check' box on a day the
    trend holds (display only; round (b) C3 review): the buying-day footer says the names
    are held "only by pacing", which is false when the trend holds them too. None unless
    hold / unknown (clear / not wired keep the buying-day footer)."""
    st = _state_of(trend_state)
    if st == STATE_HOLD:
        return ("Same checks as the picks above, held back by pacing; today the S&P 500 "
                "trend also holds them. No share size — not a second buy list.")
    if st == STATE_UNKNOWN:
        return ("Same checks as the picks above, held back by pacing; today the S&P 500 "
                "trend couldn't be read, which also holds them. No share size — not a "
                "second buy list.")
    return None


# HeldFlatOverflowHeaders (round (b) C3 review): on a trend-hold day the overflow box's
# header can't say "Also cleared every check" (the trend is a check they did not clear),
# and the flat-day box says the trend also holds those names. Never says "Ready".
HELD_OVERFLOW_HEADER = ("✔ Cleared every check except the market trend — not one of "
                        "today's would-be picks")


def flat_held_note(trend_state) -> "str | None":
    """The line under Grow Today's flat-day box on a day the trend also holds; None
    unless hold / unknown (clear / not wired keep the buying-day wording)."""
    st = _state_of(trend_state)
    if st == STATE_HOLD:
        return "Today the S&P 500 trend also holds these names, whatever the flat-day bar says."
    if st == STATE_UNKNOWN:
        return "Today the S&P 500 trend couldn't be read, which also holds these names."
    return None


# M2 C8 (TrendHeldGateListsHidden): Grow Today's held-by-another-gate buckets, the inputs of
# the lists `app._render_grow_held_lists` draws. `apply_to_grow` leaves every one of them
# untouched; a trend-hold day's early return used to skip the lists, so those names showed
# nowhere (and the "leads" list dropped them as "shown elsewhere").
HELD_LIST_KEYS = (
    "entry_held_adds", "card_blocked_adds", "cooldown_adds", "deterioration_blocked_adds",
    "concentration_blocked_adds", "room_blocked_adds", "cluster_blocked_adds",
    "pair_blocked_adds", "sector_blocked_adds", "sector_blocked_picks",
    "beta_blocked_picks", "beta_blocked_adds", "beta_unknown_picks", "fit_unpriced_picks",
    "earnings_unknown_picks", "sector_unknown_picks", "risk_blocked_adds",
    "macro_blocked_picks", "etf_screened_out", "composite_skipped", "news_skipped",
    "earnings_waiting", "price_held_picks",
    # D1 C3: `deterioration_held_picks` / `deterioration_unread_picks` (the own-chart hold) are
    # deliberately NOT listed: the chart gate is off on a trend-held day (`chart_as_of` is None), so
    # both lists are always [] whenever this early-return path runs; the normal path renders them.
)


def held_lists_caption(grow) -> "str | None":
    """The one line over Grow Today's held-by-another-gate lists on a trend-hold day (display
    only). None unless the day's own hold is the S&P 500 trend (``entry_hold.check``
    ``trend`` / ``trend_unread``, a full-evaluation day: any other hold returns early with
    every bucket empty) AND at least one ``HELD_LIST_KEYS`` bucket holds a name. It states the
    decision: these names are also held today by another check, and no new buys are made
    while the trend holds."""
    if not isinstance(grow, dict):
        return None
    eh = grow.get("entry_hold")
    check = eh.get("check") if isinstance(eh, dict) else None
    if check == CHECK_TREND:
        tail = "no new buys while the S&P 500 trend hold is on"
    elif check == CHECK_UNREAD:
        tail = "no new buys while the S&P 500 trend can't be read"
    else:
        return None
    if not any(isinstance(grow.get(k), list) and grow.get(k) for k in HELD_LIST_KEYS):
        return None
    return f"Also held today by other checks ({tail}):"


def _lst(v) -> list:
    return v if isinstance(v, list) else []


def _held_item(it, hold: dict, gate_id) -> dict:
    """The record of a would-be call the trend held: identity and context fields only.
    Sizing is never copied (a held name carries no share count)."""
    return {
        "ticker": it.get("ticker"),
        "gate_id": gate_id,
        "check": hold["check"],
        "price": it.get("price"),
        "composite_score": it.get("composite_score"),
        "momentum_score": it.get("momentum_score"),
        "sector": it.get("sector"),
        "asset_type": it.get("asset_type"),
        "reason": hold["reason"],
        "clears_when": hold["clears_when"],
        "counterfactual": True,
        "gate_value": None,
        "gate_threshold": None,
    }


def _card_copy(it: dict) -> dict:
    """A held name's card dict: the original with ONLY ``sizing`` removed (a held name
    carries no share count). Shallow copy; the input is never mutated."""
    return {k: v for k, v in it.items() if k != "sizing"}


def _pick_view(p: dict) -> dict:
    return {"ticker": p.get("ticker"), "price": p.get("price"),
            "composite_score": p.get("composite_score"),
            "momentum_score": p.get("score"), "sector": p.get("sector"),
            "asset_type": p.get("asset_type")}


def _price_of(v):
    """A usable price (a real, finite number above zero), else None: never invented."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
        return None
    return float(v)


def _add_view(a: dict, add_prices) -> dict:
    # An add-to-winner's `score` IS its composite; the card carries no price of its own, so
    # its held row's Price comes from `add_prices` (the G-06g adds' source), else None.
    px = a.get("price")
    if px is None and isinstance(add_prices, dict):
        px = add_prices.get(str(a.get("ticker") or "").strip().upper())
    return {"ticker": a.get("ticker"), "price": _price_of(px),
            "composite_score": a.get("score"), "momentum_score": None,
            "sector": a.get("sector"), "asset_type": a.get("asset_type")}


def apply_to_grow(grow, trend_state, add_prices=None) -> "dict | None":
    """The trend hold as a FINAL pass over a fully evaluated Grow Today, never an early
    return (so there is something to ledger). Returns a new dict; ``grow`` is never
    mutated. Every output carries ``trend_hold`` / ``trend_read`` / ``trend_held_picks`` /
    ``trend_held_adds`` / ``trend_held_other`` / ``trend_held_pick_cards`` /
    ``trend_held_add_cards`` (keys always present).

    * ``grow`` not a dict (offline None) -> returned as given.
    * not wired (None) -> unchanged, ``trend_hold`` None.
    * clear -> unchanged plus a ``trend_read`` caption.
    * hold / unknown on an early-return day (``entry_hold`` set, or a bear tone): nothing
      moves and no row is written. A set ``entry_hold`` is copied with
      ``also_clause`` / ``also_clears`` appended; ``trend_hold`` carries the state.
    * hold / unknown on a full-evaluation day: ``entry_hold`` becomes ``grow_hold``;
      ``new_picks`` (ETF picks included) -> ``trend_held_picks`` and ``add_positions`` ->
      ``trend_held_adds`` as would-be-call records (gate id G-37g only for a hold,
      sizing stripped); ``overflow_picks`` + ``flat_day_held`` -> ``trend_held_other``
      (not ledgered); the four source lists end empty. ``trend_held_pick_cards`` /
      ``trend_held_add_cards`` (round (b) C3, display only, never ledgered or budgeted)
      are the original ``new_picks`` / ``add_positions`` dicts as shallow copies with ONLY
      ``sizing`` removed, for the greyed held cards; ``[]`` on every other path.

    ``add_prices`` ({TICKER: the held row's Price}, optional): an add-to-winner card
    carries no price, so a held add's `price` (the ledger's `price_at_suppress`) comes from
    this map, the same held-row price the G-06g add rows carry; absent or unusable -> None.
    """
    if not isinstance(grow, dict):
        return grow
    out = dict(grow)
    out["trend_hold"] = None
    out["trend_read"] = None
    out["trend_held_picks"] = []
    out["trend_held_adds"] = []
    out["trend_held_other"] = []
    out["trend_held_pick_cards"] = []
    out["trend_held_add_cards"] = []
    st = _state_of(trend_state)
    if st is None:
        return out
    if st == STATE_CLEAR:
        out["trend_read"] = (f"Market trend: S&P 500 reads {_label(trend_state)} "
                             f"(as of {_close(trend_state)}) — new entries aren't held "
                             "by the trend.")
        return out
    out["trend_hold"] = dict(trend_state)
    eh = grow.get("entry_hold")
    if isinstance(eh, dict) or grow.get("tone") == "bear":
        if isinstance(eh, dict):
            merged = dict(eh)
            clause = also_clause(trend_state, after_close=eh.get("phase") == "after_close")
            extra = also_clears(trend_state)
            base_banner = eh.get("banner")
            merged["banner"] = f"{base_banner} {clause}" if base_banner else clause
            base_clears = eh.get("clears_when")
            merged["clears_when"] = f"{base_clears}, and {extra}" if base_clears else extra
            # Which trend check also holds the day, for the wordings that read the hold
            # alone (hold_reasons.adds_paused_label: "until the market opens" is false).
            merged["also_check"] = CHECK_TREND if st == STATE_HOLD else CHECK_UNREAD
            out["entry_hold"] = merged
        return out
    hold = grow_hold(trend_state)
    gate_id = GROW_GATE_ID if st == STATE_HOLD else None
    out["entry_hold"] = hold
    entry = {"check": hold["check"], "reason": _hold_reason(trend_state) if st == STATE_HOLD
             else _unread_reason_long(),
             "clears_when": _CLEARS_HOLD if st == STATE_HOLD else _CLEARS_UNREAD}
    out["trend_held_picks"] = [
        _held_item(_pick_view(p), entry, gate_id)
        for p in _lst(grow.get("new_picks")) if isinstance(p, dict)]
    out["trend_held_adds"] = [
        _held_item(_add_view(a, add_prices), entry, gate_id)
        for a in _lst(grow.get("add_positions")) if isinstance(a, dict)]
    out["trend_held_pick_cards"] = [_card_copy(p) for p in _lst(grow.get("new_picks"))
                                    if isinstance(p, dict)]
    out["trend_held_add_cards"] = [_card_copy(a) for a in _lst(grow.get("add_positions"))
                                   if isinstance(a, dict)]
    out["trend_held_other"] = (
        [dict(i, held_from="overflow_picks")
         for i in _lst(grow.get("overflow_picks")) if isinstance(i, dict)]
        + [dict(i, held_from="flat_day_held")
           for i in _lst(grow.get("flat_day_held")) if isinstance(i, dict)])
    out["new_picks"] = []
    out["add_positions"] = []
    out["overflow_picks"] = []
    out["flat_day_held"] = []
    return out


# ── memo signature, cron failure line, Watchlist banner ──────────────────────

def signature(trend_state) -> tuple:
    """``(as_of_iso, state, label)`` for a memo signature: a trend flip or a new
    session changes it. Not wired is ``(None, None, None)``."""
    if not isinstance(trend_state, dict):
        return (None, None, None)
    return (trend_state.get("as_of"), _state_of(trend_state), trend_state.get("spx_label"))


def _unknown(v) -> bool:
    if isinstance(v, dict):
        return v.get("state") == STATE_UNKNOWN
    return v == STATE_UNKNOWN


def _failure_cause(payload, entry_run) -> "str | None":
    """The cause text of the unknown trend state a cron run carries (display only)."""
    try:
        diag = payload.get("diag") if isinstance(payload, dict) else None
        for v in ((diag.get("trend_hold") if isinstance(diag, dict) else None),
                  (entry_run.get("trend_state") if isinstance(entry_run, dict) else None)):
            c = _cause(v)
            if c:
                return c
    except Exception:
        pass
    return None


def failure_line(payload=None, entry_run=None) -> "str | None":
    """The cron failure line when this run's S&P 500 trend was unreadable, else None.

    Fires only for ``unknown`` (a hold or a clear is not a failure): when
    ``payload["diag"]["trend_hold"]`` (the state dict, or its bare state string) or
    ``entry_run["trend_state"]`` is unknown. Never raises."""
    try:
        diag = payload.get("diag") if isinstance(payload, dict) else None
        unread = isinstance(diag, dict) and _unknown(diag.get("trend_hold"))
        if not unread and isinstance(entry_run, dict):
            unread = _unknown(entry_run.get("trend_state"))
        if unread:
            c = _failure_cause(payload, entry_run)
            return ("trend_unread: the S&P 500 trend couldn't be read"
                    + (f" ({c})" if c else "")
                    + " — no buy-list, intraday pick or Watchlist Enter Now this run")
        return None
    except Exception:
        return None


def banner(trend_state, held_names, after_close: bool = False) -> "dict | None":
    """The 📋 Watchlist's ``{"title", "body"}`` trend block, else None (clear / not
    wired). ``held_names`` are the names held ONLY by this check (the caller decides).
    ``after_close`` (TrendAsOfEveningWording): a hold's body gains
    ``_AFTER_CLOSE_SENTENCE`` before "Clears ..."."""
    st = _state_of(trend_state)
    if st is None or st == STATE_CLEAR:
        return None
    names = [str(n) for n in (held_names if isinstance(held_names, (list, tuple)) else [])]
    n = len(names)
    lead = (f"{n} name{'s' if n != 1 else ''} would otherwise be Ready: "
            f"{', '.join(names)}. " if n else "")
    if st == STATE_HOLD:
        spx = trend_state.get("spx_reason")
        why = f" ({spx})" if spx else ""
        late = f"{_AFTER_CLOSE_SENTENCE} " if after_close else ""
        return {
            "title": f"📉 Trend hold — S&P 500 is {_label(trend_state)} "
                     f"(as of {_close(trend_state)})",
            "body": (f"New entries are held while the S&P 500's trend label is "
                     f"{_HOLD_TEXT}{why}. {lead}{late}Clears {_CLEARS_HOLD}."),
        }
    c = _cause(trend_state)
    if c:
        return {
            "title": "Market trend couldn't be read — new entries held",
            "body": (f"{lead}{c}, so the app can't tell whether the S&P 500's trend label is "
                     f"{_HOLD_TEXT} and holds new entries rather than assume it isn't."),
        }
    return {
        "title": "Market trend couldn't be read — new entries held",
        "body": (f"{lead}The app can't tell whether the S&P 500's trend label is "
                 f"{_HOLD_TEXT}, so it holds new entries rather than assume it isn't. "
                 f"Clears when {_CLEARS_UNREAD}."),
    }

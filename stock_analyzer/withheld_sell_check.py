"""A held name whose composite score is withheld has no Sell-signal decision; Act Today says so (pure).

Why this exists (bug-register row WithheldCompositeSellUnchecked, S1; the live case is a 27-session
listing whose Technical pillar is withheld for too little history): the composite Sell signal can't be
decided for a held name whose composite is withheld, and the deterioration exit needs a 50-bar average,
so on a quiet day 🏠 Act Today said nothing about the name: a check that can't run read as clean. This
module is the one place that words it, by name, with the cause, what still protects the name and what
clears it. A surface prints these lines instead of re-deriving the decision.

The line hints at NO sale (owner rule, absolute): with a live stop a "consider a trim" would be a second
voice beside the stop. It says only that there is no Sell-signal decision and what still runs.

Two causes (`cause`, mirroring `util.score_withheld_banner_text`):
  * "young": the Technical pillar is withheld for too little price history. A known state with a date,
    not a failed check: the line prints, the Act Today header does not step down (owner Q3 = A).
  * "outage": anything else (fundamentals or valuation unreadable, or a Technical reading that
    couldn't be computed on a long enough history). A failed check: `outage_item` is a
    `sell_check_notice` item (K7), so the header steps down through the existing notice-count path.

Input: the `port_df.attrs["score_withheld"]` list (`portfolio.build_portfolio_df`): per entry `ticker`,
`missing`, `t_bars`, `stop_state`, `manual_stop`, `stop_reason`. No constant of its own: the floors are
`TECHNICAL_MIN_BARS` and `HELD_STOP_MIN_BARS` from constants.py.

Pure: no clock, no streamlit, no db. Never raises. A non-list input reads as None (unread), never [].
Every line is markdown-safe for `st.caption` / `st.warning`: no "**", and a dollar sign only as `\\$`.
"""
from __future__ import annotations

import math

from stock_analyzer.constants import HELD_STOP_MIN_BARS, TECHNICAL_MIN_BARS
from stock_analyzer.pillar_availability import technical_history_short

KIND = "composite_withheld"
_UNREAD_TERM = ("unread",)


def _tick(value) -> str:
    """A display ticker: stripped, upper-cased, markup characters removed; "" if unusable."""
    try:
        t = str(value).strip().upper()
    except Exception:
        return ""
    for ch in "$<>*\\":
        t = t.replace(ch, "")
    t = t.strip()
    return "" if t in ("", "NAN", "NONE") else t


def _rows(withheld):
    """The usable entries (dicts with a ticker), or None for a non-list input."""
    if not isinstance(withheld, (list, tuple)):
        return None
    return [r for r in withheld if isinstance(r, dict) and _tick(r.get("ticker"))]


def entries(withheld):
    """The `score_withheld` entries that carry a ticker. None (unread) for None or any non-list
    input; [] when the list is empty (checked, nothing withheld). Never raises."""
    try:
        return _rows(withheld)
    except Exception:
        return None


def _missing(entry) -> list:
    m = entry.get("missing") if isinstance(entry, dict) else None
    return [str(x) for x in m] if isinstance(m, (list, tuple)) else []


def _bars(entry):
    """`t_bars` as a non-negative int, else None (unreadable)."""
    v = entry.get("t_bars") if isinstance(entry, dict) else None
    if isinstance(v, bool):
        return None
    try:
        n = int(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return n if n >= 0 else None


def _stop_state(entry) -> str:
    s = entry.get("stop_state") if isinstance(entry, dict) else None
    return s if s in ("manual", "none") else "auto"          # a legacy / missing value is "auto"


def cause(entry) -> str:
    """"young" (the Technical pillar is withheld and the history is short or unknown) or "outage"
    (anything else, incl. a legacy entry with no `missing`). Mirrors `util.score_withheld_banner_text`
    except that young wins here: a short-history row missing Technical AND another pillar is "young"
    here but appears in both banner lists. No Sell-signal decision is possible while it is young
    either way, and the young line says what clears it."""
    try:
        if "Technical" in _missing(entry) and technical_history_short(
                entry.get("t_bars") if isinstance(entry, dict) else None):
            return "young"
    except Exception:
        pass
    return "outage"


def _manual_price(entry):
    """The owner's manual stop as a markdown-safe "\\$12.34", or None when unreadable."""
    try:
        p = float(entry.get("manual_stop"))
    except (TypeError, ValueError, AttributeError, OverflowError):
        return None
    if not math.isfinite(p) or p <= 0:
        return None
    return "\\$" + f"{p:.2f}"


def _join(names) -> str:
    names = list(names)
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


_SET_OWN_STOP = "set your own stop under the stop warning on 🏠 Home, or place one at your broker."


def _no_stop(entry) -> str:
    """The "no stop" opener for a stop_state "none" entry: a short history says the floor (a stop can
    be built once it is met); any other reason says none could be built."""
    if entry.get("stop_reason") == "short_history":
        return f"No stop can be built yet ({HELD_STOP_MIN_BARS} sessions needed)"
    return "No stop could be built for it"


def _mine(entry) -> str:
    """"Your manual stop (\\$12.34)", or "Your manual stop" when the price is unreadable."""
    price = _manual_price(entry)
    return f"Your manual stop ({price})" if price else "Your manual stop"


def _young_line(t: str, entry) -> str:
    bars = _bars(entry)
    have = f"it has {bars}" if bars is not None else f"{TECHNICAL_MIN_BARS} sessions needed"
    lead = (f"No decision on {t}'s Sell signal: its composite score is withheld until its price "
            f"history reaches {TECHNICAL_MIN_BARS} sessions ({have}), and the trend-break exit "
            "can't assess it until then either.")
    state = _stop_state(entry)
    if state == "manual":
        return f"{lead} {_mine(entry)} and concentration limits still run."
    if state == "none":
        return f"{lead} {_no_stop(entry)}, so only concentration limits run: {_SET_OWN_STOP}"
    return f"{lead} Its stop and concentration limits still run."


def _outage_what(entry) -> str:
    labels = [m for m in _missing(entry) if m]
    if not labels:
        return "its company fundamentals"                    # a legacy entry: the original wording
    return f"the {_join(labels)} pillar" + ("s" if len(labels) > 1 else "")


def _outage_runs(entry) -> str:
    """What still protects an outage name, by its stop state (the deterioration exit only at or above
    the history floor, where it can assess the name)."""
    bars = _bars(entry)
    exit_ok = bars is not None and bars >= TECHNICAL_MIN_BARS
    state = _stop_state(entry)
    if state == "manual":
        mine = _mine(entry)
        return (f"{mine}, the deterioration exit and concentration limits still run." if exit_ok
                else f"{mine} and concentration limits still run.")
    if state == "none":
        only = ("only the deterioration exit and concentration limits run" if exit_ok
                else "only concentration limits run")
        return f"{_no_stop(entry)}, so {only}: {_SET_OWN_STOP}"
    return ("Its stop, the deterioration exit and concentration limits still run." if exit_ok
            else "Its stop and concentration limits still run.")


def _outage_line(t: str, entry) -> str:
    labels = _missing(entry)
    if labels == ["Technical"]:
        clears = "its price readings compute again"
    elif labels == ["Expense ratio"]:
        clears = "its expense ratio can be read"             # an ETF: the one input is the expense ratio
    else:
        clears = "its fundamentals read again"
    return (f"No decision on {t}'s Sell signal: its composite score is withheld "
            f"({_outage_what(entry)} couldn't be measured today). {_outage_runs(entry)} "
            f"This clears when {clears} (🔄 Refresh All Data).")


def line(entry) -> str:
    """The one Act Today line for a withheld holding: no Sell-signal decision, the cause, what still
    protects it and what clears it. Never says or implies a sale. Never raises."""
    try:
        t = _tick(entry.get("ticker"))
        if not t:
            raise ValueError("no ticker")
        return _young_line(t, entry) if cause(entry) == "young" else _outage_line(t, entry)
    except Exception:
        return "No decision on a held name's Sell signal: its composite score is withheld."


_UNREAD_ITEM_SHORT = "withheld-score read couldn't be checked"
_UNREAD_ITEM_TEXT = ("No decision on Sell signals for any held name whose composite score may be "
                     "withheld: the withheld-score read couldn't be checked today. Each name's stop "
                     "where it has one, and concentration limits, still run. This clears when the "
                     "portfolio reads again (🔄 Refresh All Data).")


def outage_item(rows, owned=None):
    """A `sell_check_notice`-shaped item ({"kind", "short", "text"}) for the OUTAGE names only (a
    failed check steps the Act Today header down; a young name is a known state and doesn't, owner
    Q3 = A). An UNREADABLE read (None or any non-list) is itself a failed check and returns the
    unread item, so the header steps down (F-334: a check that couldn't run is never an all-clear);
    the caller passes only a value it actually published (`sell_check_notice` skips an absent key).
    `owned` (an iterable of tickers that already own an active Act Today card) is left out of the
    names: the card is that name's decision, so one name has one voice; the unread item ignores it
    (it names no ticker), and a non-iterable `owned` reads as None. None when the list holds no
    outage name that isn't owned. Never raises."""
    try:
        good = _rows(rows)
        if good is None:
            return {"kind": KIND, "short": _UNREAD_ITEM_SHORT, "text": _UNREAD_ITEM_TEXT}
        if not good:
            return None
        try:
            skip = {_tick(x) for x in owned} if owned is not None else set()
        except TypeError:
            skip = set()
        skip.discard("")
        names = sorted({_tick(r.get("ticker")) for r in good if cause(r) == "outage"} - skip)
        if not names:
            return None
        one = len(names) == 1
        short = f"Sell-signal check couldn't run on {', '.join(names)}"
        text = (f"No decision on the Sell signal for {_join(names)}: "
                f"{'its' if one else 'their'} composite score is withheld because the data behind "
                f"{'it' if one else 'them'} couldn't be read today. "
                f"{'Its' if one else 'Each name' + chr(39) + 's'} stop where it has one, and "
                "concentration limits, still run. This clears when the data reads again "
                "(🔄 Refresh All Data).")
        return {"kind": KIND, "short": short, "text": text}
    except Exception:
        return None


def subject_ticker(item) -> str:
    """The upper-case ticker an Act Today item is about: its `ticker`, else `action["trim_ticker"]`
    when `action` is a dict (a macro trim carries ticker=None); "" when neither. The public twin of
    `decision_bucket._ticker`, isinstance-guarded. Never raises."""
    try:
        if not isinstance(item, dict):
            return ""
        t = item.get("ticker")
        if t:
            return str(t).upper()
        act = item.get("action")
        if isinstance(act, dict):
            return str(act.get("trim_ticker") or "").upper()
    except Exception:
        pass
    return ""


def render_lines(sell_inputs, owned=None) -> list:
    """The Act Today lines for the Brief's `sell_inputs` dict: one per withheld holding, except a name
    in `owned` (an iterable of upper-case tickers that already own an active Act Today card: the card
    is that name's decision, so one name has one voice). [] when `sell_inputs` isn't a dict or doesn't
    carry the key (a Brief that didn't wire it), and [] when the read is present but unreadable: the
    K7 unread item (`outage_item`, header plus warning) owns that voice. `owned=None` drops nothing.
    Never raises."""
    try:
        if not isinstance(sell_inputs, dict) or "composite_withheld" not in sell_inputs:
            return []
        rows = _rows(sell_inputs["composite_withheld"])
        if rows is None:
            return []
        skip = {_tick(x) for x in owned} if owned is not None else set()
        skip.discard("")
        return [line(r) for r in rows if _tick(r.get("ticker")) not in skip]
    except Exception:
        return []


def memo_term(withheld) -> tuple:
    """The memo-signature term: sorted (ticker, cause, t_bars, stop_state, missing labels) per entry,
    so a name that crosses the history floor, a stop that appears or goes, a change in what is
    missing or a new withheld name rebuilds the Brief. ("unread",) for an unreadable input. Never
    raises."""
    try:
        rows = _rows(withheld)
        if rows is None:
            return _UNREAD_TERM
        return tuple(sorted(((_tick(r.get("ticker")), cause(r), _bars(r), _stop_state(r),
                              tuple(_missing(r))) for r in rows), key=repr))
    except Exception:
        return _UNREAD_TERM

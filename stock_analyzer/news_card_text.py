"""Pure text for the Brief's news / watch cards (B2 chunk 1, docs/plans/b2-brief-news-pass.md).

One place for the sentences that sit on a name's critical-news Act card, its negative-news
Watch and its deterioration Watch, so the Act card, the Review list and the breach-alternate
pass cannot word the same fact two ways.

  CriticalNewsHidesDetWatch  `det_watch_line` / `det_watch_payload`: the deterioration Watch the
                             news card hides on the same name, carried as one sentence on the
                             card's trigger plus the structured keys the exit_signals capture reads.
  DetWatchSilencesNews       `det_news_note` / `without_note`: the negative headline folded onto a
                             deterioration Watch instead of a second card.
  NewsWatchStopAdvice        `stop_fact`: the stop already in force, read from the same port_df
                             Stop / Gap to Stop (%) / Stop Type the 📍 approaching-stop card reads.
                             It states a fact and never advises a tighter stop (#28); the 📍 card
                             owns that advice, so `point_to_stop_card` only points at it.
  PremortemNewsHoldWording   `directive(premortem=True)`: a name with a fired pre-mortem commitment
                             is not told "Hold for now".

No threshold lives here: nothing in this module decides anything from a constants.py value. The
`gap > 0` test is the sign of the gap (a breach is a gap at or below zero, as `_act_today` already
reads it), not a band. Plain text only: no markdown markers and at most one `$` per field, since
these strings render inside raw HTML.
"""
from __future__ import annotations

import math

from stock_analyzer import sell_card_owner, stop_breach_text

STOP_CARD_POINTER = "See the 📍 stop card on this name for the stop."

_HOLD_LEAD = "Hold for now."
_PREMORTEM_LEAD = "This news may be what changed; decide on the 🎯 card for this name."
_THESIS_TAIL = "Re-evaluate the thesis after the news is confirmed."

# The deterioration Watch's own escalation sentence (the same wording `_review_list` gives the
# Watch's trigger), so the news card's line never reads differently from the Watch it replaces.
_DET_ESCALATION = "a 2-of-3 close below the trend with market underperformance → TRIM."

# The Review action types of the 📍 stop card (`_review_list` section 1).
_STOP_CARD_TYPES = frozenset({"TIGHTEN_ONLY", "TRIM_AND_TIGHTEN"})


def _num(v):
    """`v` as a finite float, else None (None, NaN, inf, a bool or a non-number)."""
    if v is None or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


# -- NewsWatchStopAdvice ----------------------------------------------------------------------

def stop_fact(stop, gap, stop_type) -> str:
    """One sentence stating the stop in force and where the price sits against it. Never advice.

    `stop` / `gap` / `stop_type` are the port_df `Stop` / `Gap to Stop (%)` / `Stop Type` of the
    name's row (the columns the 📍 card reads).
      no stop (None, NaN, <= 0, or the "Stop Unavailable" label) -> "No stop is in force ..."
      gap above 0                                                -> "Your <noun>: $X, N% below the price."
      gap unmeasured                                             -> the stop price, the gap unmeasured
      gap at or below 0                                          -> time-neutral: the price was at or
                                                                    below the stop when the Brief was built
    The last branch says "when this Brief was built" and not "now": the gap is the build-time
    column, and under the breach-alternate pass a recovered breach is exactly this case."""
    label = stop_type.strip() if isinstance(stop_type, str) else ""
    s = _num(stop)
    if s is None or s <= 0 or label == "Stop Unavailable":
        return "No stop is in force on this name."
    noun = stop_breach_text.stop_noun(label)
    px = f"${s:.2f}"
    g = _num(gap)
    if g is None:
        return f"Your {noun} is {px}; the gap to the price could not be measured."
    if g > 0:
        return f"Your {noun}: {px}, {g:.1f}% below the price."
    return f"The price was at or below your {noun} ({px}) when this Brief was built."


def directive(stop_sentence, *, premortem: bool = False) -> str:
    """The critical-news card's directive: a lead, the stop fact, the thesis tail.

    The lead is "Hold for now." unless the name also carries a fired pre-mortem card
    (`premortem=True`), where "hold" beside the investor's own exit commitment would read as a
    nudge to break it; then it points at the 🎯 card. The stop fact stays in both."""
    lead = _PREMORTEM_LEAD if premortem else _HOLD_LEAD
    return " ".join(p for p in (lead, str(stop_sentence or "").strip(), _THESIS_TAIL) if p)


def point_to_stop_card(act, review):
    """Add the pointer to a critical-news Act card whose name also has a 📍 stop card
    (TIGHTEN_ONLY / TRIM_AND_TIGHTEN) in `review`, and keep the card's `reason` in step.

    Mutates `act`'s dicts in place and returns `act`. Idempotent. A malformed container or
    item is skipped, never raised."""
    if not isinstance(act, list):
        return act
    named: set = set()
    for it in (review if isinstance(review, list) else ()):
        if not isinstance(it, dict):
            continue
        a = it.get("action")
        if isinstance(a, dict) and a.get("type") in _STOP_CARD_TYPES:
            t = str(it.get("ticker") or "").strip().upper()
            if t:
                named.add(t)
    if not named:
        return act
    for card in act:
        if not isinstance(card, dict) or card.get("kind") != "critical_news":
            continue
        if str(card.get("ticker") or "").strip().upper() not in named:
            continue
        old = str(card.get("directive") or "")
        if STOP_CARD_POINTER in old:
            continue
        new = f"{old} {STOP_CARD_POINTER}".strip()
        card["directive"] = new
        reason = str(card.get("reason") or "")
        if old and old in reason:
            card["reason"] = reason.replace(old, new, 1)
        else:
            card["reason"] = f"{reason} {STOP_CARD_POINTER}".strip()
    return act


# -- CriticalNewsHidesDetWatch ---------------------------------------------------------------

def det_watch_line(d) -> str:
    """The hidden deterioration Watch's state and escalation as one sentence for the news
    card's trigger, from the Watch payload `d` (`exit_advisor.assess_holding`'s dict). The trend
    length is the payload's own `trend_ma`, never a literal. A fallback-basis peak adds the
    same caveat the Watch card carries (`sell_card_owner.peak_caveat`). "" for a payload that
    lacks the figures: never a half-built sentence."""
    if not isinstance(d, dict):
        return ""
    dd, peak, ma = _num(d.get("dd_from_peak_pct")), _num(d.get("peak")), d.get("trend_ma")
    if dd is None or peak is None or ma is None or isinstance(ma, bool):
        return ""
    line = (f"Also on the early-deterioration watch: down {dd:.1f}% from the ${peak:.2f} peak, "
            f"below the {ma}-day trend; {_DET_ESCALATION}")
    caveat = sell_card_owner.peak_caveat(d.get("peak_basis"), d.get("ticker"))
    return f"{line} {caveat}" if caveat else line


def det_watch_payload(d) -> dict:
    """The structured `det_watch` keys carried on the news card, so `exit_signal_capture.
    watch_payloads` can record the WATCH row the Review list no longer holds."""
    src = d if isinstance(d, dict) else {}
    return {k: src.get(k) for k in (
        "dd_from_peak_pct", "peak", "trend_ma", "price", "pnl_pct",
        "below_ma_count", "rel_strength", "peak_basis")}


# -- DetWatchSilencesNews -----------------------------------------------------------------------

def det_news_note(headline, compound, n_negative, window_label) -> str:
    """The negative-news sentence appended to a deterioration Watch's `why`."""
    c = _num(compound)
    worst = f"{c:+.2f}" if c is not None else "unscored"
    # One line: a blank line inside a raw feed headline would end the card's HTML block in
    # st.markdown, after which `$` / `**` render as markdown (B2 C1 review note 1).
    h = " ".join(str(headline or "news").split()) or "news"
    if n_negative == 1:
        lead = f"Also one negative headline since {window_label} (sentiment {worst})"
    else:
        lead = f"Also {n_negative} negative headlines since {window_label} (worst {worst})"
    return f"{lead}: \"{h}\"."


def without_note(text, note) -> str:
    """`text` with `note` (and the space before it) removed; `text` unchanged when `note` is
    empty or absent."""
    t = str(text or "")
    n = str(note or "")
    if not n or n not in t:
        return t
    return t.replace(" " + n, "", 1).replace(n, "", 1).strip()

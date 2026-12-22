"""The ONE decision line 📈 Analysis states under a ticker's verdict.

Batch 1b C1a (docs/plans/batch-1b-golden-rule-legs.md, owner Q1 = B). The verdict rationale
under the score is a description; the app's decision sits in one line beside it, and that line
is RELAYED from decisions the app already makes, never decided here:

* NOT held: the 🚪 entry decision (``buy_decision.research_view``: Buy today / held by a gate /
  not a buy / no decision), the same call 🏠 Research a Stock makes.
* Held, label Hold / Buy / Strong Buy: Grow Today's add call (``research_view`` again).
* Held, label Sell / Strong Sell: Act Today's sell state (``buy_decision.held_sell_line``): the
  name is sold today, its held stop is breached now, checked and not sold, or the check could
  not run.
* Withheld verdict: no line (the page's "🚫 Verdict withheld" banner is the statement there).

Pure: no streamlit, no I/O, no threshold (every value lives in the modules it relays from).
``decision_line`` never raises: any failure is the "No decision — the buy check couldn't run"
view, grey.
"""
from __future__ import annotations

import logging

from stock_analyzer import buy_decision

_SELL_LABELS = ("Sell", "Strong Sell")
# The "Not an entry today" / "Not an add today" banners carry a reason body and a source line;
# every other view's body points at Research-only wording ("▶ Analyze"), so Analysis drops it.
_BANNER_BADGES = ("Not an entry today", "Not an add today")
_BREACHED_DEFAULT = "Your held stop is breached — exit per Act Today's stop rule."


def _line(text, tone, body="", source=None) -> dict:
    return {"text": str(text), "tone": tone, "body": body or "", "source": source}


def _crash_line() -> dict:
    return _line(buy_decision._crash_view()["title"], "grey")


def _held_sell_line(held_sell, view, breach_caption) -> dict:
    """The line for a HELD Sell / Strong Sell from ``held_sell_line``'s state."""
    state = held_sell.get("state")
    if state == "sold":
        # Act Today's own sell line (the view's title), red: Act Today sells the name today.
        return _line(view["title"], "red")
    if state == "breached":
        cap = breach_caption.replace("\\$", "$") if isinstance(breach_caption, str) else ""
        return _line(cap.strip() or _BREACHED_DEFAULT, "red")
    line = held_sell.get("line")
    if state in ("not_sold", "unknown") and isinstance(line, str) and line:
        return _line(line, "grey")
    return _crash_line()


def decision_line(decision, *, view, held_sell, breach_caption) -> "dict | None":
    """``{"text", "tone", "body", "source"}`` for the one decision line, or None.

    ``decision`` is ``buy_decision.decide``'s dict; ``view`` is ``buy_decision.research_view``'s
    dict for the same ticker (built by the caller from the Analysis page's own plan);
    ``held_sell`` is ``buy_decision.held_sell_line``'s dict (read only for a held Sell / Strong
    Sell); ``breach_caption`` is ``held_stop_view.held_exit_stop_caption``'s text for that name
    (used for a breached stop; ``$`` escapes are dropped, the page escapes at render).
    ``tone`` is green / amber / grey / red. ``body`` / ``source`` are set only when the view is
    the "Not an entry today" / "Not an add today" banner (its reason and source line). None for
    a withheld verdict. Never raises."""
    try:
        if not isinstance(decision, dict):
            return _crash_line()
        if decision.get("basis") == "withheld":
            return None
        if not isinstance(view, dict):
            return _crash_line()
        title = view["title"]
        tone = view["tone"]
        if (decision.get("held") is True and decision.get("label") in _SELL_LABELS
                and decision.get("decide_crashed") is not True
                and decision.get("unpriced") is not True
                and decision.get("holdings_unknown") is not True):
            return _held_sell_line(
                held_sell if isinstance(held_sell, dict) else {}, view, breach_caption)
        if view.get("badge") in _BANNER_BADGES:
            return _line(title, tone, view.get("body"), view.get("source"))
        return _line(title, tone)
    except Exception:
        logging.getLogger(__name__).exception("analysis_verdict_line.decision_line crashed")
        return _crash_line()

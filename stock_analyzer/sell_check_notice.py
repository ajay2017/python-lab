"""Which of today's sell checks couldn't fully run, and how every surface says so (pure).

Why this exists (docs/plans/sell-check-unread-3c.md, C4a; bug-register rows
DetSpyFail-Home and the "all-clear over an unchecked sell check" class): two of the
Brief's sell checks can fail on data and, on a quiet day, read as "nothing to act on":

* the de-risk (risk-off) check (`risk_off_check.derisk_unchecked`: the Brief's
  `risk_off_unchecked` dict, with a "short" since C4a);
* the deterioration check, when the S&P 500 6-month history couldn't be read (or is
  too short) so the relative-strength leg couldn't run and only drawdown depth was
  judged (the Brief's `deterioration_basis == "depth_only"`, C4b).

This module is the ONE place that decides which of them are in play (`items`) and
words them for Home's Act Today header and warnings, the Summary page, the dock (via
the header short), the Signals headline and the AI snapshot. A surface prints these
lines instead of re-deriving the decision, so they cannot drift (the
decision-consistency plan registers this as the single source for "not an all-clear").

Display only: it never creates, removes or resizes a card, and arming of the
risk-off trim is untouched. No constant, no threshold. Reads a Brief with `.get`, so
a Brief memoised before these keys existed reads as "nothing extra to say" (the
risk-off item keeps working off `risk_off_unchecked`, with the legacy short).

Pure: no clock, no streamlit, no db. Never raises. Plain text only (no `$`, no `**`,
no HTML), so every line is safe in `st.warning` / `st.caption`.
"""
from __future__ import annotations

from stock_analyzer import protective_coverage
from stock_analyzer import risk_off_check

KIND_DETERIORATION = "deterioration_depth_only"
KIND_RISK_OFF = "risk_off"

DEPTH_ONLY_SHORT = "exit check couldn't fully run"
_MANY_SHORT = "{n} sell checks couldn't fully run"
_NO_TRADE = "No trade calls today, but this is not an all-clear: "
_SNAPSHOT_HEAD = ("Sell checks that couldn't run today (say this in the narrative; "
                  "today is not an all-clear):")


def _depth_only_text() -> str:
    """The email footer's depth-only sentence, verbatim (one wording source)."""
    try:
        lines = protective_coverage.email_lines(
            None, lane="premarket", deterioration_basis="depth_only")
        if lines:
            return str(lines[0])
    except Exception:
        pass
    return "Deterioration exits were checked on drawdown depth only today."


def _risk_off_item(value):
    """The risk-off item, or None when the check ran / the value isn't a disclosure."""
    if not isinstance(value, dict):
        return None
    text = value.get("text")
    if not isinstance(text, str) or not text.strip():
        return None
    short = value.get("short")
    if not isinstance(short, str) or not short.strip():
        short = risk_off_check.SHORT_NOT      # a Brief memoised before C4a has no short
    return {"kind": KIND_RISK_OFF, "short": short, "text": text}


def items(daily_brief):
    """[{"kind", "short", "text"}] of the sell checks that couldn't fully run, in the
    order deterioration_depth_only then risk_off; [] when the Brief lists none; None
    when `daily_brief` is not a dict (no Brief to read: the caller's own offline /
    not-built wording applies, never an all-clear from here)."""
    try:
        if not isinstance(daily_brief, dict):
            return None
        out = []
        if daily_brief.get("deterioration_basis") == "depth_only":
            out.append({"kind": KIND_DETERIORATION, "short": DEPTH_ONLY_SHORT,
                        "text": _depth_only_text()})
        ro = _risk_off_item(daily_brief.get("risk_off_unchecked"))
        if ro is not None:
            out.append(ro)
        return out
    except Exception:
        return None


def _clean(its) -> list:
    """The usable items of `its` (dicts with a short and a text); [] for anything else."""
    if not isinstance(its, (list, tuple)):
        return []
    return [i for i in its if isinstance(i, dict)
            and isinstance(i.get("short"), str) and isinstance(i.get("text"), str)]


def header_short(its):
    """One item: its short. Two or more: "N sell checks couldn't fully run". None when
    there is nothing to say."""
    good = _clean(its)
    if not good:
        return None
    if len(good) == 1:
        return good[0]["short"]
    return _MANY_SHORT.format(n=len(good))


def heading(its):
    """`header_short` with a capital first letter (a sentence start), or None."""
    short = header_short(its)
    if not short:
        return None
    return short[0].upper() + short[1:]


def _says(short: str, n: int) -> str:
    """"the exit check couldn't fully run" for one item; "2 sell checks ..." for more."""
    return f"the {short}" if n == 1 else short


def warning_lines(its) -> list:
    """Home's st.warning lines under the Act Today header: one per item."""
    return ["⚠️ " + i["text"] for i in _clean(its)]


def summary_lines(its, has_act) -> list:
    """The Summary page's st.warning lines. With an Act item each is the plain
    warning; without one the first says "No trade calls today, but this is not an
    all-clear: " (a risk-off-only day reads byte-identical to before C4a)."""
    lines = warning_lines(its)
    if lines and not has_act:
        first = _clean(its)[0]["text"]
        lines[0] = "⚠️ " + _NO_TRADE + first
    return lines


def no_trade_caption(its):
    """Home's caption under the header on a day with no trade call, or None."""
    short = header_short(its)
    if short is None:
        return None
    return f"{_NO_TRADE}{_says(short, len(_clean(its)))} (see above)."


def signals_head(head, its, brief_state):
    """The 📡 Signals headline, stepped down when a sell check couldn't run.

    A green "clear" headline becomes {"kind": "unchecked", ...} (the caller renders
    it amber) only when the Brief was built ("ok") and lists at least one item. Act,
    attention, resolved, offline and every other headline pass through untouched
    (the same object)."""
    try:
        if not isinstance(head, dict) or head.get("kind") != "clear" or brief_state != "ok":
            return head
        short = header_short(its)
        if short is None:
            return head
        text = ("⚠️ No signal-driven actions, but this is not an all-clear: today's Brief "
                f"says {_says(short, len(_clean(its)))} (see 🏠 Home).")
        return {"kind": "unchecked", "text": text, "note": head.get("note")}
    except Exception:
        return head


def snapshot_lines(its) -> list:
    """The AI snapshot prompt block: a header line then "- {text}" per item; [] when
    nothing couldn't run."""
    good = _clean(its)
    if not good:
        return []
    return [_SNAPSHOT_HEAD] + ["- " + i["text"] for i in good]

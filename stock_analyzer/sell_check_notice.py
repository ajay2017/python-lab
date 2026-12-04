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

from stock_analyzer import benchmark_age
from stock_analyzer import protective_coverage
from stock_analyzer import risk_off_check

KIND_DETERIORATION = "deterioration_depth_only"
KIND_RISK_OFF = "risk_off"
KIND_BENCHMARK = "benchmark_stale"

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


def _benchmark_item(kept):
    """The "de-risk check read old data" item (sell-check 3C C8, BenchmarkBarAge): the KEPT stale
    legs only (a stale leg that reads risk-off, so the check ran and armed on an old bar), or
    None when there are none. The text has no leading warning sign: every surface adds its own."""
    short = benchmark_age.kept_short(kept)
    text = benchmark_age.note(kept, icon=False)
    if short is None or text is None:
        return None
    return {"kind": KIND_BENCHMARK, "short": short, "text": text}


def items(daily_brief):
    """[{"kind", "short", "text"}] of the sell checks that couldn't fully run, in the
    order deterioration_depth_only, risk_off, then benchmark_stale. A stale VIX / S&P 500 leg
    is worded INSIDE the risk_off item's text when that item exists (dropped or kept); it gets
    its own benchmark_stale item only when a kept (tripped) leg produced de-risk trims
    (the Brief's `risk_off_armed`) and there is no risk_off item; [] when the Brief lists none; None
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
        dropped, kept = benchmark_age.split(daily_brief.get("benchmark_stale"))
        if ro is not None:
            # The de-risk check's own item is the one place a stale benchmark leg is worded: a
            # DROPPED clear leg is exactly why a leg reads unread, and a KEPT tripped leg is why
            # the regime armed (so a beta-unmeasured disclosure exists). The note joins its text
            # (short unchanged), so the header never counts one sell check twice.
            note = benchmark_age.note(dropped + kept, icon=False)
            if note:
                ro = {**ro, "text": ro["text"] + " " + note}
            out.append(ro)
        elif kept and daily_brief.get("risk_off_armed") is True:
            # No risk_off disclosure, but the check ran and produced trims on an old bar: its own
            # item. A calm book (no trim exists) and a Brief memoised before the key existed say
            # nothing; a dropped leg with no risk_off item impaired no sell check.
            bm = _benchmark_item(kept)
            if bm is not None:
                out.append(bm)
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


def _brief_says(its) -> str:
    """"the exit check couldn't fully run" / "2 sell checks couldn't fully run": the one
    phrase the Signals headline and its no-alerts line share. "" with nothing to say."""
    short = header_short(its)
    return _says(short, len(_clean(its))) if short else ""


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
                f"says {_brief_says(its)} (see 🏠 Home).")
        return {"kind": "unchecked", "text": text, "note": head.get("note")}
    except Exception:
        return head


_NO_ALERTS_NEUTRAL = ("No active alerts from today's signals; see the amber line above for "
                      "the sell checks that couldn't run.")
_NO_ALERTS_SELF = ("No active alerts from today's signals, but this is not an all-clear: "
                   "today's Brief says {says} (see 🏠 Home).")


def no_alerts_note(base_note, its, head_kind) -> dict:
    """{"text", "tone"} for 📡 Signals' no-alerts line (3C C6).

    `base_note` = `act_sell_mention.signals_no_alerts_note(...)`, a (kind, text) tuple
    with kind "success" (the green "within normal parameters" all-clear) or "info" (a
    live Act Today sell). `head_kind` = the Signals headline's kind AFTER `signals_head`.
    With usable `its` the green line steps down to a neutral one (tone "neutral"):

    * head kind "unchecked": the amber headline is drawn above, so the line points at it;
    * any other kind (incl. None / unknown; e.g. "none" on a day with a sized add, which
      draws no headline): a self-contained line that says the check itself, worded from
      the same phrase `signals_head` uses.

    Every other case returns the base note unchanged: tone "success" for the green one
    with no usable items, "info" for the Act Today sell line (already not green, and it
    names the sell). A base_note that isn't a (kind, text) pair never raises: a string
    is returned as the green note, anything else as empty text."""
    try:
        kind, text = base_note
    except Exception:
        return {"text": base_note if isinstance(base_note, str) else "", "tone": "success"}
    tone = "info" if kind == "info" else "success"
    if tone == "success" and _clean(its):
        if head_kind == "unchecked":
            return {"text": _NO_ALERTS_NEUTRAL, "tone": "neutral"}
        return {"text": _NO_ALERTS_SELF.format(says=_brief_says(its)), "tone": "neutral"}
    return {"text": text, "tone": tone}


def texts(its) -> list:
    """The item texts, in order (the AI snapshot card's list); [] for None / nothing."""
    return [i["text"] for i in _clean(its)]


def snapshot_lines(its) -> list:
    """The AI snapshot prompt block: a header line then "- {text}" per item; [] when
    nothing couldn't run."""
    good = texts(its)
    if not good:
        return []
    return [_SNAPSHOT_HEAD] + ["- " + t for t in good]

"""Surface wording for report-day earnings (#25 chunks 3-4, docs/plans/report-day-earnings.md).

`report_window.state` decides WHICH of NOT_TODAY / OPEN / MAYBE / OUT / CLOSED a held name that
reports today (or, ReportDayAhead, a session or more ahead: `rw["ahead"]`) is in; this module holds the small pure text/decision helpers each surface asks
once it has that state (Playbook, Brief, danger alert, Rebalancer trim note, Signals). The
owner's wording lives in `report_window`; nothing here adds a threshold or changes a phrase.

Every helper takes a `report_window.state` dict (or None = "no report-day state": a day other
than 0, or no clock) and never raises. With None every helper returns its caller's legacy
behaviour (None / the unchanged text).

  fields(rw)                       Playbook row keys {"report_window", "report_phrase"}
  reported_playbook(t, rw, sig)    the MONITOR "reported" Playbook card for OUT / CLOSED
  alert(ticker, earn, rw)          (level, msg) of the report-day danger alert, None for no rw
  rebalance_note(rw, note, n)      the Rebalancer trim note worded for OPEN / MAYBE
  conditional_card_text(text)      "Trim ..." card text as a MAYBE condition
  signals_view(earn, rw)           the Signals checklist line + Option B tip inputs

A day-ahead state (`rw["ahead"]`) carries its own dated phrase ("reports before Monday's (Dec 21)
open; ..."), so `alert` and `signals_view` word it without "today" and without a second date.
"""
from __future__ import annotations

from stock_analyzer import report_window as _rw
from stock_analyzer.text_fmt import share_word

PASSED_LENS = "The pre-report decision window has passed; standing rules apply."


def _cap(s) -> str:
    s = str(s or "")
    return s[:1].upper() + s[1:]


def _state(rw):
    try:
        return rw.get("state") if isinstance(rw, dict) else None
    except Exception:
        return None


def _ahead(rw) -> bool:
    """True for a day-ahead state (the report is on a later date). Never raises."""
    try:
        return bool(rw.get("ahead")) if isinstance(rw, dict) else False
    except Exception:
        return False


def _phrase(rw) -> str:
    try:
        p = rw.get("phrase") if isinstance(rw, dict) else None
        return p if isinstance(p, str) else ""
    except Exception:
        return ""


def applies(rw) -> bool:
    """True when the pre-report rule still runs (no state = it runs). Never raises."""
    return True if not isinstance(rw, dict) else _rw.pre_report_applies(rw)


def fields(rw) -> dict:
    """The two Playbook row keys: the state string and the phrase (both None with no state)."""
    return {"report_window": _state(rw), "report_phrase": (_phrase(rw) or None)}


def reported_playbook(ticker, rw, signal) -> tuple:
    """(action, priority, detail, institutional_lens, watch_reason) for a name whose pre-report
    window has passed (OUT / CLOSED): a MONITOR "reported" card with the owner's phrase and no
    share count. A Sell signal keeps its pointer to Act Today / Signals. A day-ahead CLOSED name
    (no session left, the report not out yet) has `watch_reason` "no_session", not "reported", so
    the Playbook keeps "If the report is negative, be prepared to exit at the open."."""
    detail = f"{ticker} {_phrase(rw)}. {_rw.NO_LONGER_APPLIES}"
    if "Sell" in str(signal or ""):
        detail += " " + _rw.SELL_SIGNAL_STANDS
    return ("MONITOR", "MEDIUM", detail, PASSED_LENS, "no_session" if _ahead(rw) else "reported")


def alert(ticker, earn, rw):
    """(level, msg) of the report-day earnings danger alert for a name reporting today or a
    session ahead, or None when `rw` is None / NOT_TODAY (the caller keeps its legacy text). A
    day-ahead phrase carries its own date, so " ({earn})" is not appended to it."""
    st = _state(rw)
    if st is None or st == _rw.NOT_TODAY:
        return None
    ph = _phrase(rw)
    ahead = _ahead(rw)
    dated = "" if ahead else f" ({earn})"
    if not _rw.pre_report_applies(rw):
        return ("warning", f"📅 **{ticker}** {ph}{dated} — the pre-report call no longer applies")
    if st == _rw.OPEN:
        if ahead:
            return ("danger", f"📅 **{ticker}** {ph} — decide your position size before today's close")
        return ("danger", f"📅 **{ticker}** earnings today ({earn}), reports after today's close "
                          "— decide your position size before today's close")
    return ("danger", f"📅 **{ticker}** {ph}{dated} — if it hasn't reported yet, decide "
                      "your position size before the report")


def rebalance_note(rw, note, trim_shares) -> "str | None":
    """The Rebalancer trim's `earnings_note` worded for a name reporting today. OPEN: the phrase,
    and "before today's close" where the note says "before the report". MAYBE: the phrase and, for
    a sized trim, the condition. No state / NOT_TODAY: `note` unchanged. Never raises."""
    try:
        st = _state(rw)
        if note is None or st not in (_rw.OPEN, _rw.MAYBE):
            return note
        head = _cap(_phrase(rw)) + ". "
        if st == _rw.OPEN:
            return head + str(note).replace("before the report", _rw.deadline_text(rw))
        n = trim_shares if isinstance(trim_shares, int) and not isinstance(trim_shares, bool) else 0
        cond = (_rw.conditional_trim_text(f"sell {n} {share_word(n)} before the report") + " "
                if n >= 1 else "")
        return head + cond + str(note)
    except Exception:
        return note


def conditional_card_text(text) -> str:
    """A Brief card's "Trim 12.0% → 10.0% (3 shares ≈ $500)." as the MAYBE condition: "If it
    hasn't reported yet, trim 12.0% → 10.0% (3 shares ≈ $500) before the report; if it already
    has, this trim no longer applies." Never raises (returns `text` unchanged on a bad input)."""
    try:
        body = str(text).strip()
        if body.endswith("."):
            body = body[:-1]
        body = body[:1].lower() + body[1:]
        return _rw.conditional_trim_text(f"{body} before the report")
    except Exception:
        return text


def signals_view(earn, rw) -> "dict | None":
    """What the 📡 Signals card says about a name reporting today or a session ahead, or None
    when `rw` is None / NOT_TODAY (the caller keeps its legacy checklist line and tip). A
    day-ahead line starts "Earnings: " (its phrase carries the date); day 0 keeps
    "Earnings today (<date>): ".

      icon / text / color  the checklist line
      earn_flag            True when the Option B earnings tip may show (OPEN / MAYBE)
      deadline             "before today's close" (OPEN) / "before the report"
      conditional          True for MAYBE: the tip says "if it hasn't reported yet"
    """
    st = _state(rw)
    if st is None or st == _rw.NOT_TODAY:
        return None
    ph = _phrase(rw)
    lead = "Earnings: " if _ahead(rw) else f"Earnings today ({earn}): "
    if not _rw.pre_report_applies(rw):
        return {"icon": "🟡", "color": "#ffbb33", "earn_flag": False,
                "deadline": _rw.deadline_text(rw), "conditional": False,
                "text": f"{lead}{ph}. {_rw.NO_LONGER_APPLIES}"}
    return {"icon": "🔴", "color": "#ff4444", "earn_flag": True,
            "deadline": _rw.deadline_text(rw), "conditional": st == _rw.MAYBE,
            "text": (f"{lead}{ph} — a report this close can move the price "
                     "sharply in one session. Weigh it before acting on this card.")}

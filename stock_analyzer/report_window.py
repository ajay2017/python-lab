"""Gate module: has a held name's earnings report already happened today? (#25,
docs/plans/report-day-earnings.md; wording owner decision 2026-12-09, Q1-Q4 answered
"as recommended" 2026-12-16).

On the report day itself ("day 0") the earnings-week pre-report rule used to say "sell /
trim before the report" without knowing whether the company reports before the open or
after the close; a before-open reporter seen after 09:30 has already reported, so the
instruction can't be carried out. `state` is the ONE pure function every surface asks,
so day 0 reads the same everywhere. All the owner's wording lives in this module.

`state(earn_date, when, now_et)` returns {"state", "when", "phrase", "trim"}:
  state   NOT_TODAY | OPEN | MAYBE | OUT | CLOSED
  when    the normalised report timing: "bmo" (before the open) / "amc" (after the close)
          / "" (unknown). Matched case-insensitively; anything else (e.g. "dmh") is "".
  phrase  the owner's wording for the day-0 line (None for NOT_TODAY).
  trim    "yes" (the pre-report trim stands), "conditional" (stands only if the company
          hasn't reported yet), "no" (the pre-report call no longer applies).

Day 0 (`earn_date` is today's ET date), by timing and clock (a trading day):
  timing  clock                     state   phrase                                         trim
  bmo     before 09:30              CLOSED  reports before today's open; it may already     no
                                            be out
  bmo     09:30 or later            OUT     reported this morning                           no
  amc     before the close          OPEN    reports after today's close                     yes
  amc     at or after the close     CLOSED  reports after today's close; the session has    no
                                            ended
  unknown before the close          MAYBE   reports today; the time isn't known, so it      conditional
                                            may already be out
  unknown at or after the close     CLOSED  reports today; the session has ended            no
  any     weekend / holiday         CLOSED  reports today, but the market is closed today   no
  any     clock unreadable (naive,  MAYBE   the unknown-timing phrase                       conditional
          not a datetime, or the
          two calendars disagree)   (fails toward the sell)
A date that is not today's ET date, or one that doesn't parse, is NOT_TODAY (phrase None,
trim "yes"): the caller keeps its current behaviour.

Reuses `session_phase.phase` (09:30 open, 16:00 or the half-day close in
`NYSE_EARLY_CLOSES`, holidays, DST-safe ET): NO new threshold here. Pure: no clock (`now_et`
is passed in), no streamlit, no db, nothing raises.
"""
from __future__ import annotations

from datetime import date, datetime

from stock_analyzer import session_phase
from stock_analyzer.market_time import ET

NOT_TODAY = "not_today"
OPEN = "open"
MAYBE = "maybe"
OUT = "out"
CLOSED = "closed"

TRIM_YES = "yes"
TRIM_CONDITIONAL = "conditional"
TRIM_NO = "no"

# The states in which the earnings-week pre-report rule still runs.
PRE_REPORT_APPLIES = frozenset({NOT_TODAY, OPEN, MAYBE})

NO_LONGER_APPLIES = "The pre-report call no longer applies."
SELL_SIGNAL_STANDS = ("Your Sell signal still stands; see 🏠 Act Today / 📡 Signals for "
                      "today's call.")

_PHRASE_BMO_BEFORE_OPEN = "reports before today's open; it may already be out"
_PHRASE_BMO_OUT = "reported this morning"
_PHRASE_AMC_OPEN = "reports after today's close"
_PHRASE_AMC_ENDED = "reports after today's close; the session has ended"
_PHRASE_UNKNOWN_OPEN = "reports today; the time isn't known, so it may already be out"
_PHRASE_UNKNOWN_ENDED = "reports today; the session has ended"
_PHRASE_MARKET_CLOSED = "reports today, but the market is closed today"


def _norm_when(when) -> str:
    """"bmo" / "amc" (case-insensitive, stripped), else "". Never raises."""
    try:
        w = str(when if when is not None else "").strip().lower()
        return w if w in ("bmo", "amc") else ""
    except Exception:
        return ""


def _earn_day(earn_date) -> "date | None":
    """`earn_date` as a date: a date, a datetime (its own date; an aware one in ET) or an
    ISO string ('YYYY-MM-DD...'); else None. Never raises."""
    try:
        if isinstance(earn_date, datetime):
            if earn_date.tzinfo is not None and earn_date.tzinfo.utcoffset(earn_date) is not None:
                return earn_date.astimezone(ET).date()
            return earn_date.date()
        if isinstance(earn_date, date):
            return earn_date
        if isinstance(earn_date, str):
            return datetime.strptime(earn_date.strip()[:10], "%Y-%m-%d").date()
        return None
    except Exception:
        return None


def _out(state_, when, phrase, trim) -> dict:
    return {"state": state_, "when": when, "phrase": phrase, "trim": trim}


def state(earn_date, when, now_et) -> dict:
    """The report-day state (see the module docstring). Never raises: anything it can't
    read fails toward the sell (a broken clock is MAYBE; an unreadable date is NOT_TODAY,
    which keeps the caller's current behaviour)."""
    w = _norm_when(when)
    try:
        ph = session_phase.phase(now_et)["phase"]
        if ph == session_phase.UNKNOWN:
            return _out(MAYBE, w, _PHRASE_UNKNOWN_OPEN, TRIM_CONDITIONAL)
        d = _earn_day(earn_date)
        today = now_et.astimezone(ET).date()      # phase() read an aware datetime
        if d is None or d != today:
            return _out(NOT_TODAY, w, None, TRIM_YES)
        if ph == session_phase.CLOSED_DAY:
            return _out(CLOSED, w, _PHRASE_MARKET_CLOSED, TRIM_NO)
        if w == "bmo":
            if ph == session_phase.PRE_OPEN:
                return _out(CLOSED, w, _PHRASE_BMO_BEFORE_OPEN, TRIM_NO)
            return _out(OUT, w, _PHRASE_BMO_OUT, TRIM_NO)
        if w == "amc":
            if ph in (session_phase.PRE_OPEN, session_phase.OPEN):
                return _out(OPEN, w, _PHRASE_AMC_OPEN, TRIM_YES)
            return _out(CLOSED, w, _PHRASE_AMC_ENDED, TRIM_NO)
        if ph in (session_phase.PRE_OPEN, session_phase.OPEN):
            return _out(MAYBE, w, _PHRASE_UNKNOWN_OPEN, TRIM_CONDITIONAL)
        return _out(CLOSED, w, _PHRASE_UNKNOWN_ENDED, TRIM_NO)
    except Exception:
        return _out(MAYBE, w, _PHRASE_UNKNOWN_OPEN, TRIM_CONDITIONAL)


def pre_report_applies(st) -> bool:
    """True when the earnings-week pre-report rule still runs for `st` (a `state` result):
    NOT_TODAY, OPEN or MAYBE. An unreadable `st` fails toward the sell (True). Never raises."""
    try:
        return st.get("state") in PRE_REPORT_APPLIES
    except Exception:
        return True


def deadline_text(st) -> str:
    """"before today's close" for OPEN (the report comes after the close, so today's
    session is the last chance); "before the report" otherwise. Never raises."""
    try:
        return "before today's close" if st.get("state") == OPEN else "before the report"
    except Exception:
        return "before the report"


def is_conditional_trim(item) -> bool:
    """True when a Brief item is a MAYBE-state report-day trim (`report_conditional` truthy on
    its action dict, or on the item itself): it sells nothing unless the company hasn't
    reported yet, so the coordination readers must not count it as a definite sale (the same
    class as `conditional_exit.is_conditional`). False for a non-dict or a missing key.
    Never raises."""
    try:
        if not isinstance(item, dict):
            return False
        a = item.get("action")
        if isinstance(a, dict) and a.get("report_conditional"):
            return True
        return bool(item.get("report_conditional"))
    except Exception:
        return False


def conditional_trim_text(action_text, noun="trim") -> str:
    """The MAYBE wording around a trim: "If it hasn't reported yet, <action>; if it already
    has, this trim no longer applies." `action_text` keeps the caller's own lowercase start
    (e.g. "sell 2 shares before the report"). `noun` names the thing that no longer applies
    ("trim" by default; the EXIT card says "sale"). Never raises."""
    try:
        return (f"If it hasn't reported yet, {action_text}; if it already has, this {noun} "
                "no longer applies.")
    except Exception:
        return "If it hasn't reported yet, act before the report; if it already has, this trim no longer applies."

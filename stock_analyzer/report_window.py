"""Gate module: has a held name's earnings report already happened today? (#25,
docs/plans/report-day-earnings.md; wording owner decision 2026-12-09, Q1-Q4 answered
"as recommended" 2026-12-16).

On the report day itself ("day 0") the earnings-week pre-report rule used to say "sell /
trim before the report" without knowing whether the company reports before the open or
after the close; a before-open reporter seen after 09:30 has already reported, so the
instruction can't be carried out. `state` is the ONE pure function every surface asks,
so day 0 reads the same everywhere. All the owner's wording lives in this module.

`state(earn_date, when, now_et)` returns {"state", "when", "phrase", "trim", "ahead"}:
  state   NOT_TODAY | OPEN | MAYBE | OUT | CLOSED
  when    the normalised report timing: "bmo" (before the open) / "amc" (after the close)
          / "" (unknown). Matched case-insensitively; anything else (e.g. "dmh") is "".
  phrase  the owner's wording for the day-0 line (None for NOT_TODAY).
  trim    "yes" (the pre-report trim stands), "conditional" (stands only if the company
          hasn't reported yet), "no" (the pre-report call no longer applies).
  ahead   True only on a result from the day-ahead branch below (the report is on a LATER
          date); False on day 0, NOT_TODAY and the unreadable-clock MAYBE.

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
A date that doesn't parse, or one in the past, is NOT_TODAY (phrase None, trim "yes"): the
caller keeps its current behaviour.

A session ahead (ReportDayAhead, #25 Q3, docs/plans/report-day-ahead.md; owner Q1-Q4 answered
2026-12-16: dated phrases "(Dec 21)", no Monday pre-market trim, unknown timing keeps a
conditional trim over the weekend, unknown timing on the last session is OPEN). The report date
is LATER than today's ET date. s* is today while today's session is not over (PRE_OPEN / OPEN),
else the next session; the last session before the report is the one that decides the state:
  today's session still ahead (PRE_OPEN / OPEN), next session N after today:
    report on a weekend / holiday (N is past it)  OPEN   today is the last session; trim yes
    N is the report day, bmo                      OPEN   today is the last session; trim yes
    N is the report day, unknown                  OPEN   today is the last session SURE to come
                                                         before it; trim yes
    anything else (amc, or more sessions left)    NOT_TODAY
  today's session over (AFTER_CLOSE / CLOSED_DAY):
    report on a weekend / holiday                 CLOSED no session is left; trim no
    N is the report day, bmo                      CLOSED no session is left to trim; trim no
    N is the report day, unknown                  MAYBE  it may be out before that session opens;
                                                         trim conditional
    anything else (amc, or sessions left before)  NOT_TODAY
Past `MARKET_CALENDAR_LAST_YEAR` (the holiday table's end), or with no next session, the
day-ahead branch answers NOT_TODAY: a calendar it can't trust never says "last session".

Reuses `session_phase.phase` (09:30 open, 16:00 or the half-day close in
`NYSE_EARLY_CLOSES`, holidays, DST-safe ET): NO new threshold here. Pure: no clock (`now_et`
is passed in), no streamlit, no db, nothing raises.
"""
from __future__ import annotations

from datetime import date, datetime

from stock_analyzer import session_phase
from stock_analyzer.constants import MARKET_CALENDAR_LAST_YEAR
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

# ReportDayAhead phrases (OWNER-WORDING, Q1 A, 2026-12-16): the report is on a LATER date, so each
# carries the weekday and the date. Names come from fixed tuples, never locale `strftime`.
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _wd(d) -> str:
    return _WEEKDAYS[d.weekday()]


def _md(d) -> str:
    return f"{_MONTHS[d.month - 1]} {d.day}"


def _LAST_BMO(d) -> str:
    return f"reports before {_wd(d)}'s ({_md(d)}) open; today is the last session before it"


def _NONE_BMO(d) -> str:
    return f"reports before {_wd(d)}'s ({_md(d)}) open; no session is left to trim before it"


def _LAST_CLOSED_DAY(d) -> str:
    return (f"reports {_wd(d)} ({_md(d)}), when the market is closed; today is the last "
            "session before it")


def _NONE_CLOSED_DAY(d) -> str:
    return (f"reports {_wd(d)} ({_md(d)}), when the market is closed; no session is left "
            "before it")


def _LAST_UNKNOWN(d) -> str:
    return (f"reports {_wd(d)} ({_md(d)}); the time isn't known, so today is the last "
            "session sure to come before it")


def _MAYBE_AHEAD(d) -> str:
    return (f"reports {_wd(d)} ({_md(d)}); the time isn't known, so it may be out before "
            "that session opens")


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


def _out(state_, when, phrase, trim, ahead=False) -> dict:
    return {"state": state_, "when": when, "phrase": phrase, "trim": trim, "ahead": ahead}


def not_today(when) -> dict:
    """The NOT_TODAY result (phrase None, trim "yes", ahead False) for timing `when`: the
    caller keeps its current behaviour. Never raises."""
    return _out(NOT_TODAY, _norm_when(when), None, TRIM_YES)


def _ahead(d, w, ph, nxt) -> dict:
    """The day-ahead branch (see the module docstring): the report date `d` is later than
    today. `ph` is today's session phase, `nxt` the next session after today."""
    legacy = _out(NOT_TODAY, w, None, TRIM_YES)
    if (nxt is None or d.year > MARKET_CALENDAR_LAST_YEAR
            or nxt.year > MARKET_CALENDAR_LAST_YEAR):
        return legacy
    if ph in (session_phase.PRE_OPEN, session_phase.OPEN):        # today is s*
        if nxt > d:                          # the report is on a weekend / holiday
            return _out(OPEN, w, _LAST_CLOSED_DAY(d), TRIM_YES, True)
        if nxt == d and w == "bmo":
            return _out(OPEN, w, _LAST_BMO(d), TRIM_YES, True)
        if nxt == d and w == "":
            return _out(OPEN, w, _LAST_UNKNOWN(d), TRIM_YES, True)
        return legacy
    if ph in (session_phase.AFTER_CLOSE, session_phase.CLOSED_DAY):    # s* is `nxt`
        if nxt > d:
            return _out(CLOSED, w, _NONE_CLOSED_DAY(d), TRIM_NO, True)
        if nxt == d and w == "bmo":
            return _out(CLOSED, w, _NONE_BMO(d), TRIM_NO, True)
        if nxt == d and w == "":
            return _out(MAYBE, w, _MAYBE_AHEAD(d), TRIM_CONDITIONAL, True)
    return legacy


def state(earn_date, when, now_et) -> dict:
    """The report-day state (see the module docstring). Never raises: anything it can't
    read fails toward the sell (a broken clock is MAYBE; an unreadable date is NOT_TODAY,
    which keeps the caller's current behaviour)."""
    w = _norm_when(when)
    try:
        info = session_phase.phase(now_et)
        ph = info["phase"]
        if ph == session_phase.UNKNOWN:
            return _out(MAYBE, w, _PHRASE_UNKNOWN_OPEN, TRIM_CONDITIONAL)
        d = _earn_day(earn_date)
        today = now_et.astimezone(ET).date()      # phase() read an aware datetime
        if d is not None and d > today:
            return _ahead(d, w, ph, info.get("next_session"))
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


def ahead_pre_report(st) -> bool:
    """True when `st` is a day-ahead result (`ahead`) whose pre-report call still runs (OPEN or
    MAYBE): a name the report is a session or more away from but whose trim must be made now.
    False for anything else, including an unreadable `st`. Never raises."""
    try:
        return bool(st.get("ahead")) and st.get("state") in (OPEN, MAYBE)
    except Exception:
        return False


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

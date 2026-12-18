"""One date per report-day line (ReportDayAhead's doubled date, docs/plans/report-day-ahead.md).

Since F-342 a held name that reports a LATER date carries a dated phrase from
`report_window` ("reports before Monday's (Dec 21) open; ..."). Two surfaces also printed the
earnings date beside it, so the date read twice:

  * the 🔔 Playbook card header: "| 🔴 Dec 21 (reports before Monday's (Dec 21) open; ...) |"
  * the 🏠 Brief earnings headline: "earnings in 3d (2026-12-21): reports before Monday's (Dec 21) open; ..."

A day-0 phrase ("reports after today's close") carries no date, so those lines keep theirs.
These pure helpers say which date to print; wording of the phrases stays in `report_window`.
No thresholds, no clock reads.
"""
from __future__ import annotations


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def playbook_when(date_label, days_until, phrase) -> str:
    """The date-and-timing part of the 🔔 Playbook card header (between the urgency icon and
    the "Est. move" cell).

    * a day-ahead phrase (a phrase on a card whose report is >= 1 day away): the phrase alone,
      because it already names the weekday and date;
    * a day-0 phrase: "Dec 18 (reports after today's close)", as before;
    * no phrase: "Dec 18 (3d)", as before.
    """
    if isinstance(phrase, str) and phrase and _is_int(days_until) and days_until >= 1:
        return phrase
    return f"{date_label} ({phrase or str(days_until) + 'd'})"


def brief_headline(label, earn_date, phrase, weight, ahead=False) -> str:
    """The Brief earnings card headline.

    * no phrase: "earnings in 3d (2026-12-21), weight 19.0%", as before;
    * a day-0 phrase: "earnings TODAY (2026-12-16): reports after today's close, weight 19.0%";
    * a day-ahead phrase (`ahead`): "earnings in 3d: reports before Monday's (Dec 21) open; ...,
      weight 19.0%" (the phrase carries the date, so the ISO date is not printed again).
    """
    if not phrase:
        return f"earnings {label} ({earn_date}), weight {weight:.1f}%"
    if ahead:
        return f"earnings {label}: {phrase}, weight {weight:.1f}%"
    return f"earnings {label} ({earn_date}): {phrase}, weight {weight:.1f}%"

"""Which "cross-check is offline" cause the 📋 Watchlist / 📈 Analysis banners name
(WatchlistOfflineMislabel, docs/bug-register.md; owner screenshots 2026-12-01).

The Watchlist folded three causes into one flag and one banner ("Today's Brief offline ...
open a page that no longer exists"): the Brief failed (``_daily_brief_offline``), Grow Today's
sectors were unread (``_grow_today_sectors_cache`` is None) and the Risk Advisor's HIGH
alerts were unread (``_risk_high_alerts_cache`` is None). On 2026-12-01 the third fired
alone: a young holding above ``PORTFOLIO_RISK_UNMEASURED_MAX_PCT`` made the book's risk
unmeasurable, so the alerts are None by design (``home_risk_synthesis.build_risk_bundle``)
and the Brief was fine. This module names the real cause, one plain-text line per cause.

Pure: no streamlit, no db, no clock. Plain text only (the caller escapes it at the HTML
sink). Compares no constant; it reads the coverage dict's ``state`` and the existing
``risk_window.coverage_note`` text. Never raises; every return is JSON-safe.
"""
from __future__ import annotations

from stock_analyzer import risk_window
from stock_analyzer.util import get_or_offline

_STATE_UNMEASURED = "unmeasured"

TITLE_BRIEF = "⚠ Today's Brief offline"
TITLE_CAUTIONS = "⚠ Some Ready to Enter cautions can't run"

LINE_BRIEF = ("Today's Brief couldn't be built — open 🏠 Home to rebuild it. Until it is, the "
              "sector-overlap caution on Ready to Enter can't run.")
LINE_SECTORS = ("Grow Today's sectors couldn't be read, so the sector-overlap caution on "
                "Ready to Enter can't run — open 🏠 Home to rebuild today's Brief.")
LINE_RISK_UNMEASURED = ("Portfolio risk can't be measured right now (see 🏠 Home's risk "
                        "card), so the active-risk-alert caution on Ready to Enter can't run.")
LINE_RISK_ADVISOR = ("The Risk Advisor couldn't run, so the active-risk-alert caution on "
                     "Ready to Enter can't run — open 🏠 Home to retry.")
LINE_FOOTER = ("The Watchlist still shows stock-level signals; only these cross-checks "
               "are off.")

_ANALYSIS_TAIL = ("The size/stop suggestions below are based on the stock alone, not on how "
                  "it fits your existing book.")
NOTE_ANALYSIS_UNMEASURED = ("ℹ️ Portfolio risk can't be measured right now (see 🏠 Home's "
                            "risk card), so the beta-envelope check on this Trade Plan can't "
                            f"run. {_ANALYSIS_TAIL}")
NOTE_ANALYSIS_UNAVAILABLE = ("ℹ️ Portfolio context unavailable — open 🏠 Home first to enable "
                             f"beta-envelope checks on this Trade Plan. {_ANALYSIS_TAIL}")

# coverage_note's own opening for an unmeasured book; a note that doesn't open with it (its
# generic fallback "was measured without some holdings" on a malformed dict) would
# contradict the line it is appended to, so it is dropped.
_UNMEASURED_NOTE_OPENS = "Portfolio risk can't be measured"


def _unmeasured(risk_coverage) -> bool:
    return isinstance(risk_coverage, dict) and risk_coverage.get("state") == _STATE_UNMEASURED


def _risk_unmeasured_line(risk_coverage) -> str:
    """The unmeasured-risk line, with the coverage note's reason appended when there is one."""
    try:
        note = risk_window.coverage_note(risk_coverage)
    except Exception:
        note = None
    if isinstance(note, str) and note.startswith(_UNMEASURED_NOTE_OPENS):
        return f"{LINE_RISK_UNMEASURED} {note}"
    return LINE_RISK_UNMEASURED


def todays_risk_coverage(synth, today_iso, epoch=None) -> "dict | None":
    """The Home Brief bundle's ``risk_coverage`` (``risk_window`` shape) from the
    ``_home_synth_cache`` entry, only when that entry was built on ``today_iso`` (an older
    day's coverage describes another book) and, when ``epoch`` is given, was stamped at that
    coordination epoch (a trade logged since bumps it); else None. ``epoch=None`` skips the
    epoch check. Never raises."""
    try:
        if get_or_offline(synth, "date") != today_iso:
            return None
        if epoch is not None and get_or_offline(synth, "epoch") != epoch:
            return None
        cov = get_or_offline(get_or_offline(synth, "bundle"), "risk_coverage")
        return cov if isinstance(cov, dict) else None
    except Exception:
        return None


def decide(*, brief_offline, grow_sectors, risk_high_alerts, risk_coverage) -> "dict | None":
    """``{"title", "lines"}`` naming every cross-check that is offline, else None.

    ``brief_offline``: the session's ``_daily_brief_offline`` bool. ``grow_sectors`` /
    ``risk_high_alerts``: the raw ``_grow_today_sectors_cache`` / ``_risk_high_alerts_cache``
    (None = couldn't be read / run; ``[]`` = checked and clean, not offline).
    ``risk_coverage``: the Home build's coverage dict (``risk_window``), or None when
    unknown. A failed Brief leaves the sectors cache None, so ``LINE_BRIEF`` (which names the
    sector-overlap caution) replaces the sectors line; the risk-alert cache is published
    before the Brief runs and the alert caution applies regardless of the Brief, so that
    leg is still checked on its own. Every non-None result ends with one constant
    reassurance line. A garbage input never raises: it reads as the generic "cautions can't
    run" banner rather than hiding a gate that may be off."""
    try:
        brief_failed = bool(brief_offline)
        lines: list[str] = []
        if brief_failed:
            lines.append(LINE_BRIEF)
        elif grow_sectors is None:
            lines.append(LINE_SECTORS)
        if risk_high_alerts is None:
            if _unmeasured(risk_coverage):
                lines.append(_risk_unmeasured_line(risk_coverage))
            else:
                lines.append(LINE_RISK_ADVISOR)
        if not lines:
            return None
        title = TITLE_BRIEF if brief_failed else TITLE_CAUTIONS
        return {"title": title, "lines": lines + [LINE_FOOTER]}
    except Exception:
        return {"title": TITLE_CAUTIONS, "lines": [LINE_RISK_ADVISOR, LINE_FOOTER]}


def analysis_context_note(*, port_risk, risk_coverage) -> "str | None":
    """The 📈 Analysis Trade Plan's note when the portfolio context is missing: None when
    ``port_risk`` is there; the unmeasured-book wording when ``risk_coverage`` says
    "unmeasured"; else the generic "open 🏠 Home first" wording. Never raises."""
    try:
        if port_risk:
            return None
        if _unmeasured(risk_coverage):
            return NOTE_ANALYSIS_UNMEASURED
        return NOTE_ANALYSIS_UNAVAILABLE
    except Exception:
        return NOTE_ANALYSIS_UNAVAILABLE

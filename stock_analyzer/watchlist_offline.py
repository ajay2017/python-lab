"""Which "cross-check is offline" cause the 📋 Watchlist / 📈 Analysis banners name
(WatchlistOfflineMislabel, docs/bug-register.md; owner screenshots 2026-12-01), plus the
🔗 Risk Analysis dashboard banner / Risk Action Plan view and the list 📡 Signals' sector
REDUCE card reads while portfolio risk is unmeasured (sell-check 3C, C3).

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
from stock_analyzer.concentration_recs import coverage_reason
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


def beta_envelope_unchecked_note(*, port_risk, ticker_beta) -> "str | None":
    """R7 C11 (AnalysisBetaEnvelopeSilent, leg B): the Trade Plan's beta-envelope check
    needs portfolio beta and this stock's beta. With the portfolio risk metrics present but
    their ``beta`` None, say the check didn't run (plus the coverage note when Home's build
    left holdings out); with portfolio beta present and the stock's beta None, say that.
    None when both betas are there, or when there are no portfolio metrics at all (that case
    is ``analysis_context_note``'s). A beta of 0.0 is a value, not missing. Never raises."""
    try:
        if not isinstance(port_risk, dict) or not port_risk:
            return None
        if port_risk.get("beta") is None:
            note = _PORT_BETA_UNCHECKED
            cov = risk_window.display_note(port_risk.get("coverage"))
            return f"{note} {cov}" if cov else note
        if ticker_beta is None:
            return _TICKER_BETA_UNCHECKED
        return None
    except Exception:
        return None


_PORT_BETA_UNCHECKED = ("Beta envelope not checked: portfolio beta isn't available in "
                        "Home's latest build.")
_TICKER_BETA_UNCHECKED = "Beta envelope not checked: this stock's beta isn't available."


# ── 🔗 Risk Analysis / 📡 Signals while portfolio risk is unmeasured (sell-check 3C, C3) ──────
# `concentration_recs` builds the sector / single-name size-limit cards without the risk
# metrics, so an unmeasured book (a young holding above PORTFOLIO_RISK_UNMEASURED_MAX_PCT)
# no longer reads as "everything is offline" on these two pages.
_DASH_METRICS = ("risk metrics (beta, volatility, Sharpe/Sortino, VaR, drawdown), the "
                 "Market-Risk Posture gauge, Cross-Asset Pulse, and the Beta Contribution chart")
_RA_CONC_TYPES = ("sector_concentration", "single_name_concentration")
_PLAN_ONLY_SIZE = "Only the size-limit checks are shown: "
_PLAN_ONLY_SIZE_BECAUSE = ("Only the size-limit checks are shown because portfolio risk "
                           "can't be measured: ")
_PLAN_CARDS_OFF = "beta, Sharpe, volatility, drawdown and tail-risk cards"
# Appended when the size-limit list holds no sector / single-name card. Not an all-clear:
# a large holding with a low score is outside the single-name card (concentration_recs
# emits it only for an unscored or not-weak name) and is flagged on Home's Brief instead,
# and the unclassified rec exists only for an "Other" bucket at the Elevated level.
PLAN_NO_CARD_SENTENCE = (" The size-limit checks raised no sector or single-name card here. A "
                         "large holding with a low score is flagged on 🏠 Home's Brief instead.")
# The "Well Managed" tile's help while the plan is size-limit-only.
PLAN_WELL_MANAGED_HELP_SIZE_ONLY = ("Size-limit checks only: beta, Sharpe, volatility, "
                                    "drawdown and tail risk weren't checked")
PLAN_UNAVAILABLE = ("⚠️ Risk Action Plan unavailable this session (couldn't compute portfolio "
                    "risk metrics) — revisit 🏠 Home to rebuild the Brief.")


def _coverage_note_text(risk_coverage):
    """``risk_window.coverage_note`` or None when it raises."""
    try:
        return risk_window.coverage_note(risk_coverage)
    except Exception:
        return None


def _unmeasured_why(risk_coverage) -> str:
    """``risk_window.coverage_note`` for an unmeasured book when it opens with the unmeasured
    sentence, else the generic reason (a malformed dict's fallback note would contradict the
    line it is dropped into)."""
    try:
        note = risk_window.coverage_note(risk_coverage)
    except Exception:
        note = None
    if isinstance(note, str) and note.startswith(_UNMEASURED_NOTE_OPENS):
        return note
    return "Portfolio risk can't be measured right now."


def risk_dashboard_banner(port_risk_state, risk_coverage) -> dict:
    """``{"text", "show_live_note"}`` for the 🔗 Risk Analysis Dashboard when ``_port_risk_cache``
    is falsy. ``port_risk_state`` is ``_coord_cache_state("_port_risk_cache")``: "missing" (Home
    not visited this session) or anything else (the build failed). ``risk_coverage`` is the Home
    build's coverage dict.

    An unmeasured book (Home's own build says so) is not a failure: the banner says so, names
    the reason, says the size checks still run, and ``show_live_note`` is False (the page's own
    recomputed "Checked now on this page" caption would repeat it). The missing / failed
    wordings are unchanged. Plain text; the text carries ``**`` for ``st.warning``. Never raises.
    """
    try:
        if _unmeasured(risk_coverage):
            return {
                "text": (
                    "⚠ **Portfolio Risk Dashboard not shown** — "
                    f"{_unmeasured_why(risk_coverage)} The risk metrics (beta, volatility, "
                    "Sharpe/Sortino, VaR, drawdown), the Market-Risk Posture gauge, "
                    "Cross-Asset Pulse and the Beta Contribution chart need the whole book "
                    "measured, so they aren't shown while it can't be. Sector and single-name "
                    "size checks don't need them and still run."),
                "show_live_note": False,
            }
    except Exception:
        pass
    tail = (". Open the 🏠 Home page once to load them, then re-check."
            if port_risk_state == "missing" else
            " — the last computation attempt failed. Re-check after revisiting 🏠 Home.")
    return {
        "text": ("⚠ **Portfolio Risk Dashboard unavailable** — " + _DASH_METRICS
                 + " could not be computed this session" + tail),
        "show_live_note": True,
    }


def risk_action_plan_view(full, conc, risk_coverage) -> dict:
    """``{"recs", "note"}`` for the 🔗 Risk Analysis Risk Action Plan.

    ``full``: ``_risk_advisor_recs_cache`` (None = the advisor could not run, ``[]`` = ran and
    clean). ``conc``: ``_concentration_recs_cache`` (the size-limit cards alone; same None
    semantics). ``risk_coverage``: Home's coverage dict or None.

      - ``full`` is a list: ``recs = full``, ``note`` None (unchanged behaviour).
      - ``full`` None, ``conc`` a list: ``recs = conc`` and a note saying only the size-limit
        checks are shown and why (unmeasured book vs a failed build). When ``conc`` holds no
        sector or single-name card, the note adds ``PLAN_NO_CARD_SENTENCE`` (deliberately not a
        "nothing is over the limit" claim: weak-conviction large names are handled elsewhere).
      - both None: ``recs`` None and ``note`` is the unavailable wording.

    Plain text, no ``$``. Never raises (a garbage input reads as "unavailable").
    """
    try:
        if isinstance(full, list):
            return {"recs": full, "note": None}
        if not isinstance(conc, list):
            return {"recs": None, "note": PLAN_UNAVAILABLE}
        lead = _PLAN_ONLY_SIZE
        if _unmeasured(risk_coverage):
            # The coverage note's own opener is dropped (RaPlanNoteDoubleColon): the lead-in
            # says "can't be measured" and the reason follows its single colon.
            reason = coverage_reason(_coverage_note_text(risk_coverage))
            if reason is not None:
                lead = _PLAN_ONLY_SIZE_BECAUSE
                why = f"{reason} The {_PLAN_CARDS_OFF} need the whole book measured."
            else:
                why = (f"{_unmeasured_why(risk_coverage)} The {_PLAN_CARDS_OFF} need the "
                       "whole book measured.")
        else:
            why = ("the portfolio risk metrics couldn't be computed in 🏠 Home's last build. "
                   f"Revisit 🏠 Home to retry the {_PLAN_CARDS_OFF}.")
        note = lead + why
        has_breach = any(isinstance(r, dict) and r.get("type") in _RA_CONC_TYPES for r in conc)
        if not has_breach:
            note += PLAN_NO_CARD_SENTENCE
        return {"recs": conc, "note": note}
    except Exception:
        return {"recs": None, "note": PLAN_UNAVAILABLE}


def steady_card_caption(rec) -> "str | None":
    """The text inside a Risk Action Plan STEADY expander: the rec's ``institutional_lens``,
    else its ``recommendation`` (the unclassified-holdings LOW rec has no lens: it used to
    KeyError), else None (render nothing). Never raises."""
    try:
        if not isinstance(rec, dict):
            return None
        for key in ("institutional_lens", "recommendation"):
            v = rec.get(key)
            if isinstance(v, str) and v:
                return v
        return None
    except Exception:
        return None


def signals_sector_recs(full, conc):
    """The list 📡 Signals' sector REDUCE card hands ``sector_trigger_text.card_state``: the
    full Risk Advisor list when it exists (``[]`` included), else the size-limit list, else
    None (neither could be read: the card says so). Never collapses None to ``[]``."""
    return full if full is not None else conc

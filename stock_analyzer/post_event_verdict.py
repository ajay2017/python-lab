"""Post-Event Results: should the tab name a Beat / In-Line / Missed outcome?

Pure: no Streamlit, no clock, no DB. PostEventAuto C2 (docs/plans/post-event-auto.md;
owner 2026-12-15, option E).

FRED publishes an economic release's RESULT, never the consensus FORECAST, so the
app cannot tell a beat from a miss by itself. The rule, in one place:

  * An outcome is compared only against a consensus the owner TYPES, and only when
    FRED's actual is for the period this release covers (a typed forecast is ignored
    when FRED still shows the prior period).
  * FOMC is never compared: FRED's fed-funds series is a monthly average that does
    not contain the decision.
  * Otherwise the tab shows a plain change line against the previous print (never a
    verdict) and the owner picks the outcome by hand.

``decide`` returns a dict of everything the tab renders; the tab only draws it.
Inputs are read-only. The bands live in constants.py (read through
``macro_playbook._SCENARIO_THRESHOLDS``).
"""
from __future__ import annotations

from datetime import date, datetime

from stock_analyzer import fred_periods as _fp
from stock_analyzer.macro_playbook import (
    _SCENARIOS,
    _SCENARIO_THRESHOLDS,
    _parse_number,
    classify_scenario,
)

FOMC = "FOMC Rate Decision"
GDP = "GDP Advance Estimate"

# Release name -> the reading period's length in months (the release reports the
# month, or quarter, BEFORE the one it is published in).
_PERIOD_STEP = {
    "Non-Farm Payrolls": 1,
    "CPI Inflation": 1,
    "PPI Producer Prices": 1,
    "Retail Sales": 1,
    GDP: 3,
}

# Unit suffix for a band / a change between two prints (display plumbing only).
_UNIT = {
    "Non-Farm Payrolls": "K",
    "CPI Inflation": " pp",
    "PPI Producer Prices": " pp",
    "Retail Sales": " pp",
    GDP: " pp",
}

_BADGE = {"bull": "🟢 Beat", "base": "⬜ In-Line", "bear": "🔴 Missed"}
_SELECTOR_INDEX = {"bull": 0, "base": 1, "bear": 2}

_TXT_NO_CONSENSUS = (
    "FRED publishes the result, not the forecast, so the app can't tell a beat "
    "from a miss. Pick the outcome you saw reported, or type the consensus "
    "forecast to compare."
)
_TXT_FOMC = (
    "FRED's fed funds figure is a monthly average, so it doesn't show this "
    "decision. Pick the outcome you saw reported."
)
_TXT_NOT_COMPUTABLE = (
    "FRED has this release but no figure can be computed from it (see Actual "
    "above), so the outcome isn't compared. Pick the outcome you saw reported."
)
_TXT_NO_ACTUAL_TODAY = (
    "FRED hasn't posted today's figure yet. Click 🔄 Refresh calendar above to "
    "check again, or pick the outcome you saw reported."
)
_TXT_NO_ACTUAL = (
    "FRED hasn't posted this figure yet. Pick the outcome you saw reported."
)


def band_text(event_name: str) -> str | None:
    """The in-line band for an event as shown to the owner ("20K", "0.05 pp"),
    read from the constants-built thresholds; None for an event with no band
    (FOMC, unknown). No trailing zeros: 20 -> "20", 0.05 -> "0.05", 0.3 -> "0.3"."""
    cfg = _SCENARIO_THRESHOLDS.get(event_name)
    if not cfg:
        return None
    return f"{cfg['beat']:g}{_UNIT.get(event_name, '')}"


def expected_period(event_name: str, ev_date) -> str | None:
    """The reading period a release published on ``ev_date`` should report,
    formatted exactly as the event's ``actual_period`` field
    (``fred_periods.format_period``): the month before the release's month
    ("Dec 2026" for a 2027-01-08 jobs report), or the quarter before it for GDP
    ("Q4 2026" for 2027-01-28). FOMC and unknown events give None."""
    step = _PERIOD_STEP.get(event_name)
    if step is None:
        return None
    if isinstance(ev_date, datetime):
        ev_date = ev_date.date()
    if not isinstance(ev_date, date):
        return None
    first = _fp.month_start(ev_date)
    if step == 3:
        first = date(first.year, 3 * ((first.month - 1) // 3) + 1, 1)
    return _fp.format_period(_fp.sub_months(first, step), step) or None


def _split_reading(text) -> tuple[str, str] | None:
    """``"CPI YoY: +3.91%"`` -> ``("CPI YoY", "+3.91%")``; None if unreadable."""
    if text is None:
        return None
    s = str(text)
    if _parse_number(s) is None:
        return None
    if ": " in s:
        label, _, value = s.partition(": ")
        return label.strip(), value.strip()
    return "", s.strip()


def _change_line(event: dict) -> str | None:
    """A plain change against the previous print, never a verdict. Needs both
    readings to parse and both periods to be known."""
    name = event.get("event")
    unit = _UNIT.get(name)
    act = _split_reading(event.get("actual"))
    prev = _split_reading(event.get("previous"))
    a_per, p_per = event.get("actual_period"), event.get("previous_period")
    if unit is None or act is None or prev is None or not a_per or not p_per:
        return None
    a_num, p_num = _parse_number(event.get("actual")), _parse_number(event.get("previous"))
    delta = a_num - p_num
    digits = 0 if unit == "K" else 2
    shown = round(abs(delta), digits)
    if shown == 0:
        move = "unchanged"
    else:
        amount = f"{shown:,.0f}K" if unit == "K" else f"{shown:.2f}{unit}"
        move = f"{'up' if delta > 0 else 'down'} {amount}"
    step = _PERIOD_STEP.get(name, 1)
    before = "quarter" if step == 3 else "month"
    label = act[0] or prev[0]
    head = f"{label} " if label else ""
    revised = ", previous month as revised" if name == "Non-Farm Payrolls" else ""
    return (
        f"{head}{act[1]} ({a_per}) vs {prev[1]} ({p_per}{revised}): {move}. "
        f"Compared with the {before} before, not with the forecast."
    )


def _withheld(reason: str, text: str, *, show_input: bool = True,
              change_line: str | None = None) -> dict:
    return {
        "scenario": None,
        "basis": None,
        "withheld": reason,
        "badge": "",
        "basis_text": text,
        "selector_index": None,
        "show_regime_note": False,
        "selector_state": "manual",
        "show_consensus_input": show_input,
        "change_line": change_line,
    }


def decide(event: dict, consensus, is_today: bool) -> dict:
    """Decide what the Post-Event tab says about one released event.

    ``event``      calendar event dict (``event``, ``date``, ``actual``,
                   ``previous``, ``actual_period``, ``previous_period``,
                   ``actual_note``).
    ``consensus``  the forecast the owner typed (a number), or None / unparseable.
    ``is_today``   the release is today (changes only the "not posted yet" wording).

    Returns ``scenario`` ("bull" / "base" / "bear" / None), ``basis``
    ("consensus" / None), ``withheld`` (None, or why there is no verdict:
    "fomc_unsupported", "not_computable", "no_actual_today", "no_actual",
    "period_mismatch", "no_consensus"), ``badge``, ``basis_text`` (always states
    the basis), ``selector_index`` (0 bull / 1 base / 2 bear, or None),
    ``show_regime_note`` (True only when a scenario is set), ``selector_state``
    (the scenario when a verdict is set, else "manual": the tab keys its outcome
    selector on it so a changed verdict or a cleared forecast starts a fresh
    selector instead of keeping a stale pick),
    ``show_consensus_input`` (False for FOMC only) and ``change_line`` (or None).
    """
    name = event.get("event")
    if name == FOMC:
        return _withheld("fomc_unsupported", _TXT_FOMC, show_input=False)

    actual = event.get("actual")
    if actual is None:
        if event.get("actual_note"):
            return _withheld("not_computable", _TXT_NOT_COMPUTABLE)
        if is_today:
            return _withheld("no_actual_today", _TXT_NO_ACTUAL_TODAY)
        return _withheld("no_actual", _TXT_NO_ACTUAL)

    expected = expected_period(name, event.get("date"))
    got = event.get("actual_period")
    if expected is not None and got != expected:
        # Fails closed: a reading with no period on it can't be matched to this
        # release, so a typed forecast is ignored there too.
        seen = (f"FRED's newest reading is {got}" if got
                else "FRED's reading has no period on it")
        return _withheld(
            "period_mismatch",
            f"{seen}; this release covers {expected}. "
            "No comparison until FRED posts it.",
        )

    change_line = _change_line(event)
    scenario = classify_scenario(name, actual, consensus)
    if scenario is None:
        return _withheld("no_consensus", _TXT_NO_CONSENSUS, change_line=change_line)

    label = _SCENARIOS[name][scenario]["label"]
    return {
        "scenario": scenario,
        "basis": "consensus",
        "withheld": None,
        "badge": _BADGE[scenario],
        "basis_text": (
            f"Compared with the consensus you typed (within ±{band_text(name)} "
            f"counts as in line): {label}."
        ),
        "selector_index": _SELECTOR_INDEX[scenario],
        "show_regime_note": True,
        "selector_state": scenario,
        "show_consensus_input": True,
        "change_line": change_line,
    }

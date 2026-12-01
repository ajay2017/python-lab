"""ThesisReviewNoToday: the AI thesis review and the thesis draft know today's date.

The weekly review saved 2026-11-29 read "the next earnings catalyst on 2026-11-23 has
not yet arrived": the prompt carried no "today" and no earnings-date status, so the model
could not tell a named date had passed. Both prompts now carry today's ET date, and the
review carries the resolved earnings state (`earnings_date.display`). Spec:
docs/plans/2026-11-30-fix-specs.md section 4.
"""
import re
from datetime import date
from pathlib import Path

import pytest

from stock_analyzer import earnings_date, thesis_advisor as ta

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 11, 30)


def _src(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def _bundle(resolved):
    return {"earnings_resolved": resolved}


_UPCOMING = {"state": "date", "date": "2026-12-09", "disagree": None}
_PASSED_STAMP = {"state": "date", "date": "2026-11-23", "disagree": None}
_PASSED_FAILED = {"state": "failed", "reason": earnings_date.REASON_PAST_UNCONFIRMED,
                  "yahoo_date": "2026-11-23"}
_REPORTED = {"state": "reported", "last_reported": "2026-11-23"}


def _prompt(**kw):
    inputs = ta.build_review_inputs(technical={"above_sma50": True}, **kw)
    return ta._format_prompt("CRWD", "Earnings on 2026-11-23 is the catalyst.", inputs)


# ── review: as_of ─────────────────────────────────────────────────────────────

def test_as_of_line_is_the_first_evidence_line():
    p = _prompt(as_of="2026-11-30")
    assert "Today's date: 2026-11-30 (US Eastern)." in p
    after = p.split("Current evidence:\n", 1)[1]
    assert after.splitlines()[0] == "Today's date: 2026-11-30 (US Eastern)."


def test_no_as_of_prints_no_date_line_and_no_calendar_line():
    p = _prompt()
    assert "Today's date" not in p
    assert "Earnings calendar" not in p


def test_build_review_inputs_carries_as_of_and_earnings_keys():
    e = {"date_text": "2026-12-09", "urgency": "soon", "note": None}
    inputs = ta.build_review_inputs(as_of="2026-11-30", earnings=e)
    assert inputs["as_of"] == "2026-11-30"
    assert inputs["earnings"] == e
    legacy = ta.build_review_inputs()
    assert legacy["as_of"] is None and legacy["earnings"] == {}


# ── review: the earnings calendar line ────────────────────────────────────────

def test_upcoming_date_reads_next_report():
    e = ta.earnings_view(_bundle(_UPCOMING), TODAY)
    p = _prompt(as_of="2026-11-30", earnings=e)
    assert "Earnings calendar: next report 2026-12-09." in p


def test_passed_date_never_reads_as_next_report():
    for stamp in (_PASSED_STAMP, _PASSED_FAILED):
        e = ta.earnings_view(_bundle(stamp), TODAY)
        p = _prompt(as_of="2026-11-30", earnings=e)
        line = next(ln for ln in p.splitlines() if ln.startswith("Earnings calendar:"))
        assert "next report" not in line
        assert "unconfirmed" in line
        assert "has passed" in line
        assert "Nov 23" in line


def test_reported_name_prints_the_note():
    e = ta.earnings_view(_bundle(_REPORTED), TODAY)
    line = next(ln for ln in _prompt(as_of="2026-11-30", earnings=e).splitlines()
                if ln.startswith("Earnings calendar:"))
    assert "reported on Mon Nov 23" in line and "next report" not in line


def test_formatter_refuses_next_report_for_a_past_date_even_if_handed_one():
    # Defence in depth: a hand-built earnings dict with an unconfirmed urgency and a
    # date_text must not print "next report <date>".
    e = {"date_text": "2026-11-23", "urgency": "unconfirmed",
         "note": "the earnings date on file (Nov 23) has passed since the data loaded"}
    line = next(ln for ln in _prompt(as_of="2026-11-30", earnings=e).splitlines()
                if ln.startswith("Earnings calendar:"))
    assert "next report" not in line and "has passed" in line


def test_fund_and_blank_and_unstamped_print_no_calendar_line():
    for bundle in (_bundle({"state": "not_applicable"}), {}, None, _bundle(None)):
        e = ta.earnings_view(bundle, TODAY)
        assert "Earnings calendar" not in _prompt(as_of="2026-11-30", earnings=e)


def test_resolution_failure_gives_none_and_no_line_no_raise(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("resolver down")
    monkeypatch.setattr(earnings_date, "display", boom)
    assert ta.earnings_view(_bundle(_UPCOMING), TODAY) is None
    assert ta.authoring_catalyst(_bundle(_UPCOMING), TODAY) is None
    assert "Earnings calendar" not in _prompt(as_of="2026-11-30", earnings=None)


# ── review: the system prompt rule ────────────────────────────────────────────

def test_system_prompt_carries_the_dates_rule():
    s = ta._SYSTEM_PROMPT
    assert "Dates: compare every date named in the thesis or the evidence with today's date." in s
    assert "A date before today has passed: never call it upcoming" in s
    assert "say whether the evidence shows the event happened" in s
    assert "If the earnings calendar line says the next date is unconfirmed, say that rather than naming a date." in s


# ── draft ─────────────────────────────────────────────────────────────────────

def test_draft_prompt_prints_as_of_and_note_and_no_past_date():
    cat = ta.authoring_catalyst(_bundle(_PASSED_FAILED), TODAY)
    assert cat["next_earnings_date"] is None and "has passed" in cat["note"]
    inputs = ta.build_authoring_inputs(company_name="CrowdStrike", catalyst=cat,
                                       as_of="2026-11-30")
    p = ta._format_authoring_prompt("CRWD", inputs)
    assert "Today's date: 2026-11-30 (US Eastern)." in p
    assert "has passed" in p
    assert "Next earnings 2026-11-23" not in p and "Next earnings" not in p


def test_draft_prompt_upcoming_date_prints_next_earnings():
    cat = ta.authoring_catalyst(_bundle(_UPCOMING), TODAY)
    assert cat["next_earnings_date"] == "2026-12-09"
    p = ta._format_authoring_prompt(
        "CRWD", ta.build_authoring_inputs(catalyst=cat, as_of="2026-11-30"))
    assert "Next earnings 2026-12-09." in p


def test_draft_prompt_without_as_of_is_unchanged():
    p = ta._format_authoring_prompt("AAA", ta.build_authoring_inputs(company_name="AAA Inc"))
    assert "Today's date" not in p
    assert ta.build_authoring_inputs()["as_of"] is None


def test_draft_system_prompt_carries_the_date_rule():
    assert ("Today's date is given; name a catalyst date only if it is today or later."
            in ta._DRAFT_SYSTEM_PROMPT)


# ── callers pass as_of (source pins) ──────────────────────────────────────────

def test_cron_weekly_lane_passes_as_of_and_resolved_earnings():
    src = _src("cron_runner.py")
    i = src.index("_ta.build_review_inputs(")
    call = src[i:i + 700]
    assert "as_of=today.isoformat()" in call
    assert "earnings=_ta.earnings_view(held_data.get(ticker, {}), today)" in call


def test_app_reevaluate_passes_as_of_and_resolved_earnings():
    src = _src("app.py")
    i = src.index("_ev_inputs = _ta.build_review_inputs(")
    call = src[i:i + 700]
    assert "as_of=_today_et().isoformat()" in call
    assert "earnings=_ta.earnings_view(_held_bundle, _today_et())" in call


def test_app_draft_caller_uses_resolved_catalyst_not_yahoo_raw():
    src = _src("app.py")
    i = src.index("_draft_inputs = _ta_auth.build_authoring_inputs(\n"
                  "                            company_name=")
    call = src[i:i + 1200]
    assert 'catalyst={"next_earnings_date": _b.get("earnings")}' not in call
    assert "catalyst=_ta_auth.authoring_catalyst(_b, _today_et())" in call
    assert "as_of=_today_et().isoformat()" in call


def test_app_settings_sample_uses_a_fixed_as_of_and_earnings():
    from stock_analyzer import ai_models_settings as ams
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", ams._SAMPLE_THESIS_EVIDENCE["as_of"])
    assert "earnings" in ams._SAMPLE_THESIS_EVIDENCE
    system, user = ams._thesis_prompts()
    assert f"Today's date: {ams._SAMPLE_THESIS_EVIDENCE['as_of']} (US Eastern)." in user
    assert "Earnings calendar:" in user
    assert "Dates: compare every date" in system

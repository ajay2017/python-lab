"""ReportDayAhead's doubled date (docs/plans/report-day-ahead.md Status "Left: the doubled date on
the 🔔 Playbook header / Brief headline"): a name that reports a later date carries a dated phrase
("reports before Monday's (Dec 21) open; ..."), so the surface must not print the date again.

`stock_analyzer.report_date_once` says which date to print. The 🔔 Playbook header is wired to it
in app.py (asserted on the source below, both ends). The Brief headline (daily_briefing.py) and the
`decision_bucket._card_label` parse of that headline are wired to it too (tests at the end).
"""
from datetime import date
from pathlib import Path

import pytest

from stock_analyzer import earnings_advisor as ea
from stock_analyzer import report_date_once as rdo
from stock_analyzer import report_window as rw
from stock_analyzer.decision_bucket import _card_label
from tests.test_report_window_surfaces import (
    FRI, FRI_LAST, LAST_BMO, MON21, SAT, SAT_NOON, _ahead_held, _brief, _et, _held, _playbook,
)

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parents[1]


# ── the pure helpers ──────────────────────────────────────────────────────────

def test_playbook_when_day_ahead_phrase_is_printed_alone():
    out = rdo.playbook_when("Dec 21", 3, LAST_BMO)
    assert out == LAST_BMO
    assert out.count("Dec 21") == 1


def test_playbook_when_day0_phrase_and_no_phrase_are_unchanged():
    assert rdo.playbook_when("Dec 16", 0, "reports after today's close") == (
        "Dec 16 (reports after today's close)")
    assert rdo.playbook_when("Dec 18", 3, None) == "Dec 18 (3d)"
    assert rdo.playbook_when("Dec 18", 3, "") == "Dec 18 (3d)"
    assert rdo.playbook_when("Dec 17", 1, None) == "Dec 17 (1d)"


def test_brief_headline_forms():
    assert rdo.brief_headline("in 3d", "2026-12-21", None, 19.0) == (
        "earnings in 3d (2026-12-21), weight 19.0%")
    assert rdo.brief_headline("TODAY", "2026-12-16", "reports after today's close", 19.0) == (
        "earnings TODAY (2026-12-16): reports after today's close, weight 19.0%")
    assert rdo.brief_headline("in 3d", "2026-12-21", LAST_BMO, 19.0, ahead=True) == (
        f"earnings in 3d: {LAST_BMO}, weight 19.0%")


# ── the phrase dates itself exactly when the card is a day or more ahead ───────

@pytest.mark.parametrize("now,when", [
    (FRI_LAST, "bmo"), (FRI_LAST, ""), (_et(2026, 12, 18, 16, 0), "bmo"), (SAT_NOON, "bmo"),
    (SAT_NOON, ""), (_et(2026, 12, 20, 23, 59), "bmo"),
])
def test_the_ahead_phrase_dates_itself_and_the_playbook_row_says_how_far_ahead(now, when):
    # the proxy playbook_when uses (days_until >= 1 with a phrase) is the report_window `ahead`
    # flag, and an ahead phrase contains the "(Dec 21)" date
    today = now.date()
    ph = rw.state(MON21, when, now)
    assert ph["ahead"] is True and "(Dec 21)" in ph["phrase"]
    pb = _playbook(_ahead_held(when, today), now, today=today)
    assert pb["days_until"] == (MON21 - today).days >= 1
    header = rdo.playbook_when(pb["earnings_date"].strftime("%b %d"), pb["days_until"],
                               pb["report_phrase"])
    assert header == ph["phrase"] and header.count("Dec 21") == 1


@pytest.mark.parametrize("when", ["amc", "bmo", ""])
def test_a_day0_phrase_carries_no_date_so_the_header_keeps_its_own(when):
    now = _et(2026, 12, 16, 10, 0)
    ph = rw.state(date(2026, 12, 16), when, now)
    assert ph["ahead"] is False and ph["phrase"] and "(Dec" not in ph["phrase"]
    pb = _playbook(_held(when), now)
    header = rdo.playbook_when(pb["earnings_date"].strftime("%b %d"), pb["days_until"],
                               pb["report_phrase"])
    assert header == f"Dec 16 ({ph['phrase']})" and header.count("Dec 16") == 1


def test_a_name_with_no_report_day_state_is_unchanged():
    # reports in 5 days: no report-day state, so no phrase: "Dec 21 (5d)"
    pb = _playbook(_held("bmo", days=5), _et(2026, 12, 16, 10, 0))
    assert pb["report_phrase"] is None and pb["days_until"] == 5
    assert rdo.playbook_when("Dec 21", pb["days_until"], pb["report_phrase"]) == "Dec 21 (5d)"


# ── the Playbook header is wired to the helper (both ends) ────────────────────

def test_app_playbook_header_uses_playbook_when_and_no_second_date():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    assert "from stock_analyzer import report_date_once as _report_date_once" in src
    i = src.index("_report_date_once.playbook_when(")
    block = src[i - 400:i + 260]
    assert "_earn_dt_str, _pb['days_until'], _pb.get('report_phrase')" in block
    # the old composition printed the date and then the phrase
    assert "{_earn_dt_str}" not in block      # only passed to the helper, never printed beside it


# ── the Brief headline and its label parse ────────────────────────────────────

def test_brief_headline_prints_the_report_date_once():
    item = _brief(_ahead_held("bmo", FRI), FRI_LAST, today=FRI)
    assert item["report_phrase"] == LAST_BMO
    assert "2026-12-21" not in item["headline"]
    assert item["headline"].count("Dec 21") == 1
    assert item["headline"] == f"earnings in 3d: {LAST_BMO}, weight 19.0%"


def test_the_card_label_still_reads_earnings_in_3d_from_the_new_headline():
    # decision_bucket._card_label splits the headline at " (" to get "earnings in 3d"; with the
    # ISO date gone the first " (" is inside the phrase's "(Dec 21)".
    head = f"earnings in 3d: {LAST_BMO}, weight 19.0%"
    item = {"headline": head, "action": {"type": "WATCH"}, "ticker": "AAA", "icon": "📅"}
    assert _card_label(item, "review").endswith("earnings in 3d")
    # and the legacy headline form still reads the same
    legacy = {"headline": "earnings in 2d (2026-10-17), weight 5.0%",
              "action": {"type": "WATCH"}, "ticker": "AAA", "icon": "📅"}
    assert _card_label(legacy, "review").endswith("earnings in 2d")


@pytest.mark.parametrize("head,want", [
    # every headline shape the two producers emit reaches the label as "earnings <when>"
    (f"earnings in 3d: {LAST_BMO}, weight 19.0%", "earnings in 3d"),
    ("earnings TODAY (2026-12-16): reports after today's close, weight 19.0%", "earnings TODAY"),
    ("earnings in 2d (2026-10-17), weight 5.0%", "earnings in 2d"),
])
def test_card_label_reads_every_earnings_headline_shape(head, want):
    item = {"headline": head, "action": {"type": "WATCH"}, "ticker": "AAA", "icon": "📅"}
    assert _card_label(item, "review").endswith(want)


def test_a_non_earnings_headline_with_a_colon_is_not_truncated():
    # only a headline that starts "earnings " reaches the split; any other keeps its own label
    item = {"headline": "CPI in 1d (2026-12-10) · affected: AAA, BBB", "ticker": None,
            "action": {"type": "WATCH"}, "icon": "🌐"}
    assert _card_label(item, "review").endswith("WATCH")
    news = {"headline": "AAA: guidance cut", "action": {"type": "WATCH"}, "ticker": "AAA"}
    assert _card_label(news, "review").endswith("WATCH")

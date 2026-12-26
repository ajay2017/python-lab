"""Batch 1b C2a: the weekly debrief email names section 4 "Standing sell decisions" on a row
the app wrote (decision_sections_version 1) and "One thing to watch (old wording)" on a row
written before; Patterns gets the same flag. Each variant keeps its accent colour."""
import re

import pytest

from stock_analyzer import debrief_standing as ds
from stock_analyzer import notify

pytestmark = pytest.mark.fast


def _debrief(version, **kw):
    d = {"week_ending": "2026-12-27", "metrics_version": 2, "performance_pct": 1.0,
         "section_facts": "Facts.", "section_decisions": "• Decisions.",
         "section_patterns": "• 3 of 4.", "section_watchnext": "• Standing line."}
    if version is not None:
        d["decision_sections_version"] = version
    d.update(kw)
    return d


def test_a_v1_debrief_renders_the_standing_heading_with_the_green_accent():
    html = notify.render_debrief_email(_debrief(1), period=None)
    assert "Standing sell decisions" in html and "One thing to watch" not in html
    assert "(old wording)" not in html
    assert re.search(r"border-left:4px solid #10b981[^>]*>.{0,400}Standing sell decisions", html, re.S)


@pytest.mark.parametrize("version", [None, float("nan"), 0, 2])
def test_an_old_row_renders_the_old_wording_flag_on_section_4_and_patterns_with_colours(version):
    html = notify.render_debrief_email(_debrief(version), period=None)
    assert "One thing to watch (old wording)" in html
    assert "Patterns this week (old wording)" in html
    assert "Standing sell decisions" not in html
    assert re.search(r"border-left:4px solid #10b981[^>]*>.{0,400}One thing to watch \(old wording\)",
                     html, re.S)
    assert re.search(r"border-left:4px solid #f59e0b[^>]*>.{0,400}Patterns this week \(old wording\)",
                     html, re.S)


def test_every_heading_variant_has_a_colour_key():
    for title in (ds.HEADING_STANDING, ds.HEADING_OLD_WATCH, ds.HEADING_OLD_WATCH + ds.OLD_SUFFIX,
                  ds.HEADING_PATTERNS, ds.HEADING_PATTERNS + ds.OLD_SUFFIX):
        html = notify._email_section(title, "• x", notify.DEBRIEF_SECTION_COLOURS)
        assert "#6b7280" not in html, title      # the grey fallback means no key was found

"""R7 C11 SummaryPreChangeGreens (pure part): when may a green "all clear" render on
Summary's Active Vetoes card, the thesis card's ALL HELD badge and Signals' Diversification
tab. A green needs BOTH a memo built today at the current epoch and a FRESH cache stamp;
a book change (or a stale stamp) reads "stale", anything unknown reads "unchecked"."""
import pytest

from stock_analyzer import coord_freshness as cf
from stock_analyzer import home_currency as hc

pytestmark = pytest.mark.fast

FRESH, STALE, ABSENT = cf.FRESH, cf.STALE, cf.ABSENT


def test_fresh_needs_a_current_memo_and_a_fresh_stamp():
    assert hc.summary_green_state("current", FRESH) == "fresh"


@pytest.mark.parametrize("memo,cache", [
    ("book_changed", FRESH), ("book_changed", STALE), ("book_changed", ABSENT),
    ("current", STALE),
])
def test_a_changed_book_or_stale_stamp_reads_stale(memo, cache):
    assert hc.summary_green_state(memo, cache) == "stale"


@pytest.mark.parametrize("memo,cache", [
    ("absent", FRESH), ("other_day", FRESH), ("absent", ABSENT), ("other_day", ABSENT),
    ("current", ABSENT), ("other_day", STALE),
])
def test_no_build_for_today_or_no_stamp_reads_unchecked_or_stale(memo, cache):
    got = hc.summary_green_state(memo, cache)
    # a stale stamp is "stale" whatever the memo says; otherwise it is simply unchecked
    assert got == ("stale" if cache == STALE else "unchecked")


@pytest.mark.parametrize("memo,cache", [
    (None, FRESH), ("current", None), ("weird", "weird"), (True, FRESH), ("current", 1),
])
def test_unknown_inputs_fail_closed_never_fresh(memo, cache):
    assert hc.summary_green_state(memo, cache) != "fresh"


def test_green_lines():
    assert hc.summary_green_line("fresh") is None
    assert hc.summary_green_line("stale") == (
        "Not re-checked since your holdings changed; open Home.")
    assert hc.summary_green_line("unchecked") == (
        "Not checked against today's Home build; open Home.")
    # an unknown state never yields a green (None) -- it fails closed to the unchecked line
    assert hc.summary_green_line("???") == hc.summary_green_line("unchecked")
    assert hc.summary_green_line(None) == hc.summary_green_line("unchecked")


def test_diversification_line_only_when_not_fresh():
    assert hc.diversification_green_line(FRESH) is None
    assert hc.diversification_green_line(STALE) == (
        "Diversification was last checked before your holdings changed; "
        "open Home to re-check.")


@pytest.mark.parametrize("state", [ABSENT, None, "garbage"])
def test_diversification_absent_or_unknown_reads_not_checked(state):
    assert hc.diversification_green_line(state) == (
        "Not checked against today's Home build; open Home.")


def test_green_heading_only_says_re_checked_for_stale():
    assert hc.summary_green_heading("fresh") is None
    assert hc.summary_green_heading("stale") == "Not re-checked"
    assert hc.summary_green_heading("unchecked") == "Not checked"
    assert hc.summary_green_heading(None) == "Not checked"
    assert hc.summary_green_heading("???") == "Not checked"


def test_badge_text_is_the_upper_cased_heading():
    assert str(hc.summary_green_heading("stale")).upper() == "NOT RE-CHECKED"
    assert str(hc.summary_green_heading("unchecked")).upper() == "NOT CHECKED"
    assert str(hc.summary_green_heading("???")).upper() == "NOT CHECKED"

"""R1-A A2 (NewsPartialUnderFive): 1-4 names whose news couldn't be checked now get the
partial disclosure too (below NEWS_FEED_OUTAGE_MIN_TICKERS it used to read as nothing, so
the critical-news / warning-news checks and Grow Today's negative-news Skip silently did not
run on them). The >= 5 text and the outage text are unchanged. No threshold change."""
import pytest

from stock_analyzer import news_feed as nf
from stock_analyzer.constants import NEWS_FEED_OUTAGE_MIN_TICKERS

pytestmark = pytest.mark.fast


def _partial(names):
    return {"state": "ok", "checked": 3, "with_news": 3,
            "unavailable": names, "none": [], "partial": True}


def test_no_unavailable_names_is_none():
    assert nf.brief_news_disclosure(_partial([])) is None
    assert nf.brief_news_disclosure(
        {"state": "ok", "checked": 5, "with_news": 5, "unavailable": [],
         "none": [], "partial": False}) is None


def test_every_count_below_the_outage_minimum_discloses():
    for n in range(1, NEWS_FEED_OUTAGE_MIN_TICKERS):
        d = nf.brief_news_disclosure(_partial([f"T{i}" for i in range(n)]))
        assert d is not None and d["level"] == "partial", n
        assert all(f"T{i}" in d["text"] for i in range(n)), n


def test_one_name_is_named_in_a_singular_line():
    d = nf.brief_news_disclosure(_partial(["ANT"]))
    assert d == {"level": "partial", "text": (
        "📰 News couldn't be checked for ANT this run, so the critical-news / "
        "warning-news checks and Grow Today's negative-news Skip did not run on it.")}


def test_two_names_are_counted_and_named():
    d = nf.brief_news_disclosure(_partial(["A", "B"]))
    assert d == {"level": "partial", "text": (
        "📰 News couldn't be checked for 2 names this run (A, B), so the critical-news / "
        "warning-news checks and Grow Today's negative-news Skip did not run on them.")}


def test_four_names_are_all_named_with_no_ellipsis():
    d = nf.brief_news_disclosure(_partial(["A", "B", "C", "D"]))
    assert d["level"] == "partial"
    assert "4 names this run (A, B, C, D)," in d["text"]
    assert "…" not in d["text"]


def test_five_names_keep_the_old_text_byte_for_byte():
    d = nf.brief_news_disclosure(_partial(["A", "B", "C", "D", "E"]))
    assert d == {"level": "partial", "text": (
        "📰 News feed partly unavailable — news couldn't be checked for 5 names "
        "(A, B, C, D, E); for those names the critical-news / warning-news checks and "
        "Grow Today's negative-news Skip did not run.")}
    d7 = nf.brief_news_disclosure(_partial(list("ABCDEFG")))
    assert "for 7 names (A, B, C, D, E, …);" in d7["text"]


def test_outage_text_is_unchanged():
    d = nf.brief_news_disclosure(
        {"state": "outage", "checked": 12, "with_news": 0, "unavailable": ["A"],
         "none": [], "partial": False})
    assert d == {"level": "outage", "text": (
        "📰 News feed unavailable this run — the critical-news and warning-news "
        "checks on your holdings and Grow Today's negative-news Skip did not run "
        "(0 of 12 names returned headlines). Scores count news sentiment as neutral meanwhile.")}


def test_an_all_cached_few_run_discloses_partial():
    st = nf.feed_state({t: {"news_status": "cached"} for t in "ABC"})
    d = nf.brief_news_disclosure(st)
    assert d is not None and d["level"] == "partial"
    assert "3 names this run (A, B, C)" in d["text"]


@pytest.mark.parametrize("bad", [None, "outage", 5, [], {}, {"state": "outage", "checked": "x"},
                                 {"state": "ok", "unavailable": 5}])
def test_none_and_malformed_return_none(bad):
    assert nf.brief_news_disclosure(bad) is None

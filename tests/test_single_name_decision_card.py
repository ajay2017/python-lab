"""A4 C3a-i: `single_name_decision.decide_card`, the per-card convenience both pages call.

Subject from the card (`root_tickers` / `subject`), weight / shares / holding count from the
enriched book (`held_trim_owner.book_inputs`, the row's `Weight (%)`, never the rec's own weight),
earnings days from the upper-cased {ticker: days} map. Never raises."""
from __future__ import annotations

import copy

import pandas as pd
import pytest

from stock_analyzer import single_name_decision as snd
from stock_analyzer.constants import SINGLE_NAME_CEILING as CEIL

pytestmark = pytest.mark.fast

ERR = "No single-name decision today: the check couldn't run."


def _book(rows):
    """A minimal enriched book: Ticker, Weight (%), Price, Market Value, Shares."""
    return pd.DataFrame([{"Ticker": t, "Weight (%)": w, "Price": 100.0,
                          "Market Value": sh * 100.0, "Shares": sh} for t, w, sh in rows])


def _rec(t="AAA", w=99.0, **kw):
    out = {"type": "single_name_concentration", "title": f"{t} {w}%",
           "root_tickers": [{"ticker": t, "weight": w}], "trim_shares": 4}
    out.update(kw)
    return out


COVER_SELL = {"AAA": {"exit": False, "shares": 7}}


# -- subject ---------------------------------------------------------------------------------

def test_subject_comes_from_root_tickers_and_is_upper_cased():
    book = _book([("AAA", 14.0, 50), ("BBB", 8.0, 10)])
    r = snd.decide_card(_rec("aaa"), {}, book, None)
    assert r["ticker"] == "AAA"
    assert "AAA" in r["text"]


def test_a_brief_card_without_root_tickers_reads_its_subject_key():
    card = {"type": "single_name_concentration", "subject": "aaa", "tickers": ["AAA"]}
    r = snd.decide_card(card, COVER_SELL, _book([("AAA", 14.0, 50)]), None)
    assert r["ticker"] == "AAA" and r["state"] == "act_sells"


@pytest.mark.parametrize("card", [None, "x", {}, {"type": "beta"}, {"type": "sharpe"},
                                  {"type": "single_name_concentration", "root_tickers": []},
                                  {"type": "single_name_concentration", "root_tickers": [{"ticker": ""}]},
                                  {"type": "single_name_concentration", "root_tickers": "AAA"}])
def test_an_unreadable_subject_is_the_error_result_never_a_blank_card(card):
    r = snd.decide_card(card, COVER_SELL, _book([("AAA", 14.0, 50)]), None)
    assert r["state"] == "unchecked" and r["reason"] == "error"
    assert r["text"] == ERR and r["ticker"] is None
    assert r["hold_line"] is None and r["refresh"] is False


# -- the book's weight, never the rec's own ----------------------------------------------------

def test_the_weight_is_the_books_not_the_recs():
    # the rec says 99%; the book says 14.0%: below the ceiling, so the "no trim" text and no hold line
    book = _book([("AAA", 14.0, 50)])
    r = snd.decide_card(_rec("AAA", 99.0), {}, book, None)
    assert r["state"] == "none"
    assert "is under the 15% ceiling now" in r["text"]
    assert r["hold_line"] is None


def test_the_books_weight_over_the_ceiling_gives_the_hold_line():
    r = snd.decide_card(_rec("AAA", 1.0), {}, _book([("AAA", 16.0, 50)]), None)
    assert r["state"] == "none"
    assert "16.0% of your book" in r["text"]
    assert r["hold_line"] == (f"Adds held: 📈 Grow Today adds nothing to AAA while it is at or "
                              f"above {CEIL:.0f}%.")


def test_a_name_missing_from_the_book_is_weight_unread():
    r = snd.decide_card(_rec("AAA"), {}, _book([("BBB", 14.0, 50)]), None)
    assert r["state"] == "unchecked" and r["reason"] == "weight_unread"
    assert r["ticker"] == "AAA"


# -- port_df None: the cover still wins, then weight_unread ------------------------------------

def test_no_book_still_relays_an_act_today_sale():
    r = snd.decide_card(_rec("AAA"), COVER_SELL, None, None)
    assert r["state"] == "act_sells" and r["reason"] == "sale"
    assert r["hold_line"] is None            # the weight is unread: no "at or above 15%" claim


def test_no_book_and_no_sale_is_weight_unread():
    r = snd.decide_card(_rec("AAA"), {}, None, None)
    assert r["state"] == "unchecked" and r["reason"] == "weight_unread"
    assert r["text"] == "No single-name decision today: AAA's weight couldn't be read."


def test_an_empty_book_is_weight_unread():
    r = snd.decide_card(_rec("AAA"), {}, pd.DataFrame(), None)
    assert r["reason"] == "weight_unread"


# -- the earnings map --------------------------------------------------------------------------

BOOK_14 = _book([("AAA", 14.0, 100)] + [(f"N{i}", 7.0, 10) for i in range(9)])   # n = 10 -> floor 15.0


@pytest.mark.parametrize("emap", [None, {}, {"BBB": 3}, "x", ["AAA"], 5])
def test_an_earnings_map_that_is_none_or_has_no_key_means_outside_the_window(emap):
    # 18.1% with no cover outside the window is a due trim Act Today lacks: fail closed
    book = _book([("AAA", 18.1, 100)] + [(f"N{i}", 9.0, 10) for i in range(9)])
    r = snd.decide_card(_rec("AAA"), {}, book, emap)
    assert r["state"] == "unchecked" and r["reason"] == "mismatch" and r["refresh"] is True


def test_the_earnings_map_key_is_this_tickers_days():
    r = snd.decide_card(_rec("AAA"), {}, BOOK_14, {"AAA": 3})
    assert r["state"] == "in_window" and r["reason"] == "under_line"
    assert "reports in 3d" in r["text"] and "15.0% earnings-week line" in r["text"]


def test_numpy_int_days_in_the_map_count_as_in_window():
    np = pytest.importorskip("numpy")
    r = snd.decide_card(_rec("AAA"), {}, BOOK_14, {"AAA": np.int64(0)})
    assert r["state"] == "in_window" and "reports today" in r["text"]


def test_a_float_or_bool_days_value_is_not_in_the_window():
    for bad in (3.0, True):
        r = snd.decide_card(_rec("AAA"), {}, BOOK_14, {"AAA": bad})
        assert r["state"] == "none", bad


# -- the other inputs are passed through -------------------------------------------------------

def test_conditional_and_unread_are_passed_through():
    book = _book([("AAA", 18.5, 100)])
    r = snd.decide_card(_rec("AAA"), {}, book, None, conditional=frozenset({"AAA"}))
    assert r["state"] == "conditional"
    r = snd.decide_card(_rec("AAA"), {}, book, None, unread=True)
    assert r["state"] == "unread" and r["refresh"] is True and r["ticker"] == "AAA"
    r = snd.decide_card(_rec("AAA"), None, book, None)
    assert r["state"] == "unchecked" and r["reason"] == "view"


def test_it_never_mutates_its_inputs():
    card, book, cover, emap = _rec("AAA"), BOOK_14, dict(COVER_SELL), {"AAA": 3}
    c0, b0, v0, e0 = copy.deepcopy(card), book.copy(), copy.deepcopy(cover), copy.deepcopy(emap)
    snd.decide_card(card, cover, book, emap)
    assert card == c0 and cover == v0 and emap == e0
    pd.testing.assert_frame_equal(book, b0)


def test_a_book_that_raises_is_the_error_result():
    class Boom:
        def __len__(self):
            raise RuntimeError("boom")

        columns = ()

    r = snd.decide_card(_rec("AAA"), {}, Boom(), None)
    # book_inputs swallows it (weight unread), and decide_card never raises either way
    assert r["state"] == "unchecked" and r["ticker"] == "AAA"

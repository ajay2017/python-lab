"""A4 C3a-i: the 🔧 Tune-up / 🔗 Risk Analysis single-name card states ONE decision
(`stock_analyzer.single_name_decision`, docs/plans/tuneup-sell.md "C3 build spec").

Written before the module (TDD): every state in its first-match order at 15.0 / 18.0 / 18.1,
the hold line only in decided states at w >= 15, helpers that never mutate their inputs, and a
text pin (no share count, "$", "**", "Sell" or "Trim ... by" in any single-name string)."""
from __future__ import annotations

import copy
import re

import pytest

from stock_analyzer import risk_card_decision
from stock_analyzer import single_name_decision as snd
from stock_analyzer.constants import SINGLE_NAME_CEILING as CEIL
from stock_analyzer.constants import SINGLE_NAME_TRIM_TRIGGER as TRIG

T = "AAA"
HOLD = f"Adds held: 📈 Grow Today adds nothing to {T} while it is at or above {CEIL:.0f}%."
MISMATCH = (f"No single-name decision today: {T} is over the {TRIG:.0f}% trim trigger but "
            f"🏠 Act Today has no trim of it, so the check didn't finish. 🔄 Refresh from Home.")
KEYS = {"state", "reason", "text", "hold_line", "refresh"}


def _d(w=16.0, shares=100.0, cover=None, **kw):
    if cover is None:
        cover = {}
    return snd.decide(T, w, shares, cover, **kw)


# -- shape ---------------------------------------------------------------------------------------

def test_result_shape():
    r = _d()
    assert set(r) == KEYS
    assert isinstance(r["text"], str) and r["text"]
    assert r["refresh"] in (True, False)


# -- 1 unread -------------------------------------------------------------------------------------

@pytest.mark.parametrize("w", [15.0, 18.0, 18.1])
def test_unread_wins_over_everything(w):
    r = _d(w, cover={T: {"exit": True, "shares": None}}, unread=True, conditional={T})
    assert r["state"] == "unread"
    assert r["text"] == risk_card_decision.unread_text("single-name")
    assert r["refresh"] is True
    assert r["hold_line"] is None


# -- 2 unchecked (view) ---------------------------------------------------------------------------

@pytest.mark.parametrize("cover", [None, "x", ["AAA"], {"AAA"}])
def test_cover_not_a_dict_is_unchecked_view(cover):
    r = snd.decide(T, 18.1, 100.0, cover)
    assert r["state"] == "unchecked" and r["reason"] == "view"
    assert r["text"] == (f"No single-name decision today: 🏠 Act Today couldn't be built, so its "
                         f"sales of {T} couldn't be checked.")
    assert r["hold_line"] is None


# -- 3 act_sells ----------------------------------------------------------------------------------

@pytest.mark.parametrize("w", [15.0, 18.0, 18.1, 30.0])
def test_act_today_exit(w):
    r = _d(w, cover={T: {"exit": True, "shares": None}})
    assert r["state"] == "act_sells" and r["reason"] == "exit"
    assert r["text"] == f"No separate trim: 🏠 Act Today exits {T} today."
    assert r["hold_line"] == HOLD


def test_act_today_risk_off_trim():
    r = _d(18.1, cover={T: {"exit": False, "shares": None, "risk_off": True}})
    assert r["state"] == "act_sells" and r["reason"] == "risk_off"
    assert r["text"] == f"No separate trim: today's sale of {T} is 🏠 Act Today's risk-off trim."


@pytest.mark.parametrize("entry", [{"exit": False, "shares": 7}, {"exit": False, "shares": None},
                                   "not-a-dict"])
def test_act_today_sized_or_unknown_sale(entry):
    r = _d(18.1, cover={T: entry})
    assert r["state"] == "act_sells" and r["reason"] == "sale"
    assert r["text"] == f"No separate trim: today's sale of {T} is the one on 🏠 Act Today."


def test_cover_match_is_case_insensitive():
    r = snd.decide("aaa", 18.1, 100.0, {"AAA": {"exit": True, "shares": None}})
    assert r["state"] == "act_sells"


def test_act_sells_beats_weight_unread_and_conditional():
    r = _d(None, cover={T: {"exit": True, "shares": None}}, conditional={T})
    assert r["state"] == "act_sells"
    assert r["hold_line"] is None          # weight unread: no "at or above 15%" claim


def test_act_sells_below_ceiling_has_no_hold_line():
    r = _d(12.0, cover={T: {"exit": False, "shares": 3}})
    assert r["state"] == "act_sells" and r["hold_line"] is None


# -- 4 weight unread ------------------------------------------------------------------------------

@pytest.mark.parametrize("w", [None, float("nan"), float("inf"), "x", 0.0, -3.0])
def test_weight_unread(w):
    r = _d(w)
    assert r["state"] == "unchecked" and r["reason"] == "weight_unread"
    assert r["text"] == f"No single-name decision today: {T}'s weight couldn't be read."
    assert r["hold_line"] is None


@pytest.mark.parametrize("shares", [None, float("nan"), 0.0, -1.0])
def test_shares_unread_fails_closed(shares):
    r = _d(18.1, shares=shares)
    assert r["state"] == "unchecked" and r["reason"] == "weight_unread"
    assert r["hold_line"] is None


# -- 5 conditional --------------------------------------------------------------------------------

@pytest.mark.parametrize("cond", [{T}, ["aaa"], frozenset({T, "BBB"})])
def test_conditional_report_day_trim(cond):
    r = _d(18.1, conditional=cond)
    assert r["state"] == "conditional"
    assert r["text"] == (f"No separate trim: 🏠 Act Today's trim of {T} applies only if the "
                         "company hasn't reported yet.")
    assert r["hold_line"] == HOLD


@pytest.mark.parametrize("cond", [None, 5, "AAA-not-iterable-claim", {"BBB"}])
def test_conditional_bad_or_other_name_is_no_claim(cond):
    r = _d(16.0, conditional=cond)
    assert r["state"] == "none"


# -- 6 subshare -----------------------------------------------------------------------------------

def test_subshare_above_trigger():
    # 1 share at 18.5%: floor(1 * 3.5 / 18.5) = 0
    r = _d(18.5, shares=1.0)
    assert r["state"] == "subshare"
    assert r["text"] == (f"No trim today: {T} is over the {TRIG:.0f}% trim trigger, but its excess "
                         f"over the {CEIL:.0f}% ceiling is under one share at today's price.")
    assert r["hold_line"] == HOLD


# -- 6 mismatch (fail closed) ---------------------------------------------------------------------

@pytest.mark.parametrize("w", [18.1, 25.0])
def test_trim_due_but_no_cover_is_mismatch(w):
    r = _d(w, shares=100.0, cover={})
    assert r["state"] == "unchecked" and r["reason"] == "mismatch"
    assert r["text"] == MISMATCH
    assert r["refresh"] is True
    assert r["hold_line"] is None


def test_trim_due_with_other_names_covered_is_still_mismatch():
    r = _d(18.1, cover={"BBB": {"exit": True, "shares": None}})
    assert r["reason"] == "mismatch"


# -- 6 in_window ----------------------------------------------------------------------------------

def test_in_window_under_the_earnings_line():
    # n = 10 -> floor = max(12, min(10 + 5, 22)) = 15.0; w 14 is under it
    r = _d(14.0, earnings_days=3, n_positions=10)
    assert r["state"] == "in_window" and r["reason"] == "under_line"
    assert r["text"] == (f"No trim today: {T} reports in 3d and is at or under its 15.0% "
                         "earnings-week line, so the earnings-week rule sizes no sale before the report.")
    assert r["hold_line"] is None          # 14 < 15


def test_in_window_under_the_line_above_ceiling_has_hold_line():
    # n = 5 -> floor 22.0; w 17 is under it and not above the 18% trigger
    r = _d(17.0, earnings_days=0, n_positions=5)
    assert r["state"] == "in_window" and r["reason"] == "under_line"
    assert "reports today" in r["text"] and "22.0%" in r["text"]
    assert r["hold_line"] == HOLD


def test_in_window_over_the_line_by_under_one_share():
    # n = 5 -> floor 22.0; 1 share at 23%: floor(1 * 13 / 23) = 0 shares to the 10% target
    r = _d(23.0, shares=1.0, earnings_days=7, n_positions=5)
    assert r["state"] == "in_window" and r["reason"] == "subshare"
    assert r["text"] == (f"No trim today: {T} reports in 7d; it is over its 22.0% earnings-week "
                         "line by less than one share at today's price.")
    assert r["hold_line"] == HOLD


def test_in_window_sized_but_no_cover_is_mismatch():
    # Opus review FIX-FIRST: n = 10 puts the earnings-week line at 15.0%, under the 18% trigger,
    # so a 16% name must not be told it is "over the 18% trim trigger".
    r = _d(16.0, shares=100.0, earnings_days=2, n_positions=10)
    assert r["state"] == "unchecked" and r["reason"] == "mismatch" and r["refresh"] is True
    assert r["text"] == (f"No single-name decision today: {T} reports in 2d and is over its 15.0% "
                         "earnings-week line, but 🏠 Act Today has no trim of it, so the check "
                         "didn't finish. 🔄 Refresh from Home.")
    assert f"{TRIG:.0f}% trim trigger" not in r["text"]


def test_in_window_small_book_standing_trim_no_cover_keeps_the_trigger_text():
    # n = 5 -> line 22.0%; 19% is above the 18% trigger, under the line: the standing trim to 15%
    r = _d(19.0, shares=100.0, earnings_days=2, n_positions=5)
    assert r["reason"] == "mismatch" and r["text"] == MISMATCH


def test_in_window_small_book_standing_trim_under_one_share():
    r = _d(19.0, shares=1.0, earnings_days=2, n_positions=5)
    assert r["state"] == "subshare"
    assert r["text"] == (f"No trim today: {T} is over the {TRIG:.0f}% trim trigger, but its excess "
                         f"over the {CEIL:.0f}% ceiling is under one share at today's price.")


@pytest.mark.parametrize("kw", [{}, {"earnings_days": 2, "n_positions": 10}])
def test_home_surface_mismatch_says_home_rechecks_it(kw):
    w = 16.0 if kw else 18.1
    r = _d(w, surface="home", **kw)
    assert r["reason"] == "mismatch" and r["refresh"] is True
    assert r["text"].endswith("It is re-checked on Home's next build.")
    assert "Refresh" not in r["text"]


def test_in_window_sized_and_covered_is_act_sells():
    r = _d(16.0, earnings_days=2, n_positions=10, cover={T: {"exit": False, "shares": 37}})
    assert r["state"] == "act_sells"


@pytest.mark.parametrize("days", [8, -1, None, True, 2.0])
def test_outside_window_days(days):
    # 18.1% with 100 shares outside the window and no cover = mismatch (trim due)
    r = _d(18.1, earnings_days=days)
    assert r["reason"] == "mismatch"


def test_numpy_int_days_count_as_in_window():
    np = pytest.importorskip("numpy")
    r = _d(14.0, earnings_days=np.int64(3), n_positions=10)
    assert r["state"] == "in_window"


# -- 6 none ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("w", [15.0, 16.4, 18.0])
def test_none_over_ceiling_not_above_trigger(w):
    r = _d(w)
    assert r["state"] == "none"
    assert r["text"] == (f"No trim today: {T} is {w:.1f}% of your book, at or over the {CEIL:.0f}% "
                         f"ceiling but not above the {TRIG:.0f}% single-name trim trigger, and "
                         "🏠 Act Today has no sale of it.")
    assert r["hold_line"] == HOLD


def test_none_below_ceiling():
    r = _d(14.9)
    assert r["state"] == "none"
    assert r["text"] == (f"No trim today: {T} is under the {CEIL:.0f}% ceiling now, and "
                         "🏠 Act Today has no sale of it.")
    assert r["hold_line"] is None


# -- boundaries in one place ----------------------------------------------------------------------

@pytest.mark.parametrize("w,state,reason", [
    (15.0, "none", "none"), (18.0, "none", "none"), (18.1, "unchecked", "mismatch")])
def test_trigger_boundary(w, state, reason):
    r = _d(w)
    assert (r["state"], r["reason"]) == (state, reason)


# -- never raises ---------------------------------------------------------------------------------

class _Boom:
    def __bool__(self):
        raise RuntimeError("boom")

    def __iter__(self):
        raise RuntimeError("boom")


@pytest.mark.parametrize("kw", [{"unread": _Boom()}, {"conditional": _Boom()},
                                {"n_positions": "x"}, {"earnings_days": object()}])
def test_never_raises(kw):
    r = _d(18.1, **kw)
    assert set(r) == KEYS and isinstance(r["text"], str)


def test_unread_flag_that_raises_reads_unread():
    assert _d(16.0, unread=_Boom())["state"] == "unread"


# -- text pin -------------------------------------------------------------------------------------

def _all_texts():
    cases = [
        _d(16.0, unread=True), snd.decide(T, 18.1, 100.0, None),
        _d(18.1, cover={T: {"exit": True, "shares": None}}),
        _d(18.1, cover={T: {"exit": False, "shares": None, "risk_off": True}}),
        _d(18.1, cover={T: {"exit": False, "shares": 7}}),
        _d(None), _d(18.1, conditional={T}), _d(18.5, shares=1.0), _d(18.1),
        _d(14.0, earnings_days=3, n_positions=10), _d(23.0, shares=1.0, earnings_days=7, n_positions=5),
        _d(16.0), _d(14.9),
    ]
    return [c["text"] for c in cases] + [c["hold_line"] for c in cases if c["hold_line"]]


def test_no_share_count_dollar_bold_sell_or_trim_by():
    for s in _all_texts():
        assert "$" not in s and "**" not in s, s
        assert "Sell" not in s, s
        assert not re.search(r"\bTrim\b.*\bby\b", s), s
        assert not re.search(r"\b\d+\s+shares?\b", s), s
        assert "7" not in s.replace("7d", ""), s      # the 7-share cover never leaks into text


# -- strip_sale / restore_deferred ----------------------------------------------------------------

def _card(t="AAA", typ="single_name_concentration"):
    return {"type": typ, "title": f"{t} 16.0% — Single-Name Overweight", "problem": "measured",
            "recommendation": "Trim **AAA** by ≈1pp", "expected_outcome": "frees $1",
            "trim_shares": 4, "trim_sized": True,
            "root_tickers": [{"ticker": t, "weight": 16.0}]}


def test_strip_sale_blanks_only_single_name_cards_and_never_mutates():
    items = [_card(), _card("BBB", "sector_concentration")]
    before = copy.deepcopy(items)
    out = snd.strip_sale(items)
    assert items == before
    assert out[0]["recommendation"] == "" and out[0]["expected_outcome"] == ""
    assert out[0]["trim_shares"] is None
    assert out[0]["problem"] == "measured" and out[0]["title"] == items[0]["title"]
    assert out[1] == items[1]


@pytest.mark.parametrize("bad", [None, "x", 5])
def test_strip_sale_bad_input(bad):
    assert snd.strip_sale(bad) == []


def test_strip_sale_skips_non_dicts():
    assert snd.strip_sale([_card(), "junk"])[1] == "junk"


def test_restore_deferred_puts_back_the_payload_card_and_never_mutates():
    cards = [_card("BBB")]
    deferred = {"AAA": {"text": "deferred", "card": _card("AAA")}}
    c0, d0 = copy.deepcopy(cards), copy.deepcopy(deferred)
    out = snd.restore_deferred(cards, deferred)
    assert cards == c0 and deferred == d0
    assert [c["root_tickers"][0]["ticker"] for c in out] == ["BBB", "AAA"]


def test_restore_deferred_no_duplicate_when_card_already_present():
    cards = [_card("AAA")]
    out = snd.restore_deferred(cards, {"AAA": {"text": "x", "card": _card("AAA")}})
    assert len(out) == 1


@pytest.mark.parametrize("deferred", [None, {}, "x", {"AAA": "not-a-dict"}, {"AAA": {"text": "t"}}])
def test_restore_deferred_bad_payload_keeps_cards(deferred):
    cards = [_card("BBB")]
    assert snd.restore_deferred(cards, deferred) == cards


def test_restore_deferred_bad_cards():
    assert snd.restore_deferred(None, None) == []

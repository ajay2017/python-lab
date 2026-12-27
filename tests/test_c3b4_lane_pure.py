"""BuyWindowSplit Part 2 C3b-4: the pure additions behind Home's Watchlist lane wiring.

`watchlist_lane.RUN_ROW` / `strip_unlocked_rooms`, `entry_rr_hold.lane_member`, the
`buy_decision.decide` carry of it, `unverified_read.fundamentals_gap_text(lane_member=)` and the
sizing-version bump (11 -> 12). No app.py import.
"""
import copy

import pytest

import cron_runner
from stock_analyzer import buy_decision, daily_briefing, daily_budget, entry_rr_hold
from stock_analyzer import unverified_read as uv
from stock_analyzer import watchlist_lane as wl

pytestmark = pytest.mark.fast


# ── A1: RUN_ROW ──────────────────────────────────────────────────────────────
def test_run_row_is_the_crons_watchlist_run_row():
    assert wl.RUN_ROW == cron_runner._WATCHLIST_RUN_ROW == 13


# ── A1: strip_unlocked_rooms ────────────────────────────────────────────────
def _card(tk, **kw):
    c = {"ticker": tk, "action": "ENTER_NOW", "group_room": {"set": ["A"]}, "sector": "Tech"}
    c.update(kw)
    return c


def _alloc(source="scan:watchlist", released_at=None):
    return {"shares": 3, "dollars": 300.0, "source": source, "released_at": released_at}


def test_an_unlocked_card_loses_its_group_room_and_a_locked_one_keeps_every_key():
    cards = {"AAA": _card("AAA"), "BBB": _card("BBB")}
    out = wl.strip_unlocked_rooms(cards, {"AAA": _alloc()})
    assert out["AAA"] == cards["AAA"]
    assert "group_room" not in out["BBB"]
    assert out["BBB"]["sector"] == "Tech" and out["BBB"]["action"] == "ENTER_NOW"


def test_any_allocation_source_locks_and_a_released_one_does_not():
    cards = {"AAA": _card("AAA"), "BBB": _card("BBB"), "CCC": _card("CCC")}
    allocs = {"AAA": _alloc("scan:morning"), "BBB": _alloc("intraday"),
              "CCC": _alloc("scan:watchlist", released_at="2026-12-26T10:00:00Z")}
    out = wl.strip_unlocked_rooms(cards, allocs)
    assert "group_room" in out["AAA"] and "group_room" in out["BBB"]
    assert "group_room" not in out["CCC"]


def test_it_never_mutates_the_input_and_accepts_a_list_of_cards():
    cards = [_card("aaa"), _card("BBB")]
    before = copy.deepcopy(cards)
    out = wl.strip_unlocked_rooms(cards, {"AAA": _alloc()})
    assert cards == before
    assert set(out) == {"AAA", "BBB"}
    assert "group_room" in out["AAA"] and "group_room" not in out["BBB"]
    assert out["AAA"] is not cards[0]


@pytest.mark.parametrize("allocs", [None, [], "x", 3])
def test_unread_allocations_strip_every_card(allocs):
    out = wl.strip_unlocked_rooms({"AAA": _card("AAA"), "BBB": _card("BBB")}, allocs)
    assert set(out) == {"AAA", "BBB"}
    assert all("group_room" not in c for c in out.values())


@pytest.mark.parametrize("cards", [None, "x", 7, (1, 2)])
def test_unreadable_cards_are_an_empty_dict(cards):
    assert wl.strip_unlocked_rooms(cards, {"AAA": _alloc()}) == {}


def test_a_malformed_card_or_allocation_row_never_raises():
    assert wl.strip_unlocked_rooms({"AAA": "nope", "": _card("X")}, {"AAA": _alloc()}) == {}
    out = wl.strip_unlocked_rooms({"AAA": _card("AAA")}, {"AAA": "garbage"})
    assert "group_room" not in out["AAA"]       # an unreadable row is not a lock


# ── A2: lane_member ──────────────────────────────────────────────────────────
def test_lane_member_three_states():
    assert entry_rr_hold.lane_member("aaa", {"lane_tickers": ["AAA", "BBB"]}) is True
    assert entry_rr_hold.lane_member("CCC", {"lane_tickers": ["AAA"]}) is False
    assert entry_rr_hold.lane_member("CCC", {"lane_tickers": []}) is False   # checked, none


@pytest.mark.parametrize("budget", [None, "x", [], {"lane_tickers": None}, {"lane_tickers": "AAA"},
                                    {}, {"grow_tickers": ["AAA"]}])
def test_lane_member_unknown_is_none_never_false(budget):
    assert entry_rr_hold.lane_member("AAA", budget) is None


def test_lane_member_never_raises():
    assert entry_rr_hold.lane_member(None, {"lane_tickers": ["AAA"]}) is False
    assert entry_rr_hold.lane_member("AAA", {"lane_tickers": [None, 3, "aaa"]}) is True


# ── A3: buy_decision.decide carries it ──────────────────────────────────────
def test_decide_crash_dict_carries_lane_member_none():
    out = buy_decision.decide(ticker="AAA", bundle=None, sctx=None, news_items=None, book=None,
                              run=None, today=None, now_et=None, epoch=0)
    assert out["decide_crashed"] is True
    assert "watchlist_lane_member" in out and out["watchlist_lane_member"] is None


def test_decide_success_path_stamps_the_lane_member_from_the_lane_budget():
    import inspect
    src = inspect.getsource(buy_decision.decide)
    assert "watchlist_lane_member=entry_rr_hold.lane_member(tk, _lane_budget)" in src


# ── A4: fundamentals_gap_text ───────────────────────────────────────────────
def _gap(**kw):
    base = dict(held=False, lane=False, book_known=True, refresh_clears=False)
    base.update(kw)
    return uv.fundamentals_gap_text("AAA", **base)


def test_lane_member_branch_text():
    t = _gap(lane_member=True)
    assert t == ("No buy decision on AAA from this page until its fundamentals read again; "
                 "🏠 Home's 📋 Watchlist lane call on AAA stands as shown there.")


def test_omitting_lane_member_reads_exactly_as_before():
    for kw in ({}, {"lane": True}, {"lane": None}, {"watchlist_emailed": True}, {"held": True},
               {"book_known": None}):
        assert _gap(**kw) == _gap(lane_member=None, **kw)
        assert _gap(**kw) == _gap(lane_member=False, **kw)
    assert "Grow Today has no buy call on AAA today" in _gap()


def test_lane_member_precedence():
    # a held name, an unreadable book and Grow Today's own lane all outrank it
    assert "No add decision on AAA" in _gap(lane_member=True, held=True)
    assert "your holdings read again" in _gap(lane_member=True, book_known=None)
    assert "was made on an earlier read" in _gap(lane_member=True, lane=True)
    # an emailed Watchlist name outranks it (its text names the email)
    assert "emailed with a size today" in _gap(lane_member=True, watchlist_emailed=True)
    # it outranks "Grow Today has no buy call"
    t = _gap(lane_member=True, lane=False)
    assert "Watchlist lane call on AAA stands" in t and "has no buy call" not in t
    # and the unknown-lane text too
    assert "Watchlist lane call on AAA stands" in _gap(lane_member=True, lane=None)


def test_lane_member_text_takes_the_refresh_sentence_like_the_others():
    assert _gap(lane_member=True, refresh_clears=True).endswith(uv._REFRESH)


# ── A5: the sizing version ──────────────────────────────────────────────────
def test_both_sizing_versions_are_14_and_equal():
    # 13 -> 14 with BuyWindowSplit Part 2 C3b-8b (2026-12-26); 12 -> 13 was C3b-8a
    assert daily_budget.BUDGET_SIZING_VERSION == daily_briefing.SIZING_FORMULA_VERSION == 14

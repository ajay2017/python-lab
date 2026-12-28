"""BuyWindowSplit Part 2 C3b-3: `watchlist_lane_view.view`, the render-ready Home lane (not wired).

Pure text decisions: None when the lane isn't wired, the unread result for anything malformed, the
three day-state lines (before the first scan, Grow Today holding new buys, the market closed), the
per-card size or no-size reason, and the withdrawn / no-decision / cooled lines. A few tests build
the lane through the real chain (`decide` -> `merge` -> `postpass`) so the view reads real shapes.
"""
import copy
import itertools

import pytest

from stock_analyzer import budget_view as bv
from stock_analyzer import daily_budget as dbud
from stock_analyzer import hold_reasons, session_phase
from stock_analyzer import watchlist_lane as wl
from stock_analyzer import watchlist_lane_view as V
from stock_analyzer.daily_briefing import lane_sizer
from tests import test_watchlist_lane_budget as B
from tests import test_watchlist_lane_decide as D

pytestmark = pytest.mark.fast

UNREAD = {"state": "unread", "lines": [V.UNREAD_LINE], "cards": []}


def _sz(shares=6, tc=63.0, stop=9.2, stop_pct=8.0, pct=1.2, lo=10.0, hi=10.5, **kw):
    s = {"shares": shares, "total_cost": tc, "stop": stop, "stop_pct": stop_pct, "port_pct": pct,
         "entry_lo": lo, "entry_hi": hi}
    s.update(kw)
    return s


def _card(tk="AAA", sizing=None, **kw):
    c = {"ticker": tk, "action": "ENTER_NOW", "score": 72.0, "price": 10.4, "stop": 9.2,
         "tier": wl.TIER_STILL_READY, "tier_name": "still_ready", "emailed": False,
         "sizing": _sz() if sizing is None else sizing}
    c.update(kw)
    return c


def _lane(cards=(), state="ok", banner=None, **kw):
    lane = {"state": state, "cards": list(cards), "withdrawn": [], "no_decision": [], "cooled": [],
            "lane_tickers": [], "banner": banner}
    lane.update(kw)
    return lane


def _grow(lane, **over):
    g = D._grow(**over)
    if lane is not None:
        g["watchlist_lane"] = lane
    return g


def _one(card, **kw):
    out = V.view(_grow(_lane([card])), **kw)
    return out["cards"][0], out


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _strings(v)


def _aloc(tk_shares):
    return {tk: D._alloc(shares=sh, dollars=sh * 100.0) for tk, sh in tk_shares.items()}


# ═════════════════ the constants ═════════════════
def test_the_text_constants_are_pinned():
    assert V.UNREAD_LINE == "📋 No decision on Watchlist buys: today's Watchlist couldn't be read."
    assert V.PRE_OPEN_LINE == "📋 No Watchlist buy before the 9:45 scan."
    assert V.HELD_LINE == "📋 No Watchlist buy while 🏠 Grow Today holds new buys (above)."
    assert V.NO_BUY_LINE == "📋 No Watchlist buy now."
    assert V.RELEASE_POINTER == " To free that room, use “Not buying these today?” above."
    assert V.COOLED_PREFIX == "📋 Ready in today's scan, not a buy now: "
    assert V.EMAILED_TAG == "📧 Emailed today"
    assert V.NOT_SIZED_FAILED == "Not sized: sizing couldn't run."
    assert V.NOT_SIZED_NO_PRICE == "Not sized: no usable price or stop."
    assert V.NOT_SIZED_GENERIC == "Not sized today."


# ═════════════════ not wired / malformed / never raises ═════════════════
@pytest.mark.parametrize("grow", [None, [], "x", 5, ()])
def test_a_grow_that_is_not_a_dict_is_none(grow):
    assert V.view(grow) is None


def test_a_grow_without_a_lane_key_is_none():
    assert V.view(D._grow()) is None
    assert V.view({}) is None


@pytest.mark.parametrize("lane", [
    None, "x", 5, [], {}, {"cards": []}, {"state": "bogus", "cards": []}, {"state": None, "cards": []},
    {"state": "ok"}, {"state": "ok", "cards": None}, {"state": "ok", "cards": "x"},
    {"state": "ok", "cards": [1]}, {"state": "closed", "cards": [None]},
])
def test_a_malformed_lane_is_the_unread_result(lane):
    assert V.view(_grow(None, watchlist_lane=lane)) == UNREAD


def test_the_unread_result_is_not_shared_state():
    a = V.view(_grow(None, watchlist_lane=None))
    a["lines"].append("x")
    assert V.view(_grow(None, watchlist_lane=None)) == UNREAD


class _Boom(dict):
    def get(self, *a, **k):
        raise RuntimeError("boom")


def test_a_card_that_raises_on_access_never_raises_out():
    boom = _Boom(ticker="AAA", sizing={"shares": 1})
    assert V.view(_grow(_lane([boom]))) == UNREAD


def test_a_grow_that_raises_on_access_never_raises_out():
    g = _Boom(watchlist_lane=_lane([_card()]))
    assert V.view(g) == UNREAD


def test_a_lane_whose_list_entries_are_garbage_never_raises():
    lane = _lane([_card()], withdrawn=[None, 3, {"line": None}], no_decision=["x", {}],
                 cooled=[None, {"ticker": None}, {"reason": "r"}])
    out = V.view(_grow(lane))
    assert out["state"] == "ok" and len(out["cards"]) == 1 and out["lines"] == []


def test_the_view_never_mutates_its_inputs():
    lane = _lane([_card(), _card("BBB", sizing={})], withdrawn=[{"ticker": "W", "line": "W: x."}],
                 cooled=[{"ticker": "C", "reason": "r."}])
    g = _grow(lane)
    allocs = _aloc({"AAA": 5})
    before, ab = copy.deepcopy(g), copy.deepcopy(allocs)
    V.view(g, allocs=allocs, held=set(), sold=set(), mask=True)
    assert g == before and allocs == ab


# ═════════════════ the day-state lines ═════════════════
def _pre_open_lane():
    return _lane([], state=wl.STATE_CLOSED, banner="No Watchlist name is sized before the 9:30 AM ET open.")


def test_pre_open_says_the_scan_line_with_no_clause_when_nothing_was_emailed():
    out = V.view(_grow(_pre_open_lane()), phase=session_phase.PRE_OPEN, allocs={}, held=set(),
                 sold=set())
    assert out == {"state": "closed", "lines": [V.PRE_OPEN_LINE], "cards": []}


@pytest.mark.parametrize("allocs, held, sold", [
    (None, set(), set()), ({}, set(), set()), ({"AAA": D._alloc()}, None, set()),
    ({"AAA": D._alloc()}, set(), None), ({"AAA": D._alloc()}, {"AAA"}, set()),
    ({"AAA": D._alloc()}, set(), {"AAA"}), ({"AAA": D._alloc(source="scan:morning")}, set(), set()),
])
def test_pre_open_names_no_one_when_the_emailed_set_is_empty_or_unread(allocs, held, sold):
    out = V.view(_grow(_pre_open_lane()), phase=session_phase.PRE_OPEN, allocs=allocs, held=held,
                 sold=sold)
    assert out["lines"] == [V.PRE_OPEN_LINE]


def test_pre_open_names_one_two_and_three_emailed_names():
    kw = dict(phase=session_phase.PRE_OPEN, held=set(), sold=set())
    one = V.view(_grow(_pre_open_lane()), allocs=_aloc({"AAA": 5}), **kw)["lines"]
    assert one == [V.PRE_OPEN_LINE + " AAA was emailed with a size this morning: its room stays "
                                     "held in today's budget."]
    two = V.view(_grow(_pre_open_lane()), allocs=_aloc({"BBB": 5, "AAA": 2}), **kw)["lines"]
    assert two == [V.PRE_OPEN_LINE + " AAA and BBB were emailed with a size this morning: their "
                                     "room stays held in today's budget."]
    three = V.view(_grow(_pre_open_lane()), allocs=_aloc({"CCC": 1, "AAA": 5, "BBB": 2}), **kw)["lines"]
    assert three == [V.PRE_OPEN_LINE + " AAA, BBB and CCC were emailed with a size this morning: "
                                       "their room stays held in today's budget."]


def test_pre_open_drops_a_held_name_from_the_clause():
    out = V.view(_grow(_pre_open_lane()), phase=session_phase.PRE_OPEN,
                 allocs=_aloc({"AAA": 5, "BBB": 2}), held={"AAA"}, sold=set())
    assert out["lines"] == [V.PRE_OPEN_LINE + " BBB was emailed with a size this morning: its room "
                                              "stays held in today's budget."]


@pytest.mark.parametrize("over", [
    {"entry_hold": {"check": "tone_not_today", "reason": "stale read."}}, {"tone": "bear"},
])
def test_grow_holding_the_day_reads_the_held_line(over):
    out = V.view(_grow(_lane([_card()]), **over))
    assert out == {"state": "ok", "lines": [V.HELD_LINE], "cards": []}


def test_a_held_lane_state_reads_the_held_line_with_the_emailed_clause():
    lane = _lane([], state=wl.STATE_HELD, banner="Holding new buys today (x): no Watchlist name is sized.")
    out = V.view(_grow(lane), allocs=_aloc({"AAA": 5, "BBB": 1}), held=set(), sold=set())
    assert out["state"] == "held" and out["cards"] == []
    assert out["lines"] == [V.HELD_LINE + " AAA and BBB were emailed with a size this morning: their "
                                          "room stays held in today's budget."]


def test_grow_holding_the_day_wins_in_every_phase_including_pre_open():
    hold = {"check": "tone_not_today", "reason": "stale read."}
    for over in ({"entry_hold": hold}, {"tone": "bear"}):
        g = _grow(_pre_open_lane(), **over)
        for ph in (session_phase.PRE_OPEN, session_phase.AFTER_CLOSE, None):
            assert V.view(g, phase=ph)["lines"] == [V.HELD_LINE], (over, ph)
    held_lane = _grow(_lane([], state=wl.STATE_HELD), tone="up")
    assert V.view(held_lane, phase=session_phase.PRE_OPEN)["lines"] == [V.HELD_LINE]


def test_a_closed_lane_with_no_grow_hold_reads_the_pre_open_line_only_pre_open():
    g = _grow(_pre_open_lane())
    assert V.view(g, phase=session_phase.PRE_OPEN)["lines"] == [V.PRE_OPEN_LINE]
    assert V.view(g, phase=session_phase.AFTER_CLOSE)["lines"] == [
        "📋 No Watchlist name is sized before the 9:30 AM ET open."]
    assert V.view(g)["lines"] == ["📋 No Watchlist name is sized before the 9:30 AM ET open."]


def test_a_pre_open_phase_does_not_change_a_lane_that_is_not_closed():
    out = V.view(_grow(_lane([_card()])), phase=session_phase.PRE_OPEN)
    assert out["state"] == "ok" and len(out["cards"]) == 1


def test_a_closed_lane_reads_its_own_banner_and_never_a_card():
    lane = _lane([_card()], state=wl.STATE_CLOSED, banner="No Watchlist name is sized after the close.")
    out = V.view(_grow(lane), phase=session_phase.AFTER_CLOSE)
    assert out == {"state": "closed", "lines": ["📋 No Watchlist name is sized after the close."],
                   "cards": []}


@pytest.mark.parametrize("banner", [None, "", "  ", 5])
def test_a_closed_lane_without_a_banner_reads_the_fallback(banner):
    out = V.view(_grow(_lane([], state=wl.STATE_CLOSED, banner=banner)))
    assert out["lines"] == ["📋 No Watchlist buy now: the market is closed."] and out["cards"] == []


# ═════════════════ the other states ═════════════════
def test_not_yet_says_its_banner_and_still_renders_an_emailed_locked_card():
    sz = _sz(budget_reserved=True)
    card = _card("AAA", sizing=sz, emailed=True, tier=wl.TIER_LOCKED, tier_name="locked")
    lane = _lane([card], state=wl.STATE_NOT_YET, banner="Today's scan hasn't finished. Names already "
                                                        "emailed with a size keep it.")
    out = V.view(_grow(lane))
    assert out["state"] == "not_yet"
    assert out["lines"] == ["📋 Today's scan hasn't finished. Names already emailed with a size keep it."]
    c = out["cards"][0]
    assert c["ticker"] == "AAA" and c["emailed"] is True and c["tag"] == V.EMAILED_TAG
    assert c["tier_name"] == "locked" and c["shares"] == 6
    assert c["size_text"].startswith("Buy today: ≈6 shares between") and c["no_size_reason"] is None
    assert c["notes"] == []                      # the tag says "reserved"


@pytest.mark.parametrize("state", [wl.STATE_NOT_YET, wl.STATE_UNREAD])
def test_a_non_ok_lane_without_a_banner_reads_the_unread_line(state):
    out = V.view(_grow(_lane([], state=state, banner=None)))
    assert out["lines"] == [V.UNREAD_LINE] and out["state"] == state


def test_an_ok_lane_with_no_card_says_no_buy_first_then_the_rest():
    lane = _lane([], withdrawn=[{"ticker": "W", "line": "W: no longer a buy today (x). Its room stays "
                                                         "held in today's budget."}])
    out = V.view(_grow(lane))
    assert out["lines"][0] == V.NO_BUY_LINE and len(out["lines"]) == 2 and out["cards"] == []


def test_an_ok_lane_with_a_card_has_no_no_buy_line():
    out = V.view(_grow(_lane([_card()])))
    assert V.NO_BUY_LINE not in out["lines"] and out["lines"] == []


def test_a_card_with_no_ticker_is_skipped_and_the_no_buy_line_follows():
    out = V.view(_grow(_lane([_card(" "), _card(None)])))
    assert out["cards"] == [] and out["lines"] == [V.NO_BUY_LINE]


def test_cards_keep_lane_order_and_the_ticker_is_upper_cased():
    out = V.view(_grow(_lane([_card(" bbb "), _card("aaa")])))
    assert [c["ticker"] for c in out["cards"]] == ["BBB", "AAA"]


# ═════════════════ withdrawn / no decision / cooled ═════════════════
def test_a_withdrawn_line_carries_the_release_pointer():
    line = "AAA: no longer a buy today (🏠 Grow Today holds it above). Its 5 sh stay held."
    out = V.view(_grow(_lane([], withdrawn=[{"ticker": "AAA", "line": line}])), releasable={"AAA"})
    assert out["lines"] == [V.NO_BUY_LINE, line + V.RELEASE_POINTER]
    # an end-to-end withdrawn line without the popover on screen stands alone
    assert V.view(_grow(_lane([], withdrawn=[{"ticker": "AAA", "line": line}])))["lines"][-1] == line


@pytest.mark.parametrize("rel", [None, set(), [], {"BBB"}, "AAA", 5, {"aaa "[:0]}, [None, 3]])
def test_no_release_pointer_unless_the_ticker_is_in_releasable(rel):
    line = "AAA: no longer a buy today (x). Its room stays held in today's budget."
    out = V.view(_grow(_lane([], withdrawn=[{"ticker": "AAA", "line": line}])), releasable=rel)
    assert out["lines"] == [V.NO_BUY_LINE, line]


def test_releasable_is_case_and_container_insensitive():
    line = "AAA: no longer a buy today (x)."
    for rel in ({"aaa"}, [" AAA "], ("AAA",), frozenset({"AAA", "ZZZ"})):
        out = V.view(_grow(_lane([], withdrawn=[{"ticker": "AAA", "line": line}])), releasable=rel)
        assert out["lines"][-1] == line + V.RELEASE_POINTER, rel


def test_with_two_withdrawn_names_only_the_releasable_one_gets_the_pointer():
    wd = [{"ticker": "AAA", "line": "AAA: no longer a buy today (x)."},
          {"ticker": "BBB", "line": "BBB: no longer a buy today (y)."}]
    out = V.view(_grow(_lane([], withdrawn=wd)), releasable={"BBB"})
    assert out["lines"] == [V.NO_BUY_LINE, "AAA: no longer a buy today (x).",
                            "BBB: no longer a buy today (y)." + V.RELEASE_POINTER]


def test_a_withdrawn_entry_without_a_line_is_skipped():
    out = V.view(_grow(_lane([_card()], withdrawn=[{"ticker": "W"}, {"line": 5}, "x"])))
    assert out["lines"] == []


def _veto_grow(lane, *tickers):
    g = _grow(lane)
    g["news_skipped"] = [{"ticker": t} for t in tickers]
    return g


def test_no_decision_and_cooled_skip_a_vetoed_unemailed_name_but_keep_an_emailed_one():
    nd = [{"ticker": "VET", "emailed": False, "line": "VET: no decision today (x)."},
          {"ticker": "VEM", "emailed": True, "line": "VEM: no decision today (y). Its room stays held."},
          {"ticker": "OTH", "emailed": False, "line": "OTH: no decision today (z)."}]
    cooled = [{"ticker": "VET", "reason": "a"}, {"ticker": "COL", "reason": "b."}]
    lane = _lane([_card()], no_decision=nd, cooled=cooled)
    out = V.view(_veto_grow(lane, "VET", "VEM"))
    assert out["lines"] == ["VEM: no decision today (y). Its room stays held.",
                            "OTH: no decision today (z).",
                            V.COOLED_PREFIX + "COL (b)."]


def test_a_vetoed_cooled_name_alone_leaves_no_cooled_line():
    lane = _lane([_card()], cooled=[{"ticker": "vet", "reason": "a"}])
    assert V.view(_veto_grow(lane, "VET"))["lines"] == []


def test_unreadable_grow_vetoes_skip_nothing():
    lane = _lane([_card()], no_decision=[{"ticker": "VET", "emailed": False, "line": "VET: nd."}],
                 cooled=[{"ticker": "VET", "reason": "a"}])
    g = _veto_grow(lane, "VET")
    del g["macro_blocked_picks"]                 # an always-present list: grow_vetoes reads None
    assert wl.grow_vetoes(g) is None
    assert V.view(g)["lines"] == ["VET: nd.", V.COOLED_PREFIX + "VET (a)."]


def test_the_cooled_names_share_one_compact_line():
    cooled = [{"ticker": "AAA", "reason": "its entry call is now watch."},
              {"ticker": "BBB", "reason": "price is below the zone"},
              {"ticker": "CCC", "reason": "   "}]
    out = V.view(_grow(_lane([_card("ZZZ")], cooled=cooled)))
    assert out["lines"] == [V.COOLED_PREFIX + "AAA (its entry call is now watch); "
                                              "BBB (price is below the zone); CCC."]


def test_line_order_is_banner_withdrawn_no_decision_cooled():
    lane = _lane([], state=wl.STATE_NOT_YET, banner="Not yet.",
                 withdrawn=[{"ticker": "W", "line": "W: w."}],
                 no_decision=[{"ticker": "N", "emailed": False, "line": "N: n."}],
                 cooled=[{"ticker": "C", "reason": "r"}])
    assert V.view(_grow(lane), releasable={"W"})["lines"] == [
        "📋 Not yet.", "W: w." + V.RELEASE_POINTER, "N: n.", V.COOLED_PREFIX + "C (r)."]


# ═════════════════ the no-size branches ═════════════════
def test_no_size_a_sizer_that_failed():
    c, _ = _one(_card(sizing=None, sizing_failed=True))
    assert c["no_size_reason"] == V.NOT_SIZED_FAILED and c["size_text"] is None and c["shares"] is None
    assert _one(_card(sizing=_sz(), sizing_failed=True))[0]["no_size_reason"] == V.NOT_SIZED_FAILED


def test_no_size_a_card_with_no_sizing_key_or_a_non_dict_sizing():
    bare = _card()
    del bare["sizing"]
    assert _one(bare)[0]["no_size_reason"] == V.NOT_SIZED_FAILED
    for bad in ("x", 5, [1]):
        c = _card()
        c["sizing"] = bad
        assert _one(c)[0]["no_size_reason"] == V.NOT_SIZED_FAILED
    c = _card()
    c["sizing"] = None
    assert _one(c)[0]["no_size_reason"] == V.NOT_SIZED_FAILED


def test_no_size_an_empty_sizing_is_no_usable_price():
    c = _card()
    c["sizing"] = {}
    assert _one(c)[0]["no_size_reason"] == V.NOT_SIZED_NO_PRICE


def test_no_size_the_budget_unknown_sweep_note_is_the_reason():
    sz = dbud.apply_to_sizing(_sz(), {"status": dbud.BUDGET_UNKNOWN, "reason": "the day budget couldn't "
                                                                              "check this Watchlist name"})
    c, _ = _one(_card(sizing=sz))
    assert c["shares"] is None and c["size_text"] is None
    assert c["no_size_reason"] == ("Size withheld — today's new-position budget couldn't be checked "
                                   "(the day budget couldn't check this Watchlist name).")


def test_no_size_an_exhausted_budget_never_reads_one_of_todays_picks():
    sz = dbud.apply_to_sizing(_sz(), {"status": dbud.BUDGET_EXHAUSTED})
    c, _ = _one(_card(sizing=sz))
    assert c["no_size_reason"].startswith("Not sized: today's new-position budget")
    assert "One of today's picks" not in c["no_size_reason"]
    assert c["no_size_reason"] == bv.card_note(sz, "lane")


def test_no_size_falls_back_to_the_unsized_reason_phrase():
    c, _ = _one(_card(sizing={"holding_unknown": True}))
    assert c["no_size_reason"] == "Not sized: holding couldn't be checked."
    c, _ = _one(_card(sizing={"stop_infeasible": True, "stop_at": 9.0}))
    assert c["no_size_reason"] == "Not sized: price is at or below the stop."


def test_no_size_generic_when_there_is_no_phrase_and_a_zero_reserved_size_is_not_a_reserved_note():
    assert _one(_card(sizing={"shares": 0}))[0]["no_size_reason"] == V.NOT_SIZED_GENERIC
    reserved0 = {"shares": 0, "budget_reserved": True}
    assert bv.card_note(reserved0, "lane") == hold_reasons.budget_note(hold_reasons.BUDGET_RESERVED)
    assert _one(_card(sizing=reserved0))[0]["no_size_reason"] == V.NOT_SIZED_GENERIC


@pytest.mark.parametrize("shares", [0, -3, None, float("nan"), float("inf"), "x", True])
def test_no_size_for_a_share_count_that_is_not_a_positive_number(shares):
    c, _ = _one(_card(sizing={"shares": shares, "stop": 9.0}))
    assert c["size_text"] is None and c["shares"] is None and c["no_size_reason"]


def test_a_card_that_is_not_an_enter_now_call_reads_the_lane_as_unread():
    for action in ("WAIT", "ENTRY_HELD", None):
        bad = _card("BBB")
        if action is None:
            del bad["action"]
        else:
            bad["action"] = action
        assert V.view(_grow(_lane([_card("AAA"), bad]))) == UNREAD, action


def test_two_cards_for_one_ticker_read_the_lane_as_unread():
    assert V.view(_grow(_lane([_card("AAA"), _card(" aaa ")]))) == UNREAD


def test_the_card_shape_check_does_not_replace_a_day_state_line():
    bad = _card("BBB", action="WAIT")
    assert V.view(_grow(_lane([bad]), tone="bear"))["lines"] == [V.HELD_LINE]
    assert V.view(_grow(_lane([bad], state=wl.STATE_CLOSED, banner="Closed.")))["lines"] == [
        "📋 Closed."]


# ═════════════════ the hold wordings (never "One of today's picks") ═════════════════
def _held_sizing(entry):
    return dbud.apply_to_sizing(_sz(shares=24, tc=240.0), {"status": dbud.BUDGET_EXHAUSTED, **entry})


def test_called_with_an_exhausted_card_reads_the_net_capital_reason():
    sz = _held_sizing({})
    for called in (False, True):
        c, _ = _one(_card(sizing=sz), called=called)
        assert c["no_size_reason"] == bv.card_note(sz, "lane", called)
        assert "One of today's picks" not in c["no_size_reason"]
    c, _ = _one(_card(sizing=sz), called=True)
    assert c["no_size_reason"] == ("Not sized: net capital is at or below zero, so there is no "
                                   "new-position budget today.")


def test_a_leverage_held_card_reads_the_leverage_hold_text():
    sz = _held_sizing({"called_by": "leverage", "reason": "Account leverage is 2.3x, over your limit",
                       "leverage_max": 2.25})
    assert sz["budget_leverage_held"] is True
    c, _ = _one(_card(sizing=sz))
    expected = bv.card_note(sz, "lane")
    assert c["no_size_reason"] == expected == hold_reasons.budget_note(
        hold_reasons.BUDGET_LEVERAGE_HELD, {"why": "Account leverage is 2.3x, over your limit",
                                            "kind": "limit", "limit": 2.25})
    assert expected.startswith("Not buying today:") and "One of today's picks" not in expected


@pytest.mark.parametrize("by, kind", [(dbud.EXHAUSTED_BY_SECTOR, "sector"), (dbud.EXHAUSTED_BY_GROUP, "group")])
def test_a_room_held_card_reads_the_room_hold_text(by, kind):
    sz = _held_sizing({"exhausted_by": by, "room_label": "Technology", "room_cap": 35.0,
                       "room_at_cap": True})
    assert sz["budget_room_held"] is True and sz["budget_room_kind"] == kind
    c, _ = _one(_card(sizing=sz), called=True)
    expected = bv.card_note(sz, "lane", True)
    assert c["no_size_reason"] == expected and expected.startswith("Not buying today:")
    assert "One of today's picks" not in expected and "budget" not in expected.split(":")[0]


# ═════════════════ the sized text ═════════════════
def test_sized_text_the_full_format():
    # PickZoneGuardEmailOnly follow-on (Q6): the lane card states pick_order's one buy line
    c, _ = _one(_card())
    assert c["size_text"] == ("Buy today: ≈6 shares between $10.00 and $10.50 (≈$63, 1.2% of book)"
                              " · stop $9.20")
    assert c["shares"] == 6 and c["no_size_reason"] is None and c["notes"] == []


def test_sized_text_is_dated_when_the_caller_passes_the_day():
    from datetime import date
    c, _ = _one(_card(), day=date(2026, 12, 28))
    assert c["size_text"].startswith("Buy today (Mon 12-28): ≈6 shares between $10.00 and $10.50")
    c, _ = _one(_card(), day=None)
    assert c["size_text"].startswith("Buy today: ≈6 shares")


def test_sized_text_one_share_is_singular():
    c, _ = _one(_card(sizing=_sz(shares=1, tc=10.4)))
    assert c["size_text"].startswith("Buy today: ≈1 share between ") and c["shares"] == 1


def test_sized_text_a_whole_float_share_count_is_an_int():
    c, _ = _one(_card(sizing=_sz(shares=6.0)))
    assert c["shares"] == 6 and isinstance(c["shares"], int)
    assert c["size_text"].startswith("Buy today: ≈6 shares")
    # position_sizing never makes a fraction; pick_order floors one to a whole share if it came
    c, _ = _one(_card(sizing=_sz(shares=2.5, tc=20.8)))
    assert c["size_text"].startswith("Buy today: ≈2 shares")


def test_sized_text_mask_hides_the_cost_but_not_the_prices_or_percentages():
    c, _ = _one(_card(), mask=True)
    assert c["size_text"] == ("Buy today: ≈6 shares between $10.00 and $10.50 (≈" + bv._MASK +
                              ", 1.2% of book) · stop $9.20")
    assert "$63" not in c["size_text"]


def test_sized_text_drops_the_parts_it_cannot_state():
    c, _ = _one(_card(sizing=_sz(stop=None)))
    assert c["size_text"] == "Buy today: ≈6 shares between $10.00 and $10.50 (≈$63, 1.2% of book)"
    c, _ = _one(_card(sizing=_sz(pct=None, stop_pct=None)))
    assert c["size_text"] == "Buy today: ≈6 shares between $10.00 and $10.50 (≈$63) · stop $9.20"


@pytest.mark.parametrize("mask", [False, True])
def test_sized_text_never_carries_a_tilde_because_home_renders_it_as_markdown(mask):
    # Opus review FIX-FIRST 2026-12-28: "~6 shares … (~$63" renders struck through in st.caption
    # (GFM single-tilde strikethrough; seen live 2026-10-31, docs/queue.md #31)
    c, _ = _one(_card(), mask=mask)
    assert c["size_text"] and "~" not in c["size_text"]


def test_no_order_line_means_no_band_and_no_size():
    # a sized card whose band or price pick_order cannot state reads as no size, never a band
    for sz in (_sz(lo=None, hi=None), _sz(lo=10.0, hi=None), _sz(tc=None), _sz(tc=float("nan")),
               _sz(tc=120.0)):                                   # price 20 outside [10, 10.5]
        c, _ = _one(_card(sizing=sz, entry_lo=11.0, entry_hi=11.5))
        assert c["size_text"] is None and c["shares"] is None, sz
        assert c["no_size_reason"] == V.NOT_SIZED_NO_PRICE and c["notes"] == [], sz


def test_the_card_s_own_entry_zone_is_not_a_band_source():
    c, _ = _one(_card(sizing=_sz(lo=None, hi=None), entry_lo=11.0, entry_hi=11.5))
    assert c["size_text"] is None
    assert c["entry_lo"] == 11.0 and c["entry_hi"] == 11.5     # the pass-through is the card's own


def test_the_card_view_passes_the_cards_own_fields_through():
    c, _ = _one(_card(rr=2.4, entry_lo=10.0, entry_hi=10.5))
    assert (c["score"], c["rr"], c["price"], c["stop"]) == (72.0, 2.4, 10.4, 9.2)
    assert (c["entry_lo"], c["entry_hi"], c["call"], c["tag"]) == (10.0, 10.5, "BUY", None)


# ═════════════════ notes ═════════════════
def test_a_reserved_note_is_dropped_on_an_emailed_card_but_kept_on_an_unemailed_one():
    sz = dbud.apply_to_sizing(_sz(), {"status": dbud.BUDGET_RESERVED, "shares": 6, "dollars": 63.0})
    assert sz.get("budget_reserved")
    em, _ = _one(_card(sizing=sz, emailed=True, tier=wl.TIER_LOCKED, tier_name="locked"))
    assert em["notes"] == [] and em["tag"] == V.EMAILED_TAG and em["size_text"]
    un, _ = _one(_card(sizing=sz))
    assert un["notes"] == [hold_reasons.budget_note(hold_reasons.BUDGET_RESERVED)]


def test_a_partial_cut_note_is_kept_even_on_an_emailed_card():
    sz = dbud.apply_to_sizing(_sz(shares=24, tc=240.0), {"status": dbud.BUDGET_PARTIAL, "shares": 10,
                                                          "dollars": 100.0})
    c, _ = _one(_card(sizing=sz, emailed=True, tier=wl.TIER_LOCKED))
    assert c["notes"] == ["Sized from what's left of today's budget — 10 of 24 shares."]
    assert c["shares"] == 10


def test_the_price_cross_check_note_rides_every_card_with_the_why_and_a_full_stop():
    unch = [{"check": "xcheck", "why": "the price couldn't be checked against a second source"},
            {"why": "  its beta read failed.  "}, {"why": ""}, {"why": None}, {"x": 1}, "junk"]
    c, _ = _one(_card(entry_unchecked=unch))
    assert c["notes"] == ["⚠️ the price couldn't be checked against a second source.",
                          "⚠️ its beta read failed."]
    # after the budget note, and on a card with no size too
    sz = dbud.apply_to_sizing(_sz(shares=24, tc=240.0), {"status": dbud.BUDGET_PARTIAL, "shares": 10,
                                                          "dollars": 100.0})
    c, _ = _one(_card(sizing=sz, entry_unchecked=unch[:1]))
    assert len(c["notes"]) == 2 and c["notes"][0].startswith("Sized from what's left")
    c, _ = _one(_card(sizing={}, entry_unchecked=unch[:1]))
    assert c["no_size_reason"] == V.NOT_SIZED_NO_PRICE and c["notes"] == [
        "⚠️ the price couldn't be checked against a second source."]


@pytest.mark.parametrize("bad", [None, "x", 5, {"why": "w"}])
def test_an_entry_unchecked_that_is_not_a_list_adds_nothing(bad):
    assert _one(_card(entry_unchecked=bad))[0]["notes"] == []


# ═════════════════ invariants over a spread of cards ═════════════════
def _spread():
    bare = _card("BARE")
    del bare["sizing"]
    return [
        _card("OK"), _card("OK2", sizing=_sz(shares=1)), bare, _card("EMPTY", sizing={}),
        _card("FAIL", sizing=None, sizing_failed=True), _card("ZERO", sizing={"shares": 0}),
        _card("EXH", sizing=dbud.apply_to_sizing(_sz(), {"status": dbud.BUDGET_EXHAUSTED})),
        _card("UNK", sizing=dbud.apply_to_sizing(_sz(), {"status": dbud.BUDGET_UNKNOWN, "reason": "r"})),
        _card("RES", sizing=dbud.apply_to_sizing(_sz(), {"status": dbud.BUDGET_RESERVED, "shares": 6,
                                                         "dollars": 63.0}), emailed=True),
        _card("PART", sizing=dbud.apply_to_sizing(_sz(shares=24, tc=240.0),
                                                  {"status": dbud.BUDGET_PARTIAL, "shares": 10,
                                                   "dollars": 100.0})),
        _card("INF", sizing={"stop_infeasible": True}),
    ]


@pytest.mark.parametrize("mask", [False, True])
def test_exactly_one_of_the_size_text_and_the_no_size_reason_is_set_for_every_card(mask):
    out = V.view(_grow(_lane(_spread())), mask=mask)
    assert len(out["cards"]) == len(_spread())
    for c in out["cards"]:
        assert (c["size_text"] is None) != (c["no_size_reason"] is None), c["ticker"]
        assert (c["shares"] is None) == (c["size_text"] is None), c["ticker"]
        assert c["call"] == "BUY"


def test_no_output_string_carries_markdown_bold_or_html():
    lane = _lane(_spread(), withdrawn=[{"ticker": "W", "line": "W: no longer a buy today (x)."}],
                 no_decision=[{"ticker": "N", "emailed": False, "line": "N: no decision today (y)."}],
                 cooled=[{"ticker": "C", "reason": "z"}])
    for kw in ({}, {"mask": True}):
        out = V.view(_grow(lane), **kw)
        for s in _strings(out):
            assert "**" not in s and "<" not in s, s
    for lane2, kw in ((_pre_open_lane(), {"phase": session_phase.PRE_OPEN, "allocs": _aloc({"A": 1}),
                                          "held": set(), "sold": set()}),
                      (_lane([], state=wl.STATE_HELD), {}), (_lane([], state=wl.STATE_CLOSED), {})):
        for s in _strings(V.view(_grow(lane2), **kw)):
            assert "**" not in s and "<" not in s, s


# ═════════════════ end to end through the real chain ═════════════════
PV = 100000.0


def _chain(cards, *, grow=None, allocs=None, record=None, held=(), sold=(), beat=D.BEAT, now=None,
           payload=None):
    """decide -> merge (the F-255 sizer) -> postpass (the day budget): the view's real input."""
    allocs = {} if allocs is None else allocs
    rec = record if record is not None else D._record(payload)
    lane = wl.decide(rec, D.DAY, now or D.NOW, beat, cards, D._grow() if grow is None else grow,
                     set(held), set(sold), allocs)
    merged = wl.merge(D._grow() if grow is None else grow, lane, lane_sizer(PV, PV))
    out = bv.postpass({"act_today": [], "review_list": [], "grow_today": merged}, B.INPUTS,
                      B.NO_TRADES, allocs, B.TODAY, B.NOW)
    return out["brief"]["grow_today"], allocs


def _real(tk, **kw):
    return D._card(tk, price=100.0, stop=94.0, entry_lo=98.0, entry_hi=101.0, **kw)


def test_end_to_end_a_sized_still_ready_card_reads_the_budgeted_size():
    g, _ = _chain({"NVDA": _real("NVDA")})
    out = V.view(g)
    assert out["state"] == "ok" and out["lines"] == []
    c = out["cards"][0]
    assert c["ticker"] == "NVDA" and c["tag"] is None and c["tier_name"] == "still_ready"
    assert c["shares"] == 40
    assert c["size_text"] == ("Buy today: ≈40 shares between $98.00 and $101.00 "
                              "(≈$4,000, 4.0% of book) · stop $94.00")
    assert c["notes"] == ["Sized from what's left of today's budget — 40 of 150 shares."]


def test_end_to_end_an_emailed_locked_card_keeps_its_size_with_the_tag_and_no_reserved_note():
    allocs = {"NVDA": D._alloc(shares=5.0, dollars=500.0)}
    g, _ = _chain({"NVDA": _real("NVDA")}, allocs=allocs)
    out = V.view(g, allocs=allocs, held=set(), sold=set())
    c = out["cards"][0]
    assert c["emailed"] is True and c["tag"] == V.EMAILED_TAG and c["tier_name"] == "locked"
    assert c["shares"] == 5 and c["size_text"].startswith("Buy today: ≈5 shares") and c["notes"] == []


def test_end_to_end_two_cards_one_without_a_price_each_state_a_size_or_the_reason():
    g, _ = _chain({"NVDA": _real("NVDA"), "AMD": D._card("AMD", score=60.0)},
                  payload=D._payload(ready=("NVDA", "AMD")))
    out = V.view(g)
    by = {c["ticker"]: c for c in out["cards"]}
    assert by["NVDA"]["size_text"] and by["AMD"]["no_size_reason"] == V.NOT_SIZED_NO_PRICE


def test_end_to_end_an_emailed_veto_is_withdrawn_with_the_pointer_and_an_unemailed_one_is_silent():
    grow = D._grow()
    grow["news_skipped"] = [{"ticker": "NVDA"}, {"ticker": "AMD"}]
    allocs = {"NVDA": D._alloc(shares=5.0, dollars=500.0)}
    g, _ = _chain({"NVDA": _real("NVDA"), "AMD": _real("AMD")}, grow=grow, allocs=allocs,
                  payload=D._payload(ready=("NVDA", "AMD")))
    out = V.view(g, releasable={"NVDA"})
    assert out["cards"] == []
    assert out["lines"] == [
        V.NO_BUY_LINE,
        "NVDA: no longer a buy today (🏠 Grow Today holds it above). Its 5 sh stay held." +
        V.RELEASE_POINTER]


def test_end_to_end_a_cooled_name_and_a_no_decision_name_are_worded_from_the_lane():
    cards = {"NVDA": _real("NVDA"),
             "AMD": D._card("AMD", action="WAIT", hold_reason="price is below the entry zone."),
             "TSLA": D._card("TSLA", action="NEAR_ENTRY", suppression_kind="fit_unknown",
                             hold_reason="the portfolio fit couldn't be read")}
    g, _ = _chain(cards, payload=D._payload(ready=("NVDA", "AMD", "TSLA", "MSFT")))
    out = V.view(g)
    assert [c["ticker"] for c in out["cards"]] == ["NVDA"]
    assert out["lines"] == [
        "MSFT: no decision today (no Watchlist card could be built for it today).",
        "TSLA: no decision today (the portfolio fit couldn't be read).",
        V.COOLED_PREFIX + "AMD (price is below the entry zone)."]


def test_end_to_end_an_unread_lane_reads_its_banner_and_the_emailed_card_stays():
    allocs = {"NVDA": D._alloc(shares=5.0, dollars=500.0)}
    g, _ = _chain({"NVDA": _real("NVDA")}, allocs=allocs, record=wl.read_run(None, D.DAY),
                  beat={"last_run_at": "2026-12-23T09:46:00-05:00"})
    out = V.view(g, allocs=allocs, held=set(), sold=set())
    assert out["state"] == "unread"
    assert out["lines"] == ["📋 No decision on Watchlist buys: today's Watchlist check couldn't be "
                            "loaded (the database is offline). Names already emailed with a size keep it."]
    assert [c["ticker"] for c in out["cards"]] == ["NVDA"] and out["cards"][0]["shares"] == 5


def test_end_to_end_a_held_day_and_pre_open_say_their_lines_with_the_emailed_clause():
    allocs = {"NVDA": D._alloc(shares=5.0, dollars=500.0)}
    clause = (" NVDA was emailed with a size this morning: its room stays held in today's budget.")
    held_g, _ = _chain({"NVDA": _real("NVDA")}, grow=D._grow(tone="bear"), allocs=allocs)
    assert V.view(held_g, allocs=allocs, held=set(), sold=set())["lines"] == [V.HELD_LINE + clause]
    pre = D._et(D.DAY, 8, 0)
    pre_g, _ = _chain({"NVDA": _real("NVDA")}, allocs=allocs, now=pre)
    assert V.view(pre_g, phase=session_phase.PRE_OPEN, allocs=allocs, held=set(),
                  sold=set())["lines"] == [V.PRE_OPEN_LINE + clause]


@pytest.mark.parametrize("perm", list(itertools.permutations(range(3))))
def test_the_card_order_is_the_lanes_whatever_the_input_order(perm):
    cards = [_card("AAA"), _card("BBB"), _card("CCC")]
    out = V.view(_grow(_lane([cards[i] for i in perm])))
    assert [c["ticker"] for c in out["cards"]] == [cards[i]["ticker"] for i in perm]


def test_both_the_watchlist_email_card_and_the_lane_size_text_call_the_one_helper():
    import ast
    import inspect
    import textwrap
    from stock_analyzer import notify
    for fn in (V._size_text, notify._watchlist_card_html):
        tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
        calls = [n.func.attr for n in ast.walk(tree)
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                 and isinstance(n.func.value, ast.Name) and n.func.value.id == "pick_order"]
        assert "order_text" in calls and "order_line" in calls, fn.__name__

"""D1 C5 (spec c:/tmp/planner_1229/d1_c5_build_spec.md §2, §12 items 8-9): `email_held_list`, the wording and
order of the morning email's held 📋 list. Pure; the lines of the card items come from the REAL held cards
(`watchlist_card_call.decide`), the Grow items from `watchlist_lane` / the Grow dict shapes.
"""
import copy
import inspect

import pytest

from stock_analyzer import email_held_list as H
from stock_analyzer import grow_veto_kind as GVK
from stock_analyzer import watchlist_card_call as C
from stock_analyzer import watchlist_lane as WL
from tests.test_watchlist_card_call_held import ABSTAIN, FIRM, _g42, _stretch_g42

pytestmark = pytest.mark.fast


def _card(tk, base, score=70.0):
    c = copy.deepcopy(base())
    c["ticker"] = tk
    c["score"] = score
    return c


def _grow(**lists):
    """A Grow dict `email_gate` reads as "ok": every always-present VETO / PACING list, plus `lists`."""
    g = {k: [] for k in WL._ALWAYS_KEYS}
    g.update(lists)
    return g


def _gate(grow):
    return WL.email_gate(grow)


# ═════════════ 8. grow_held ═════════════
def test_the_word_table_keys_equal_the_veto_keys_exactly():
    """The table is `grow_veto_kind`'s (D1 C5 fix B1): the same one the 📋 Watchlist page reads."""
    assert set(GVK.VETO_WORDS) == set(WL.VETO_KEYS)
    for key, (kind, fallback) in GVK.VETO_WORDS.items():
        assert kind in (C.KIND_NOT_TODAY, C.KIND_NO_DECISION) and fallback.strip(), key


def test_every_veto_key_is_worded_in_both_kinds_of_line():
    for key, (kind, fallback) in GVK.VETO_WORDS.items():
        grow = _grow(**{key: [{"ticker": "AAA", "reason": "<R>."}]})
        (row,) = H.grow_held(["AAA"], _gate(grow), grow)
        assert row["kind"] == kind and row["source"] == "grow", key
        lead = H.GROW_HELD_LEAD if kind == C.KIND_NOT_TODAY else H.GROW_NODEC_LEAD
        # a firm hold may state the item's own reason; a "no decision" always states the shared phrase
        # (Opus confirming round 2026-12-30 finding 1: an own reason can carry a second call)
        assert row["line"] == (f"{lead}: <R>." if kind == C.KIND_NOT_TODAY else f"{lead}: {fallback}."), key
        # no own reason: the table's fallback
        grow = _grow(**{key: [{"ticker": "AAA"}]})
        (row,) = H.grow_held(["AAA"], _gate(grow), grow)
        assert row["line"] == f"{lead}: {fallback}.", key


def test_a_group_item_whose_own_check_is_a_group_abstention_is_no_decision():
    grow = _grow(group_held_picks=[{"ticker": "AAA", "check": "group_unread", "reason": "r"},
                                   {"ticker": "BBB", "check": "group", "reason": "r"}])
    rows = {r["ticker"]: r for r in H.grow_held(["AAA", "BBB"], _gate(grow), grow)}
    assert rows["AAA"]["kind"] == C.KIND_NO_DECISION and rows["AAA"]["line"].startswith(H.GROW_NODEC_LEAD)
    assert rows["BBB"]["kind"] == C.KIND_NOT_TODAY and rows["BBB"]["line"].startswith(H.GROW_HELD_LEAD)


def test_the_first_veto_list_in_tuple_order_wins_for_a_name_in_two():
    grow = _grow(trend_held_picks=[{"ticker": "AAA", "reason": "late"}],
                 macro_blocked_picks=[{"ticker": "AAA", "reason": "early"}])
    (row,) = H.grow_held(["AAA"], _gate(grow), grow)
    assert row["line"] == f"{H.GROW_HELD_LEAD}: early."


def test_a_name_in_no_list_is_no_decision_with_the_unknown_line():
    grow = _grow()
    (row,) = H.grow_held(["AAA"], _gate(grow), grow)
    assert row["kind"] == C.KIND_NO_DECISION and row["line"] == H.GROW_UNKNOWN


def test_a_grow_day_hold_lists_each_name_with_the_gates_why():
    grow = _grow(entry_hold={"reason": "an entry check holds the day."})
    gate = _gate(grow)
    assert gate["state"] == "held"
    rows = H.grow_held([{"ticker": "aaa", "score": 71.0}, "BBB", {"ticker": "AAA"}], gate, grow)
    assert [r["ticker"] for r in rows] == ["AAA", "BBB"]           # de-duplicated, first kept
    assert all(r["kind"] == C.KIND_NOT_TODAY for r in rows)
    assert rows[0]["line"] == f"{H.GROW_HELD_LEAD}: an entry check holds the day." and rows[0]["score"] == 71.0


def test_an_unread_gate_lists_nothing():
    assert H.grow_held(["AAA"], {"state": "unread", "vetoes": None, "why": "x"}, None) == []
    assert H.grow_held(["AAA"], None, None) == []
    assert H.grow_held(["AAA"], {"state": "weird"}, _grow()) == []


def test_junk_never_raises_and_never_mutates():
    grow = _grow(macro_blocked_picks=[{"ticker": "AAA", "reason": 5}])
    before = copy.deepcopy(grow)
    for items in (None, 5, [None, 3, {"ticker": None}], ["AAA"]):
        H.grow_held(items, _gate(grow), grow)
    assert grow == before
    # a malformed veto item makes Grow's holds unreadable: the gate is "unread", nothing is listed here
    bad = _grow(macro_blocked_picks=[{"ticker": "AAA"}, 7])
    assert _gate(bad)["state"] == "unread" and H.grow_held(["AAA"], _gate(bad), bad) == []
    (row,) = H.grow_held(["AAA"], _gate(grow), grow)
    assert row["line"] == f"{H.GROW_HELD_LEAD}: a macro-event check holds it."   # reason 5 is ignored


# ═════════════ 9. listing ═════════════
def test_a_card_item_is_the_held_decision_with_the_pointer():
    card = _card("AAA", _g42)
    (it,) = H.listing([card], [], [], held_unread=False, called=False)
    d = C.decide(card)
    assert (it["source"], it["ticker"], it["tickers"]) == ("card", "AAA", ["AAA"])
    assert (it["kind"], it["badge"], it["tone"], it["line"]) == (d["kind"], d["badge"], d["tone"], d["line"])
    assert it["pointer"] == H.HELD_POINTER and it["score"] == 70.0


def test_order_is_kind_then_source_then_score_desc_none_last_then_ticker():
    cards = [_card("NDX", ABSTAIN["tone_unread"], 90.0),
             _card("LOW", FIRM["macro"], 60.0),
             _card("HIGH", FIRM["trend"], 80.0),
             _card("NOSC", FIRM["news"], None),
             _card("TIE2", FIRM["news"], 70.0), _card("TIE1", FIRM["news"], 70.0)]
    cards[3]["score"] = None
    grow = [{"ticker": "GRO", "score": 99.0, "kind": C.KIND_NOT_TODAY, "line": "Held by 🏠 Grow Today: x."},
            {"ticker": "GND", "score": 99.0, "kind": C.KIND_NO_DECISION, "line": "No decision by x."}]
    out = H.listing(cards, grow, ["UB1"], held_unread=False, called=False)
    assert [i["ticker"] for i in out] == ["HIGH", "TIE1", "TIE2", "LOW", "NOSC", "GRO", "NDX", "GND", "UB1"]
    assert out[-1]["source"] == "unbuilt"


def test_a_ticker_is_listed_once_across_sources_first_kept():
    card = _card("AAA", _g42)
    grow = [{"ticker": "AAA", "score": 1.0, "kind": C.KIND_NOT_TODAY, "line": "grow line"},
            {"ticker": "BBB", "score": 1.0, "kind": C.KIND_NOT_TODAY, "line": "grow line"}]
    out = H.listing([card, dict(card)], grow, ["AAA", "BBB", "CCC"], held_unread=False, called=False)
    assert [(i["source"], i["tickers"]) for i in out] == [("card", ["AAA"]), ("grow", ["BBB"]),
                                                          ("unbuilt", ["CCC"])]


def test_the_unbuilt_row_is_one_grouped_row_with_sorted_tickers_and_one_or_many_wording():
    (one,) = H.listing([], [], ["zzz"], held_unread=False, called=False)
    assert one["line"] == H.UNBUILT_ONE and one["pointer"] == H.UNBUILT_POINTER and one["tickers"] == ["ZZZ"]
    assert (one["kind"], one["tone"], one["badge"]) == (C.KIND_NO_DECISION, "grey", C.BADGE_NO_DECISION)
    (many,) = H.listing([], [], ["ZZZ", "aaa", "AAA", "", None], held_unread=False, called=False)
    assert many["tickers"] == ["AAA", "ZZZ"] and many["ticker"] is None
    assert many["line"] == H.UNBUILT_MANY and many["pointer"] == H.UNBUILT_POINTER_MANY


def test_the_unbuilt_pointer_never_says_re_checks_and_makes_no_next_scan_claim():
    """D1 C5 fix B2: Home gives an unbuilt name no size (no decision), so the pointer states that, with no
    "re-checks", no "all day" and no "next scan decides it" (EST has no 10:45 re-scan; EDT's rerun replaces
    the record)."""
    assert H.UNBUILT_POINTER == "🏠 Grow Today gives it no size until a scan loads its data."
    assert H.UNBUILT_POINTER_MANY == "🏠 Grow Today gives them no size until a scan loads their data."
    for t in (H.UNBUILT_POINTER, H.UNBUILT_POINTER_MANY):
        assert "re-check" not in t and "all day" not in t and "next scan" not in t
    # a card / grow row keeps the re-check pointer
    (card,) = H.listing([_card("AAA", _g42)], [], [], held_unread=False, called=False)
    assert card["pointer"] == H.HELD_POINTER


def test_the_unlisted_line_names_the_names_it_isnt_buying_and_where_each_call_is_stated():
    assert H.UNLISTED_LINE == ("No decision on the 📋 Watchlist names it isn't buying: they couldn't be "
                               "listed this run. 🏠 Grow Today states each one's call when you open it.")


def test_a_buy_card_in_the_held_cards_never_fails_the_whole_list():
    """N6: `listing` filters with `is_held_card` itself, so a KIND_BUY card is skipped, not a KeyError."""
    buy = {"ticker": "BUY", "action": "ENTER_NOW", "score": 80.0}
    out = H.listing([buy, _card("AAA", _g42)], [], [], held_unread=False, called=False)
    assert [i["ticker"] for i in out] == ["AAA"] and all(i["source"] == "card" for i in out)


def test_held_unread_replaces_the_card_items_only():
    card = _card("AAA", _g42)
    grow = [{"ticker": "GRO", "score": None, "kind": C.KIND_NOT_TODAY, "line": "grow line"}]
    out = H.listing([card], grow, ["UB"], held_unread=True, called=False)
    assert [i["source"] for i in out] == ["grow", "unbuilt", "unlisted"]
    un = out[-1]
    assert un["line"] == H.UNLISTED_LINE and un["pointer"] is None and un["tickers"] == []
    assert un["kind"] == C.KIND_NO_DECISION
    # and nothing at all: still the one row (never a silent [])
    assert [i["source"] for i in H.listing([], [], [], held_unread=True, called=False)] == ["unlisted"]


def test_nothing_held_is_an_empty_list():
    assert H.listing([], [], [], held_unread=False, called=False) == []
    assert H.listing(None, None, None, held_unread=False, called=False) == []


def test_junk_input_never_raises_and_a_failure_is_the_unlisted_row_never_empty():
    out = H.listing([None, 5, {"ticker": ""}, {"action": "ENTRY_HELD"}, {"ticker": "X", "action": "ENTRY_HELD"}],
                    [None, {"ticker": "G", "kind": "bogus"}], 5, held_unread=False, called="x")
    assert [i["source"] for i in out] == ["card"]       # the card with a ticker; a bogus grow kind is dropped
    # the card item with no usable decision is still not a buy
    assert out[0]["kind"] != C.KIND_BUY

    class Bomb(dict):
        def get(self, *a, **k):
            raise RuntimeError("boom")
    out = H.listing([Bomb(ticker="X")], [], [], held_unread=False, called=False)
    assert [i["source"] for i in out] == ["unlisted"]


def test_listing_never_mutates_its_inputs():
    cards = [_card("AAA", _stretch_g42), _card("BBB", FIRM["macro"])]
    grow = [{"ticker": "GRO", "score": 5.0, "kind": C.KIND_NOT_TODAY, "line": "l"}]
    before = (copy.deepcopy(cards), copy.deepcopy(grow))
    H.listing(cards, grow, ["Z"], held_unread=False, called=True)
    assert (cards, grow) == before


def test_names_and_the_log_line():
    cards = [_card("AAA", _g42), _card("BBB", ABSTAIN["tone_unread"])]
    out = H.listing(cards, [], ["Y", "X"], held_unread=False, called=False)
    assert H.names(out) == ["AAA", "BBB", "X", "Y"]
    assert H.summary_line(out) == ("morning email: listed 4 📋 name(s) not bought today "
                                   "(AAA not_today, BBB no_decision, X no_decision, Y no_decision)")
    assert H.summary_line([]) is None and H.summary_line(None) is None
    assert H.summary_line(H.listing([], [], [], held_unread=True, called=False)) is None
    assert H.names(None) == []


def test_the_module_is_pure():
    src = inspect.getsource(H)
    for banned in ("import streamlit", "datetime", "import os", "open(", "requests", "import db",
                   "now_et", "time.time"):
        assert banned not in src, banned


def test_the_module_is_a_gate_file_member():
    import sys
    sys.path.insert(0, ".claude/hooks")
    import pre_tool_checks as p
    assert "stock_analyzer/email_held_list.py" in p._GATE_FILES

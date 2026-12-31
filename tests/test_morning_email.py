"""BuyWindowSplit 1c (one morning email), C2: the pure decisions of the one 09:45 email --
subject, inbox preview, the Still Ready line, the Watchlist-unchecked box, the
new-since tag and the dedup fingerprint (`stock_analyzer/morning_email.py`).

Each rule is pinned at its boundary (4 vs 5 subject names, 2 vs 3 new names, 8 vs 9 Still
Ready names, the 140-character preview cap) and the pick-only fingerprint is pinned
byte-identical to the hash `cron_runner._daily_action_fingerprint` produced before 1c, so
a deploy day cannot re-send an email the owner already got.
"""
import copy
import hashlib
import json

import pytest

from stock_analyzer import morning_email as me

pytestmark = pytest.mark.fast


# ── buy_names ────────────────────────────────────────────────────────────────

def test_buy_names_pick_first_then_entries_in_order_upper_cased_and_deduped():
    pick = {"ticker": "lin"}
    entries = [{"ticker": "hubb"}, {"ticker": "LIN"}, {"ticker": "rok"}, {"ticker": "HUBB"}]
    assert me.buy_names(pick, entries) == ["LIN", "HUBB", "ROK"]


def test_buy_names_without_a_pick_is_just_the_entries():
    assert me.buy_names(None, [{"ticker": "rok"}, {"ticker": "hubb"}]) == ["ROK", "HUBB"]


def test_buy_names_skips_blank_tickers_and_never_mutates_its_input():
    entries = [{"ticker": ""}, {"ticker": None}, {"ticker": " etn "}, {}]
    before = copy.deepcopy(entries)
    assert me.buy_names(None, entries) == ["ETN"]
    assert entries == before
    assert me.buy_names(None, []) == []


# ── subject ──────────────────────────────────────────────────────────────────

def _subj(sells=(), buys=("LIN",), *, sizes=True, unchecked=False, new=()):
    return me.subject(list(sells), list(buys), sizes_shown=sizes,
                      watchlist_unchecked=unchecked, new_names=list(new))


def test_subject_buy_only():
    assert _subj() == "DRISHTA · Buy LIN"


def test_subject_uses_the_verb_sell_never_exit():
    s = _subj(["KO"], ["HUBB", "ROK"])
    assert s == "DRISHTA · Sell KO · Buy HUBB, ROK"
    assert "Exit" not in s


def test_subject_groups_consecutive_names_with_the_same_verb():
    assert _subj(["KO", "DELL"], ["LIN", "HUBB"]) == "DRISHTA · Sell KO, DELL · Buy LIN, HUBB"


def test_subject_four_names_has_no_more_marker():
    s = _subj(["KO", "DELL"], ["LIN", "HUBB"])
    assert "more" not in s


def test_subject_five_names_shows_four_then_plus_one_more():
    s = _subj(["KO", "DELL"], ["LIN", "HUBB", "ROK"], sizes=False)
    assert s == "DRISHTA · Sell KO, DELL · Buy LIN, HUBB +1 more · no sizes"


def test_subject_cap_cuts_into_the_exit_group_when_exits_alone_exceed_four():
    s = _subj(["A", "B", "C", "D", "E"], ["LIN"])
    assert s == "DRISHTA · Sell A, B, C, D +2 more"


def test_subject_suffix_order_no_sizes_then_unchecked_then_new():
    s = _subj([], ["LIN", "ROK"], sizes=False, unchecked=True, new=["ROK"])
    assert s == "DRISHTA · Buy LIN, ROK · no sizes · Watchlist not checked · new: ROK"


def test_subject_sizes_shown_has_no_no_sizes_suffix_and_unchecked_false_no_watchlist_suffix():
    s = _subj(sizes=True, unchecked=False)
    assert "no sizes" not in s and "Watchlist" not in s


def test_subject_new_names_two_are_listed_three_get_a_plus_count():
    assert _subj(buys=["A", "B", "C"], new=["A", "B"]).endswith(" · new: A, B")
    three = _subj(buys=["A", "B", "C"], new=["A", "B", "C"])
    assert three.endswith(" · new: A, B +1")
    assert _subj(buys=["A"], new=[]).count("new:") == 0


def test_subject_is_none_without_a_buy():
    assert me.subject(["KO"], [], sizes_shown=True, watchlist_unchecked=False,
                      new_names=[]) is None


def test_subject_never_mutates_its_inputs():
    sells, buys, new = ["KO"], ["LIN", "ROK"], ["ROK"]
    snap = (list(sells), list(buys), list(new))
    me.subject(sells, buys, sizes_shown=False, watchlist_unchecked=True, new_names=new)
    assert (sells, buys, new) == snap


# ── preview ──────────────────────────────────────────────────────────────────

def _prev(sells=(), buys=(), *, unchecked=False, at=None, new=()):
    return me.preview(list(sells), list(buys), watchlist_unchecked=unchecked,
                      new_since_at=at, new_names=list(new))


def test_preview_sized_buy_reads_shares_and_dollars():
    assert _prev(buys=[("LIN", 9, 1593.0)]) == "LIN 9 sh (~$1,593)"


def test_preview_shares_without_dollars_and_no_size():
    assert _prev(buys=[("LIN", 9, None)]) == "LIN 9 sh"
    assert _prev(buys=[("LIN", None, None)]) == "LIN (no size)"
    assert _prev(buys=[("LIN", 0, 100.0)]) == "LIN (no size)"


def test_preview_part_order_unchecked_new_sell_then_buys():
    p = _prev(["KO", "DELL"], [("HUBB", 4, 1560.0)], unchecked=True, at="9:45 AM",
              new=["ROK"])
    assert p == ("Watchlist not checked this run · New since 9:45 AM: ROK · "
                 "Sell KO, DELL first · HUBB 4 sh (~$1,560)")


def test_preview_new_part_needs_both_names_and_a_time():
    assert "New since" not in _prev(buys=[("A", 1, 10.0)], at="9:45 AM", new=[])
    assert "New since" not in _prev(buys=[("A", 1, 10.0)], at=None, new=["A"])


def test_preview_four_buys_have_no_more_five_add_plus_one_more():
    four = [(c, 1, 10.0) for c in "ABCD"]
    assert "more" not in _prev(buys=four)
    five = four + [("E", 1, 10.0)]
    assert _prev(buys=five).endswith(" · +1 more")
    assert "E 1 sh" not in _prev(buys=five)


def test_preview_cap_is_140_characters_and_a_cut_ends_with_an_ellipsis():
    def total(n):
        return len(_prev(["K" * n], [("LIN", 9, 1593.0)]))
    n140 = next(n for n in range(1, 200) if total(n) == 140)   # uncut length is exactly 140
    p140 = _prev(["K" * n140], [("LIN", 9, 1593.0)])
    assert len(p140) == 140 and not p140.endswith("…")
    p141 = _prev(["K" * (n140 + 1)], [("LIN", 9, 1593.0)])       # uncut would be 141
    assert len(p141) == 140 and p141.endswith("…")
    assert p141[:-1] == ("Sell " + "K" * (n140 + 1) + " first · LIN 9 sh (~$1,593)")[:139]


def test_preview_empty_inputs_is_an_empty_string():
    assert _prev() == ""


# ── still_ready_line ─────────────────────────────────────────────────────────

# C5c (Q-D): one call by unique-name count, verbatim from the owner (2026-12-24)
_TAIL = ". Each is a buy; no size in this email: 🏠 Grow Today states its size, or why it has none."
_TAIL_ONE = ". A buy; no size in this email: 🏠 Grow Today states its size, or why it has none."


def test_still_ready_line_names_only_with_the_pointer():
    assert me.still_ready_line([{"ticker": "ETN"}, {"ticker": "MU"}]) == (
        "Still Ready since yesterday: ETN, MU" + _TAIL)


def test_still_ready_line_eight_names_no_more_nine_add_plus_one():
    eight = [{"ticker": f"T{i}"} for i in range(8)]
    line8 = me.still_ready_line(eight)
    assert line8 == ("Still Ready since yesterday: "
                     + ", ".join(f"T{i}" for i in range(8)) + _TAIL)
    nine = eight + [{"ticker": "T8"}]
    line9 = me.still_ready_line(nine)
    assert ", +1 more" + _TAIL in line9 and "T8" not in line9


def test_still_ready_line_empty_and_none_are_both_none():
    assert me.still_ready_line([]) is None
    assert me.still_ready_line(None) is None


def test_still_ready_line_accepts_bare_ticker_strings_and_skips_blanks():
    assert me.still_ready_line(["etn", "", None]) == (
        "Still Ready since yesterday: ETN" + _TAIL_ONE)
    assert me.still_ready_line([{"ticker": ""}]) is None


# ── unchecked_box ────────────────────────────────────────────────────────────

_TITLE = "📋 Watchlist names couldn't be checked this run"


def test_unchecked_box_crashed_and_db_unavailable_share_the_failed_wording():
    body = ("The Watchlist check failed this run, so this email may be missing a Ready "
            "to Enter name. 🏠 Grow Today states today's call on each Ready Watchlist name, or that it can't decide, when you open it.")
    assert me.unchecked_box("crashed") == (_TITLE, body)
    assert me.unchecked_box("db_unavailable") == (_TITLE, body)


def test_unchecked_box_transitions_unchecked_wording():
    assert me.unchecked_box("transitions_unchecked") == (_TITLE, (
        "A check the Watchlist needs (yesterday's Ready list, today's sell calls or "
        "today's trades) couldn't be read, so no Watchlist name is listed this run. "
        "🏠 Grow Today states today's call on each Ready Watchlist name, or that it can't decide, when you open it."))


@pytest.mark.parametrize("state", ["ok", None, "", "weird"])
def test_unchecked_box_is_none_for_ok_none_and_unknown_states(state):
    assert me.unchecked_box(state) is None


# ── watchlist_state ──────────────────────────────────────────────────────────

def test_watchlist_state_matrix():
    ok = {"entries": [], "still_ready": [], "reason": None}
    assert me.watchlist_state(ok, False) == "ok"
    assert me.watchlist_state(ok, True) == "crashed"                    # crashed wins
    assert me.watchlist_state({"reason": "db_unavailable"}, False) == "db_unavailable"
    assert me.watchlist_state({"reason": "db_unavailable", "still_ready": None}, False) == "db_unavailable"
    assert me.watchlist_state(None, False) == "crashed"                 # the compute raised
    assert me.watchlist_state({"entries": [], "still_ready": None, "reason": None},
                              False) == "transitions_unchecked"
    assert me.watchlist_state({"entries": [], "reason": None}, False) == "transitions_unchecked"


def test_watchlist_state_a_populated_still_ready_is_ok():
    assert me.watchlist_state({"still_ready": [{"ticker": "A"}], "reason": None},
                              False) == "ok"


# ── new_since / encode_sent ──────────────────────────────────────────────────

TODAY = "2027-03-16"


def _sent(names, at="9:45 AM", date=TODAY, v=1):
    return {"last_emailed_date": date,
            "last_fingerprint": json.dumps({"v": v, "names": names, "at": at})}


def test_encode_sent_is_sorted_deduped_json_with_version_one():
    raw = me.encode_sent(["ROK", "HUBB", "ROK"], "9:45 AM")
    assert json.loads(raw) == {"v": 1, "names": ["HUBB", "ROK"], "at": "9:45 AM"}
    assert raw == json.dumps({"v": 1, "names": ["HUBB", "ROK"], "at": "9:45 AM"},
                             sort_keys=True)


def test_new_since_returns_the_time_and_the_new_names_in_buy_order():
    assert me.new_since(_sent(["HUBB"]), TODAY, ["ROK", "HUBB", "ETN"]) == (
        "9:45 AM", ["ROK", "ETN"])


def test_new_since_round_trips_with_encode_sent():
    st = {"last_emailed_date": TODAY,
          "last_fingerprint": me.encode_sent(["LIN", "HUBB"], "9:45 AM")}
    assert me.new_since(st, TODAY, ["LIN", "HUBB", "ROK"]) == ("9:45 AM", ["ROK"])


def test_new_since_a_pick_change_gets_the_new_pick_tagged():
    assert me.new_since(_sent(["LIN", "HUBB"]), TODAY, ["ADP", "HUBB"]) == (
        "9:45 AM", ["ADP"])


def test_new_since_other_day_is_ignored_even_with_a_matching_shape():
    assert me.new_since(_sent(["HUBB"], date="2027-03-12"), TODAY, ["ROK"]) == (None, [])


def test_new_since_nothing_new_is_none():
    assert me.new_since(_sent(["HUBB", "ROK"]), TODAY, ["ROK", "HUBB"]) == (None, [])


def test_new_since_wrong_version_malformed_and_missing_are_all_quiet():
    assert me.new_since(_sent(["HUBB"], v=2), TODAY, ["ROK"]) == (None, [])
    assert me.new_since({"last_emailed_date": TODAY, "last_fingerprint": "{not json"},
                        TODAY, ["ROK"]) == (None, [])
    assert me.new_since({"last_emailed_date": TODAY, "last_fingerprint": "abc123def456"},
                        TODAY, ["ROK"]) == (None, [])        # an old-style hash
    assert me.new_since({"last_emailed_date": TODAY, "last_fingerprint": None},
                        TODAY, ["ROK"]) == (None, [])
    assert me.new_since(None, TODAY, ["ROK"]) == (None, [])
    assert me.new_since("junk", TODAY, ["ROK"]) == (None, [])
    assert me.new_since({}, TODAY, ["ROK"]) == (None, [])


def test_new_since_bad_shapes_inside_the_json_are_quiet():
    for fp in (json.dumps({"v": 1, "names": "HUBB", "at": "9:45 AM"}),
               json.dumps({"v": 1, "names": [1, 2], "at": "9:45 AM"}),
               json.dumps({"v": 1, "names": ["HUBB"]}),
               json.dumps({"v": 1, "names": ["HUBB"], "at": 945}),
               json.dumps(["HUBB"]), json.dumps(None)):
        st = {"last_emailed_date": TODAY, "last_fingerprint": fp}
        assert me.new_since(st, TODAY, ["ROK"]) == (None, []), fp


def test_new_since_compares_names_case_insensitively():
    assert me.new_since(_sent(["hubb"]), TODAY, ["HUBB", "ROK"]) == ("9:45 AM", ["ROK"])


def test_new_since_with_no_buy_names_is_quiet():
    assert me.new_since(_sent(["HUBB"]), TODAY, []) == (None, [])


def test_new_since_does_not_mutate_its_inputs():
    st, names = _sent(["HUBB"]), ["ROK"]
    snap = (copy.deepcopy(st), list(names))
    me.new_since(st, TODAY, names)
    assert (st, names) == snap


# ── fingerprint ──────────────────────────────────────────────────────────────

_PICK = {"ticker": "lin", "composite_score": 78.04}
_EXITS = [{"ticker": "KO", "signal_type": "STOP BREACHED"},
          {"ticker": "dell", "signal_type": "TRIM"}]


def test_a_pick_only_fingerprint_is_byte_identical_to_the_pre_1c_hash():
    """Hashes produced by `cron_runner._daily_action_fingerprint` at b335e2e0 (before
    1c). A deploy day must not re-send an email the owner already got."""
    assert me.fingerprint(_PICK, _EXITS, False, []) == "b5be595e8f6fd0d9"
    assert me.fingerprint(_PICK, [], True, []) == "f8cf1b96e3f637f3"
    assert me.fingerprint({"ticker": "aaa", "composite_score": None}, [], False, []) == (
        "2875f945f67659d1")


def test_fingerprint_key_formula_pinned():
    key = "LIN:78.0|OK|" + "|".join(sorted(["KO:STOP BREACHED", "DELL:TRIM"]))
    assert me.fingerprint(_PICK, _EXITS, False, []) == hashlib.sha1(
        key.encode("utf-8")).hexdigest()[:16]


def test_fingerprint_without_a_pick_uses_none_zero():
    key = "none:0.0|OK|"
    assert me.fingerprint(None, [], False, []) == hashlib.sha1(
        key.encode("utf-8")).hexdigest()[:16]


def test_fingerprint_new_ready_names_append_a_wl_part():
    key = "LIN:78.0|OK||WL:HUBB,ROK"
    assert me.fingerprint(_PICK, [], False, ["HUBB", "ROK"]) == hashlib.sha1(
        key.encode("utf-8")).hexdigest()[:16]
    assert me.fingerprint(_PICK, [], False, ["HUBB"]) != me.fingerprint(_PICK, [], False, [])
    assert me.fingerprint(_PICK, [], False, ["HUBB"]) != me.fingerprint(
        _PICK, [], False, ["HUBB", "ROK"])


def test_fingerprint_a_watchlist_only_day_differs_from_a_pick_day():
    assert me.fingerprint(None, [], False, ["ROK"]) != me.fingerprint(_PICK, [], False, ["ROK"])


def test_fingerprint_exit_state_and_exit_set_still_re_fire():
    base = me.fingerprint(_PICK, [], False, [])
    assert me.fingerprint(_PICK, [], True, []) != base
    assert me.fingerprint(_PICK, _EXITS, False, []) != base
    assert me.fingerprint(dict(_PICK, ticker="adp"), [], False, []) != base
    assert me.fingerprint(dict(_PICK, composite_score=79.0), [], False, []) != base


def test_fingerprint_does_not_mutate_its_inputs():
    pick, exits = copy.deepcopy(_PICK), copy.deepcopy(_EXITS)
    ready = ["HUBB"]
    me.fingerprint(pick, exits, False, ready)
    assert (pick, exits, ready) == (_PICK, _EXITS, ["HUBB"])


def test_watchlist_state_still_ready_none_with_entries_is_ok_not_unchecked():
    """Confirming review 2026-12-05: a still_ready that failed to build on its own (the
    engine wraps it) leaves the newly Ready cards in place -- the state stays 'ok' (no Still
    Ready line), never a box saying "no Watchlist name is listed" above the cards."""
    wl = {"entries": [{"ticker": "HUBB"}], "still_ready": None, "reason": None}
    assert me.watchlist_state(wl, False) == "ok"
    assert me.watchlist_state(dict(wl, entries=[]), False) == "transitions_unchecked"
    assert me.watchlist_state(dict(wl, entries=None), False) == "transitions_unchecked"


def test_watchlist_state_still_ready_none_with_a_non_outage_reason_is_crashed():
    """INTENDED CHANGE (WatchlistHeldSetIgnoresBroker v3.2 A1a, named in the commit body): this pin
    used to read "ok" for `{"still_ready": None, "reason": "other"}`. A payload with NO `entries` and a
    non-None reason must never read "ok" (the amber box would stay silent about an unknown reason), so
    it now reads "crashed", the box that says the Watchlist couldn't run. `transitions_unchecked` still
    needs BOTH still_ready None and no reason (the test above); a reason with `entries` a list is
    unchanged (the tests below)."""
    assert me.watchlist_state({"still_ready": None, "reason": "other"}, False) == "crashed"


# ── cron helpers: sell_tickers / buy_rows / sizes_shown / new_tags ────────────

def test_sell_tickers_keeps_the_exit_box_order_and_skips_blank_tickers():
    alerts = [{"ticker": "ko", "signal_type": "STOP BREACHED"}, {"ticker": ""},
              {"signal_type": "TRIM"}, {"ticker": "DELL", "signal_type": "RISK-OFF TRIM"}]
    assert me.sell_tickers(alerts) == ["KO", "DELL"]
    assert me.sell_tickers([]) == [] and me.sell_tickers(None) == []


def _item(t, shares=None, cost=None, sizing=True, lo_hi=False):
    d = {"ticker": t}
    if sizing:
        d["sizing"] = {"shares": shares, "total_cost": cost}
        if lo_hi:
            # the band brackets the sizing's own price (total_cost / shares): the pick's order line
            # (PickZoneGuardEmailOnly) is only printed when the price is inside it
            px = cost / shares if shares and cost else 100.0
            d["sizing"].update(entry_lo=round(px - 1.0, 2), entry_hi=round(px + 1.0, 2))
    return d


def test_buy_rows_follow_buy_names_order_with_shares_and_dollars():
    pick = _item("lin", 9, 1593.0, lo_hi=True)
    entries = [_item("HUBB", 4, 1560.0, lo_hi=True), _item("LIN", 1, 1.0), _item("ROK", None, None),
               _item("ETN", sizing=False), {"ticker": "MU", "sizing": None}]
    assert me.buy_rows(pick, entries) == [
        ("LIN", 9, 1593.0), ("HUBB", 4, 1560.0), ("ROK", None, None),
        ("ETN", None, None), ("MU", None, None)]
    assert [r[0] for r in me.buy_rows(pick, entries)] == me.buy_names(pick, entries)


def test_buy_rows_zero_shares_is_no_size_and_without_a_pick_is_just_the_entries():
    assert me.buy_rows(None, [_item("A", 0, 0.0)]) == [("A", None, None)]


def test_sizes_shown_is_true_when_any_emailed_card_has_a_positive_share_count():
    assert me.sizes_shown(_item("A", 3, 30.0, lo_hi=True), [_item("B")]) is True
    assert me.sizes_shown(None, [_item("B"), _item("C", 2, 20.0, lo_hi=True)]) is True
    assert me.sizes_shown(_item("A", 0, 0.0, lo_hi=True), [_item("B", None, None)]) is False
    assert me.sizes_shown(_item("A", sizing=False), []) is False
    assert me.sizes_shown(None, []) is False


def test_new_tags_maps_each_new_name_to_the_tag_text_or_none():
    assert me.new_tags("9:45 AM", ["ROK", "ETN"]) == {
        "ROK": "NEW SINCE 9:45 AM", "ETN": "NEW SINCE 9:45 AM"}
    assert me.new_tags(None, ["ROK"]) is None
    assert me.new_tags("9:45 AM", []) is None


# ── F: the pick counts as sized only when its card prints the share count ─────────

def test_a_pick_with_shares_but_no_entry_zone_is_no_size_because_its_card_prints_none():
    pick = _item("A", 9, 900.0)                       # shares, but no entry_lo / entry_hi
    assert me.buy_rows(pick, []) == [("A", None, None)]
    assert me.sizes_shown(pick, []) is False


@pytest.mark.parametrize("missing", ["entry_lo", "entry_hi"])
def test_a_pick_missing_either_zone_end_is_no_size(missing):
    pick = _item("A", 9, 900.0, lo_hi=True)
    del pick["sizing"][missing]
    assert me.buy_rows(pick, []) == [("A", None, None)]
    assert me.sizes_shown(pick, []) is False


def test_a_pick_with_shares_and_the_full_zone_is_sized_with_dollars():
    pick = _item("A", 9, 900.0, lo_hi=True)
    assert me.buy_rows(pick, []) == [("A", 9, 900.0)]
    assert me.sizes_shown(pick, []) is True


def test_a_zero_zone_end_is_no_band_so_no_size_like_the_card_does():
    # PickZoneGuardEmailOnly: the card's order line needs both ends finite and > 0 (it was
    # `is not None`), and the preview follows the card
    pick = _item("A", 9, 900.0)
    pick["sizing"].update(entry_lo=0.0, entry_hi=0.0)
    assert me.buy_rows(pick, []) == [("A", None, None)]


def test_a_watchlist_entry_follows_the_pick_rule_shares_alone_are_no_size():
    # PickZoneGuardEmailOnly follow-on (owner Q6, 2026-12-28): the Watchlist card prints its
    # size only through the order line, so the preview needs the band too
    entry = _item("W", 4, 400.0)                      # no entry zone on the sizing dict
    assert me.buy_rows(None, [entry]) == [("W", None, None)]
    assert me.sizes_shown(None, [entry]) is False
    zoned = _item("W", 4, 400.0, lo_hi=True)
    assert me.buy_rows(None, [zoned]) == [("W", 4, 400.0)]
    assert me.sizes_shown(None, [zoned]) is True


def test_an_unzoned_pick_does_not_hide_a_sized_watchlist_entry_in_the_subject_flag():
    assert me.sizes_shown(_item("A", 9, 900.0), [_item("W", 4, 400.0, lo_hi=True)]) is True


def test_the_same_ticker_as_pick_and_entry_follows_the_pick_row():
    # buy_names de-duplicates by the pick; the pick's rule (no zone -> no size) applies
    assert me.buy_rows(_item("A", 9, 900.0), [_item("A", 4, 400.0)]) == [("A", None, None)]


# ── E: the render-crash state ────────────────────────────────────────────────

_SHOWN_TITLE = "📋 Watchlist names couldn't be shown this run"


def test_unchecked_box_render_crashed_names_the_dropped_names_and_has_its_own_title():
    assert me.unchecked_box("render_crashed", ["hubb", "ROK"]) == (_SHOWN_TITLE, (
        "The 📋 Watchlist part of this email failed to build, so its names (HUBB, ROK) "
        "aren't shown here. 🏠 Grow Today states today's call on each Ready Watchlist name, or that it can't decide, when you open it."))


def test_unchecked_box_render_crashed_adds_the_budget_clause_only_when_it_counts_sizes():
    assert me.unchecked_box("render_crashed", ["HUBB", "ROK"], budget_counts=True) == (
        _SHOWN_TITLE, (
            "The 📋 Watchlist part of this email failed to build, so its names (HUBB, ROK) "
            "aren't shown here, although today's budget counts their sizes. "
            "🏠 Grow Today states today's call on each Ready Watchlist name, or that it can't decide, when you open it."))


def test_unchecked_box_render_crashed_without_names_has_no_empty_parentheses():
    for names in (None, [], ["", None]):
        _t, body = me.unchecked_box("render_crashed", names)
        assert "()" not in body and "(" not in body
        assert body.startswith("The 📋 Watchlist part of this email failed to build, so its "
                               "names aren't shown here")


def test_unchecked_box_render_crashed_dedupes_names():
    assert "(HUBB)" in me.unchecked_box("render_crashed", ["hubb", "HUBB"])[1]


def test_the_other_states_ignore_names_and_budget_counts():
    for st in ("crashed", "db_unavailable", "transitions_unchecked"):
        assert me.unchecked_box(st, ["X"], True) == me.unchecked_box(st)


def test_subject_not_shown_state_says_not_shown_and_the_default_says_not_checked():
    s = me.subject([], ["LIN"], sizes_shown=True, watchlist_unchecked=True, new_names=[],
                   watchlist_not_shown=True)
    assert s == "DRISHTA · Buy LIN · Watchlist not shown"
    d = me.subject([], ["LIN"], sizes_shown=True, watchlist_unchecked=True, new_names=[])
    assert d == "DRISHTA · Buy LIN · Watchlist not checked"
    # not_shown without the unchecked flag adds nothing
    n = me.subject([], ["LIN"], sizes_shown=True, watchlist_unchecked=False, new_names=[],
                   watchlist_not_shown=True)
    assert n == "DRISHTA · Buy LIN"


def test_preview_not_shown_state_leads_with_not_shown_and_the_default_with_not_checked():
    p = me.preview([], [("LIN", 9, 1593.0)], watchlist_unchecked=True, new_since_at=None,
                   new_names=[], watchlist_not_shown=True)
    assert p == "Watchlist names not shown this run · LIN 9 sh (~$1,593)"
    d = me.preview([], [("LIN", 9, 1593.0)], watchlist_unchecked=True, new_since_at=None,
                   new_names=[])
    assert d == "Watchlist not checked this run · LIN 9 sh (~$1,593)"


@pytest.mark.parametrize("payload,crashed", [
    ({"entries": [], "still_ready": []}, False),
    ({"entries": None, "reason": "db_unavailable", "still_ready": None}, False),
    ({"entries": [], "still_ready": None, "reason": None}, False),
    (None, False), ("x", False), ({"entries": []}, True)])
def test_watchlist_state_never_returns_render_crashed(payload, crashed):
    assert me.watchlist_state(payload, crashed) != "render_crashed"


# ── EmailUnsizedReadyOpenNow Q2 = A': the subject / preview follow each Watchlist card ───────────

from stock_analyzer import watchlist_card_call as _wcc  # noqa: E402

_NB, _ND = _wcc.KIND_NOT_TODAY, _wcc.KIND_NO_DECISION


def _ksubj(sells=(), buys=(), kinds=None, *, sizes=False, unchecked=False, new=(), watch=()):
    return me.subject(list(sells), list(buys), sizes_shown=sizes, watchlist_unchecked=unchecked,
                      new_names=list(new), watch_tickers=list(watch), kinds=kinds)


def test_t14_a_sized_pick_and_an_unsized_card_read_buy_then_not_buying():
    assert _ksubj([], ["LIN", "XYZ"], {"XYZ": _NB}, sizes=True) == "DRISHTA · Buy LIN · Not buying XYZ"


def test_t14_a_no_decision_name_never_reads_not_buying():
    s = _ksubj([], ["LIN", "XYZ", "ABC"], {"XYZ": _ND, "ABC": _NB}, sizes=True)
    assert s == "DRISHTA · Buy LIN · Not buying ABC · No decision on XYZ"


def test_t14_an_all_non_buy_email_still_has_a_subject_and_no_sizes_suffix():
    assert _ksubj([], ["LIN", "XYZ"], {"LIN": _NB, "XYZ": _ND}) == (
        "DRISHTA · Not buying LIN · No decision on XYZ")


def test_t14_no_sizes_reads_over_the_buy_group_only():
    # the top pick stays in "Buy": no size on it keeps the suffix, even beside a non-buy card
    assert _ksubj([], ["TOP", "XYZ"], {"XYZ": _NB}) == "DRISHTA · Buy TOP · Not buying XYZ · no sizes"
    # a sized Watchlist buy beside a non-buy card: no suffix
    assert _ksubj([], ["LIN", "XYZ"], {"LIN": _wcc.KIND_BUY, "XYZ": _NB}, sizes=True) == (
        "DRISHTA · Buy LIN · Not buying XYZ")


def test_t14_the_four_name_cap_counts_every_group_and_ends_plus_n_more():
    s = _ksubj(["KO"], ["A", "B", "C", "D"], {"C": _NB, "D": _ND}, sizes=True)
    assert s == "DRISHTA · Sell KO · Buy A, B · Not buying C +1 more"
    s = _ksubj([], ["A", "B", "C", "D", "E"], {"B": _NB, "C": _NB, "D": _ND, "E": _ND}, sizes=True)
    assert s == "DRISHTA · Buy A · Not buying B, C · No decision on D +1 more"


def test_t14_names_the_kinds_do_not_list_stay_in_buy_and_odd_kinds_change_nothing():
    base = _ksubj([], ["LIN", "XYZ"], None, sizes=True)
    for kinds in (None, {}, "x", [], {"OTHER": _NB}, {"XYZ": "buy"}, {"XYZ": "garbage"}, {"": _NB}):
        assert _ksubj([], ["LIN", "XYZ"], kinds, sizes=True) == base == "DRISHTA · Buy LIN, XYZ"


def test_t14_kind_lookup_is_case_and_space_insensitive():
    assert _ksubj([], ["lin", "xyz"], {" XYZ ": _NB}, sizes=True) == "DRISHTA · Buy lin · Not buying xyz"


def test_t14_the_other_suffixes_keep_their_order_after_the_split():
    s = _ksubj([], ["LIN", "XYZ"], {"XYZ": _NB}, unchecked=True, new=["XYZ"])
    assert s == "DRISHTA · Buy LIN · Not buying XYZ · no sizes · Watchlist not checked · new: XYZ"


def test_t14_a_watch_name_keeps_its_place_before_the_buys():
    s = _ksubj(["KO"], ["LIN", "XYZ"], {"XYZ": _NB}, sizes=True, watch=["DELL"])
    assert s == "DRISHTA · Sell KO · Watch DELL · Buy LIN · Not buying XYZ"


def test_t14_without_kinds_the_subject_is_byte_identical_to_head():
    for sells, buys, sizes, unchecked, new in (
            ([], ["LIN"], True, False, []), (["KO"], ["LIN", "HUBB", "ROK"], False, True, ["ROK"]),
            ([], [], False, False, []), (["A", "B"], ["C", "D", "E"], True, False, ["C", "D", "E"])):
        a = me.subject(sells, buys, sizes_shown=sizes, watchlist_unchecked=unchecked, new_names=new)
        b = me.subject(sells, buys, sizes_shown=sizes, watchlist_unchecked=unchecked, new_names=new,
                       kinds=None)
        assert a == b


def test_t14_the_preview_says_not_a_buy_or_no_decision_instead_of_no_size():
    p = me.preview([], [("LIN", 9, 1593.0), ("XYZ", None, None), ("ABC", None, None),
                        ("TOP", None, None)], watchlist_unchecked=False, new_since_at=None,
                   new_names=[], kinds={"XYZ": _NB, "ABC": _ND})
    assert p == "LIN 9 sh (~$1,593) · XYZ (not a buy) · ABC (no decision) · TOP (no size)"
    assert me.preview([], [("XYZ", None, None)], watchlist_unchecked=False, new_since_at=None,
                      new_names=[]) == "XYZ (no size)"


def test_t14_a_name_with_a_size_never_reads_not_a_buy_in_the_preview():
    p = me.preview([], [("XYZ", 3, 300.0)], watchlist_unchecked=False, new_since_at=None,
                   new_names=[], kinds={"XYZ": _NB})
    assert p == "XYZ 3 sh (~$300)"


def test_t15_buy_names_new_since_and_fingerprint_do_not_read_the_kinds():
    # the send decision, the NEW SINCE tag and the dedup key are fed by the names alone: a non-buy
    # Watchlist name still counts as a name (the email still goes out for it)
    entries = [{"ticker": "XYZ"}, {"ticker": "LIN"}]
    names = me.buy_names({"ticker": "TOP"}, entries)
    assert names == ["TOP", "XYZ", "LIN"]
    sent = me.encode_sent(["TOP"], "9:45 AM")
    assert me.new_since({"last_emailed_date": "2026-12-29", "last_fingerprint": sent},
                        "2026-12-29", names) == ("9:45 AM", ["XYZ", "LIN"])
    fp = me.fingerprint({"ticker": "TOP", "composite_score": 70.0}, [], False, new_ready=["LIN", "XYZ"])
    assert fp != me.fingerprint({"ticker": "TOP", "composite_score": 70.0}, [], False, new_ready=["LIN"])


def test_t15_the_10_45_slot_resends_when_a_newly_ready_non_buy_name_appears():
    """F7, pinned as the chosen behaviour: a newly Ready name changes the fingerprint whether its
    card is a buy or not, so the EDT 10:45 slot re-sends the whole email to say "not a buy"
    (MorningEmailShrinkResend: 're-send only on an added name' reads 'an added Ready name')."""
    top = {"ticker": "TOP", "composite_score": 70.0}
    at_0945 = me.fingerprint(top, [], False, new_ready=["AAA"])
    at_1045 = me.fingerprint(top, [], False, new_ready=["AAA", "BBB"])
    assert at_0945 != at_1045
    assert me.fingerprint(top, [], False, new_ready=["AAA"]) == at_0945      # same set: no re-send

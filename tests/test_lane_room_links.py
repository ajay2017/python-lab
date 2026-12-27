"""BuyWindowSplit Part 2 C3b-8a (LaneNamesNoRoomLinks, Home leg): `lane_room_links`, the pure half.

🏠 Home's Watchlist lane names and the names holding an emailed allocation share the group room
with Grow Today's picks: `link_names` picks the names and pairs, `measure` reads each pair with the
group read's own rule, `extend` / `extend_brief` merge the measured pairs into Grow Today's
`room_links`. The invariants pinned here: no extra name = nothing changes; Grow Today's own measured
links are kept verbatim; an unmeasured pair counts as linked (the worst case); the merge equals a
single `cap_room.link_candidates` over every name; the rooms only shrink; a pair's state is the
same on a weekend, a holiday, a half day and a DST day (it cuts at the sessions before today);
nothing is mutated and nothing raises.
"""
import copy
import datetime
import itertools

import pandas as pd
import pytest

from stock_analyzer import budget_view as bv
from stock_analyzer import cap_room, group_cap, group_cap_surfaces, lane_room_links as L
from stock_analyzer import watchlist_lane as wl
from stock_analyzer.constants import GROUP_CEILING
from tests.test_cap_room import MON, _closes, _entry, _rets
from tests.test_watchlist_lane_budget import (
    _brief, _lane, _lcard, _per, _pick, _post,
)

pytestmark = pytest.mark.fast

GRP = {"set": ["X"], "as_of": None, "worst": False}     # joins held X's group
FREE = {"set": None, "as_of": None, "worst": False}     # joins no held group
BOOK = [("X", 3000.0, "Tech"), ("Y", 7000.0, "Energy")]  # X holds 30% of 10,000


def _book_df():
    return pd.DataFrame(BOOK, columns=["Ticker", "Market Value", "Sector"])


def _gpick(tk, comp=70, shares=5, sector="Health", group=GRP, **kw):
    p = _pick(tk, comp, shares=shares, sector=sector, **kw)
    p["group_room"] = dict(group)
    return p


def _gcard(tk, score=60, shares=3, sector="Financials", group=FREE, **kw):
    return _lcard(tk, score, shares, sector=sector, group_room=dict(group), **kw)


def _grow(picks=(), cards=(), state="ok", **kw):
    b = _brief(list(picks), lane=_lane(list(cards), state=state), **kw)
    return b["grow_today"]


# bundles: P, P2 move together; W moves with P; E is independent; Z moves with P but is a stub
def _bundles():
    base = _rets(11, 200)
    return {
        "P": _entry(_closes(base)),
        "W": _entry(_closes(base + 0.02 * _rets(12, 200))),
        "P2": _entry(_closes(_rets(21, 200))),
        "E": _entry(_closes(_rets(31, 200))),
    }


# ═════════════════ 1. identity: nothing extra, nothing changes ═════════════════
def test_no_extra_name_is_none_and_every_extension_is_the_same_object():
    g = _grow([_gpick("P")])
    assert L.link_names(g, {}, {"X", "Y"}) is None
    assert L.link_names(g, None, None) is None
    brief = {"act_today": [], "grow_today": g}
    assert L.extend_brief(brief, None, {}) is brief
    assert L.extend(g, None, {}) is g
    # postpass of the unextended brief equals postpass of the extend_brief(None) brief
    b = _brief([_gpick("P")], lane=_lane([]))
    assert _post(L.extend_brief(b, None, {}), port_df=_book_df()) == _post(b, port_df=_book_df())


def test_a_weekend_with_no_allocations_and_a_not_yet_lane_has_no_extra_name():
    g = _grow([_gpick("P")], [_gcard("W")], state="not_yet")   # not_yet: only emailed cards offered
    assert L.link_names(g, {}, {"X"}) is None
    assert L.link_names(g, None, {"X"}) is None


# ═════════════════ 2. Grow x Grow links are kept verbatim ═════════════════
def test_grow_todays_own_pair_survives_bundles_that_measure_it_clear():
    g = _grow([_gpick("A"), _gpick("B")], [_gcard("W")])
    g["room_links"] = {"neighbours": {"A": ["B"], "B": ["A"]}, "components": [["A", "B"]], "worst": []}
    names = L.link_names(g, {}, {"X"})
    assert names["base"] == ["A", "B"] and names["extra"] == ["W"]
    assert ("A", "B") not in names["pairs"]                       # well-formed base links: not re-measured
    assert names["pairs"] == [("A", "W"), ("B", "W")]
    out = L.extend(g, names, {("A", "W"): "clear", ("B", "W"): "clear"})
    assert out["room_links"]["neighbours"] == {"A": ["B"], "B": ["A"]}
    assert out["room_links"]["components"] == [["A", "B"]] and out["room_links"]["worst"] == []


def test_a_base_name_linked_only_through_an_unmeasured_pair_stays_worst_until_confirmed():
    g = _grow([_gpick("A"), _gpick("B")], [_gcard("W")])
    g["room_links"] = {"neighbours": {"A": ["B"], "B": ["A"]}, "components": [["A", "B"]],
                       "worst": ["A", "B"]}
    names = L.link_names(g, {}, {"X"})
    out = L.extend(g, names, {("A", "W"): "linked", ("B", "W"): "clear"})
    assert out["room_links"]["worst"] == ["B"]                    # A got a confirmed link to W


# ═════════════════ 3-6. the room, end to end through postpass ═════════════════
def test_chain_a_lane_name_linked_to_a_grow_pick_cannot_break_the_group_cap():
    b = _brief([_gpick("P", shares=10)], lane=_lane([_gcard("W", 60, 10)]))
    plain = _per(_post(b, port_df=_book_df()))
    assert plain["W"]["status"] == "sized" and plain["W"]["shares"] == 10   # sized as if unlinked
    names = L.link_names(b["grow_today"], {}, {"X", "Y"})
    ext = L.extend_brief(b, names, {("P", "W"): "linked"})
    out = _post(ext, port_df=_book_df())
    per = _per(out)
    grp = next(r for r in out["cache"]["rooms"]["groups"] if "P" in r["members"])
    assert per["P"]["shares"] == 5 and per["P"]["cut_by"] == "group"
    assert per["W"]["status"] == "budget_exhausted"
    assert grp["left_pct"] == pytest.approx(0.0)
    # X 30% + P (5 x 100) of the 10,000 book = the 35% ceiling
    assert 30.0 + per["P"]["shares"] * 100.0 / 10000.0 * 100.0 <= GROUP_CEILING + 1e-9


def test_a_locked_lane_name_with_an_allocation_is_counted_in_a_linked_picks_room():
    allocs = {"W": {"shares": 3, "dollars": 300.0}}
    locked = _gcard("W", 60, 3, tier=wl.TIER_LOCKED)
    b = _brief([_gpick("P", shares=5)], lane=_lane([locked]))
    assert _per(_post(b, allocs=allocs, port_df=_book_df()))["P"]["shares"] == 5
    names = L.link_names(b["grow_today"], allocs, {"X", "Y"})
    out = _post(L.extend_brief(b, names, {("P", "W"): "linked"}), allocs=allocs, port_df=_book_df())
    assert _per(out)["W"]["shares"] == 3                         # the emailed size is never re-sized
    assert _per(out)["P"]["shares"] == 2 and _per(out)["P"]["cut_by"] == "group"


def test_two_still_ready_lane_names_linked_the_second_counts_the_first():
    cards = [_gcard("W1", 65, 3, group=GRP), _gcard("W2", 60, 5, sector="Industrials")]
    b = _brief([], lane=_lane(cards))
    plain = _per(_post(b, port_df=_book_df()))
    assert plain["W2"]["shares"] == 5
    names = L.link_names(b["grow_today"], {}, {"X", "Y"})
    assert names["base"] == [] and names["pairs"] == [("W1", "W2")]
    per = _per(_post(L.extend_brief(b, names, {("W1", "W2"): "linked"}), port_df=_book_df()))
    assert per["W1"]["shares"] == 3 and per["W2"]["shares"] == 2 and per["W2"]["cut_by"] == "group"


def test_an_allocation_only_name_outside_grows_lists_shrinks_a_linked_picks_room():
    allocs = {"E": {"shares": 3, "dollars": 300.0, "source": "scan:morning",
                    "sector": "Financials", "group_set": []}}
    b = _brief([_gpick("P", shares=5)], lane=_lane([], state="not_yet"))
    assert _per(_post(b, allocs=allocs, port_df=_book_df()))["P"]["shares"] == 5
    names = L.link_names(b["grow_today"], allocs, {"X", "Y"})
    assert names["extra"] == ["E"] and names["pairs"] == [("E", "P")]
    per = _per(_post(L.extend_brief(b, names, {("E", "P"): "linked"}), allocs=allocs,
                     port_df=_book_df()))
    assert per["P"]["shares"] == 2 and per["P"]["cut_by"] == "group"


# ═════════════════ 7. who joins ═════════════════
def test_exclusions_held_released_blank_and_the_base_name():
    g = _grow([_gpick("P"), _gpick("HELD1")], [_gcard("W"), _gcard("HELD2"), _gcard("P")])
    allocs = {"HELD3": {"shares": 1, "dollars": 100.0},
              "REL": {"shares": 1, "dollars": 100.0, "released_at": "2026-10-16T13:48:00+00:00"},
              "  ": {"shares": 1, "dollars": 100.0}, "BAD": "junk", "e1": {"shares": 1, "dollars": 50.0}}
    names = L.link_names(g, allocs, {"HELD1", "HELD2", "held3", "X"})
    assert names["base"] == ["P"]                                  # HELD1 is held: not a base name
    assert names["extra"] == ["W", "E1"]                           # lane + allocation, upper-cased
    assert "REL" not in names["extra"] and "HELD2" not in names["extra"]
    assert "HELD3" not in names["extra"] and "P" not in names["extra"]


def test_an_unread_held_set_excludes_no_one_and_an_unread_allocation_read_adds_none():
    g = _grow([_gpick("P")], [_gcard("HELD2")])
    assert L.link_names(g, {}, None)["extra"] == ["HELD2"]
    assert L.link_names(g, {}, "junk")["extra"] == ["HELD2"]
    assert L.link_names(g, None, {"HELD2"}) is None                 # nothing else to add
    assert L.link_names(_grow([_gpick("P")], [], state="ok"), ["junk"], None) is None


def test_an_etf_lane_card_is_kept_and_a_not_ok_lane_offers_only_its_emailed_cards():
    etf = _gcard("QQQE", etf=True)
    assert L.link_names(_grow([_gpick("P")], [etf]), {}, set())["extra"] == ["QQQE"]
    emailed = _gcard("EM", tier=wl.TIER_LOCKED)
    cold = _gcard("COLD")
    g = _grow([_gpick("P")], [emailed, cold], state="not_yet")
    allocs = {"EM": {"shares": 3, "dollars": 300.0}}
    assert L.link_names(g, allocs, set())["extra"] == ["EM"]
    assert L.link_names(g, {}, set()) is None                       # no row: not offered


def test_the_base_set_includes_a_priceless_grow_pick():
    nopx = _gpick("NOPX")
    nopx["price"] = None
    g = _grow([_gpick("P"), nopx], [_gcard("W")])
    names = L.link_names(g, {}, set())
    assert names["base"] == ["P", "NOPX"]
    # C3b-8b: attach_room_links' own rule no longer drops it either (it measures the priceless pick,
    # an unmeasured pair reading linked), so Grow's own links and this module agree on the base set
    read = {"held_weights": {}}
    out = group_cap_surfaces.attach_room_links(g, read, {}, MON)
    assert out is not g and out["room_links"]["neighbours"] == {"NOPX": ["P"], "P": ["NOPX"]}
    assert ("NOPX", "W") in names["pairs"]


# ═════════════════ 8. a held day ═════════════════
def test_a_held_or_bear_day_is_none():
    for kw in ({"entry_hold": {"check": "trend"}}, {"tone": "bear"}):
        g = _grow([_gpick("P")], [_gcard("W")], **kw)
        assert L.link_names(g, {"E": {"shares": 1, "dollars": 1.0}}, set()) is None
    assert L.link_names("junk", {}, set()) is None and L.link_names(None, {}, set()) is None


# ═════════════════ 9-10. unmeasured = linked ═════════════════
def test_a_missing_bundle_is_unmeasured_linked_not_cacheable_and_worst_only_without_a_confirmed_link():
    bd = _bundles()
    pairs = [("P", "W"), ("P", "NOBUNDLE"), ("E", "W")]
    st = L.measure(pairs, bd, MON)
    assert st == {("P", "W"): "linked", ("P", "NOBUNDLE"): "unmeasured", ("E", "W"): "clear"}
    assert L.pair_cacheable(("P", "W"), bd) and L.pair_cacheable(("E", "W"), bd)
    assert not L.pair_cacheable(("P", "NOBUNDLE"), bd)
    g = _grow([_gpick("P")], [_gcard("W"), _gcard("NOBUNDLE"), _gcard("E")])
    names = L.link_names(g, {}, set())
    out = L.extend(g, names, L.measure(names["pairs"], bd, MON))["room_links"]
    assert out["neighbours"]["NOBUNDLE"] == ["E", "P", "W"]       # an unmeasured pair counts as linked
    assert out["worst"] == ["E", "NOBUNDLE"]                       # P and W each have a confirmed link


def test_empty_states_link_every_pair():
    g = _grow([_gpick("P")], [_gcard("W"), _gcard("E")])
    names = L.link_names(g, {}, set())
    for states in ({}, None, "junk"):
        out = L.extend(g, names, states)["room_links"]
        assert out["neighbours"] == {"E": ["P", "W"], "P": ["E", "W"], "W": ["E", "P"]}
        assert out["components"] == [["E", "P", "W"]] and out["worst"] == ["E", "P", "W"]


def test_a_young_listing_with_a_bundle_stays_unmeasured_and_is_cached():
    young = _entry(_closes(_rets(41, 12)))                          # a handful of returns only
    bd = {"P": _bundles()["P"], "YNG": young}
    assert L.measure([("P", "YNG")], bd, MON) == {("P", "YNG"): "unmeasured"}
    assert L.pair_cacheable(("P", "YNG"), bd)                       # linked all day: intended


# ═════════════════ 11. the rooms only shrink ═════════════════
@pytest.mark.parametrize("state", ["linked", "unmeasured", "clear"])
def test_the_rooms_only_shrink(state):
    b = _brief([_gpick("P", shares=10)], lane=_lane([_gcard("W", 60, 10)]))
    base_out = _post(b, port_df=_book_df())
    names = L.link_names(b["grow_today"], {}, {"X", "Y"})
    out = _post(L.extend_brief(b, names, {("P", "W"): state}), port_df=_book_df())
    for tk in ("P", "W"):
        a, c = _per(base_out)[tk].get("shares") or 0, _per(out)[tk].get("shares") or 0
        assert c <= a
    g0 = {tuple(r["members"]): r["left_pct"] for r in base_out["cache"]["rooms"]["groups"]}
    g1 = {tuple(r["members"]): r["left_pct"] for r in out["cache"]["rooms"]["groups"]}
    assert min(g1.values()) <= min(g0.values()) + 1e-9


# ═════════════════ 12. no mutation, never raises ═════════════════
def test_no_input_is_mutated():
    g = _grow([_gpick("P"), _gpick("P2")], [_gcard("W")])
    g["room_links"] = {"neighbours": {"P": ["P2"], "P2": ["P"]}, "components": [["P", "P2"]],
                       "worst": []}
    brief = {"act_today": [], "grow_today": g}
    allocs = {"E": {"shares": 1, "dollars": 100.0}}
    held = {"X"}
    snap = copy.deepcopy((brief, allocs, held))
    names = L.link_names(g, allocs, held)
    states = L.measure(names["pairs"], _bundles(), MON)
    nsnap, ssnap = copy.deepcopy((names, states))
    out = L.extend_brief(brief, names, states)
    assert (brief, allocs, held) == snap and names == nsnap and states == ssnap
    assert out is not brief and out["grow_today"] is not g
    assert g["room_links"]["neighbours"] == {"P": ["P2"], "P2": ["P"]}


JUNK = [None, 0, 1.5, "x", [], {}, [None], {"a": 1}, (1, 2), float("nan"), object(), True]


def test_junk_inputs_never_raise():
    for a, b, c in itertools.product(JUNK, JUNK, JUNK):
        L.link_names(a, b, c)
        L.measure(a, b, c)
        L.pair_cacheable(a, b)
        L.etf_pick_names(a)
        L.bundle_ok(a)
    for a, b in itertools.product(JUNK, JUNK):
        L.extend(a, b, b)
        L.extend_brief(a, b, b)
    good = {"base": ["A"], "extra": ["B"], "pairs": [("A", "B")]}
    for bad_grow in JUNK:
        L.extend({"room_links": bad_grow, "new_picks": bad_grow}, good, {("A", "B"): bad_grow})
    # a failure inside extend reads every name linked to every other, all worst
    broken = {"base": ["A"], "extra": ["B", "C"], "pairs": [("A", "B"), 7]}
    out = L.extend({"new_picks": []}, broken, {})["room_links"]
    assert out["neighbours"] == {"A": ["B", "C"], "B": ["A", "C"], "C": ["A", "B"]}
    assert out["components"] == [["A", "B", "C"]] and out["worst"] == ["A", "B", "C"]


def test_the_offline_stub_brief_is_returned_as_given():
    from stock_analyzer import act_today_view
    stub = {act_today_view.OFFLINE_BRIEF_MARKER: True, "grow_today": {"tone": "bull"}}
    names = {"base": [], "extra": ["W"], "pairs": []}
    assert L.extend_brief(stub, names, {}) is stub
    assert L.extend_brief({"act_today": []}, names, {}) == {"act_today": []}
    assert L.extend_brief("junk", names, {}) == "junk"


# ═════════════════ 13. base pairs when Grow's own links are missing ═════════════════
def test_a_missing_base_link_set_measures_the_base_pairs_too():
    g = _grow([_gpick("A"), _gpick("B")], [_gcard("W")])
    names = L.link_names(g, {}, set())
    assert names["pairs"] == [("A", "B"), ("A", "W"), ("B", "W")]
    for bad in (None, {}, {"neighbours": ["x"]}, "junk"):
        g2 = dict(g, room_links=bad)
        assert L.link_names(g2, {}, set())["pairs"] == [("A", "B"), ("A", "W"), ("B", "W")]
    ok = dict(g, room_links={"neighbours": {}, "components": [], "worst": []})
    assert L.link_names(ok, {}, set())["pairs"] == [("A", "W"), ("B", "W")]


# ═════════════════ 14. consistency with one link_candidates ═════════════════
def _consistent(base, extra, bundles, today):
    g = _grow([_gpick(t) for t in base], [_gcard(t) for t in extra])
    g["room_links"] = cap_room.link_candidates(base, bundles, today)
    names = L.link_names(g, {}, set())
    got = L.extend(g, names, L.measure(names["pairs"], bundles, today))["room_links"]
    assert got == cap_room.link_candidates(list(base) + list(extra), bundles, today)
    return got


def test_extend_equals_one_link_candidates_over_every_name():
    bd = _bundles()
    got = _consistent(["P", "P2"], ["W", "E"], bd, MON)
    assert got["neighbours"]["P"] == ["W"] and got["worst"] == []
    # a missing bundle for an extra name
    got = _consistent(["P", "P2"], ["W", "NOBUNDLE"], bd, MON)
    assert "NOBUNDLE" in got["worst"]
    # a missing bundle in the base: base worst names are kept
    _consistent(["P", "NOBASE"], ["W", "E"], bd, MON)
    _consistent(["P2", "E"], ["W"], bd, MON)
    _consistent(["P"], ["W", "E", "P2"], bd, MON)


# ═════════════════ the pair rule and the helper agreement ═════════════════
def test_bundle_ok_agrees_with_the_group_cap_surfaces_rule():
    cases = [None, {}, {"df": None}, {"history": None}, {"df": pd.DataFrame()}, {"history": 1},
             "junk", [], {"df": None, "history": None}, {"df": 1, "history": None}, 5]
    for c in cases:
        assert L.bundle_ok(c) == group_cap_surfaces._bundle_ok(c), c


def test_etf_pick_names_reads_grow_picks_only():
    etf1 = dict(_gpick("ETF1"), asset_type="etf")
    g = _grow([_gpick("P"), etf1], [_gcard("QQQE", etf=True)])
    g["overflow_picks"] = [{"ticker": " etf2 ", "asset_type": "etf"}, {"ticker": "S", "asset_type": "stock"}]
    assert L.etf_pick_names(g) == {"ETF1", "ETF2"}


def test_measure_reads_group_cap_pair_link_states():
    bd = _bundles()
    for a, b in itertools.combinations(sorted(bd), 2):
        want = group_cap.pair_link(bd[a], bd[b], MON)["state"]
        assert L.measure([(a, b)], bd, MON) == {(a, b): want}
    assert L.measure([("P", "W")], {"p": bd["P"], "w": bd["W"]}, MON) == {("P", "W"): "linked"}


# ═════════════════ time-context matrix: the pair result cuts at the sessions before today ═════════════════
def _bundles_to(end, days_after=0):
    base = _rets(11, 200)
    p, w = _closes(base, end=end), _closes(base + 0.02 * _rets(12, 200), end=end)
    return {"P": {"df": pd.DataFrame({"Close": p})}, "W": {"df": pd.DataFrame({"Close": w})}}


def test_a_weekend_and_the_monday_read_the_same_pair_state_as_the_friday_session():
    bd = _bundles_to(pd.Timestamp("2026-12-18"))
    results = {d: L.measure([("P", "W")], bd, d)[("P", "W")]
               for d in (datetime.date(2026, 12, 19), datetime.date(2026, 12, 20),
                         datetime.date(2026, 12, 21))}
    assert set(results.values()) == {"linked"}


def test_a_holiday_visit_cuts_at_the_session_before_it():
    bd = _bundles_to(pd.Timestamp("2026-12-24"))                    # Christmas Eve is the last bar
    states = {d: L.measure([("P", "W")], bd, d)[("P", "W")]
              for d in (datetime.date(2026, 12, 25), datetime.date(2026, 12, 26),
                        datetime.date(2026, 12, 27), datetime.date(2026, 12, 28))}
    assert set(states.values()) == {"linked"}
    assert group_cap.session_ends(datetime.date(2026, 12, 25))[0] == datetime.date(2026, 12, 24)
    assert group_cap.session_ends(datetime.date(2026, 12, 28))[0] == datetime.date(2026, 12, 24)


def test_a_half_day_afternoon_does_not_read_todays_bar():
    # 12-24 (a half day) at 15:00 ET: today's own bar is never in the window
    bd = _bundles_to(pd.Timestamp("2026-12-24"))
    et = datetime.timezone(datetime.timedelta(hours=-5))
    afternoon = datetime.datetime(2026, 12, 24, 15, 0, tzinfo=et)
    before = L.measure([("P", "W")], bd, afternoon)
    trimmed = {k: {"df": v["df"].iloc[:-1]} for k, v in bd.items()}        # without the 12-24 bar
    assert before == L.measure([("P", "W")], trimmed, datetime.date(2026, 12, 24))
    assert group_cap.session_ends(afternoon)[0] == datetime.date(2026, 12, 23)


def test_a_dst_day_reads_in_new_york_time():
    bd = _bundles_to(pd.Timestamp("2026-10-30"))
    # Sun 2026-11-01 the clocks fall back: 03:30 UTC is 22:30 EST on Sun 11-01, still a Sunday
    utc = datetime.datetime(2026, 11, 2, 3, 30, tzinfo=datetime.timezone.utc)
    sunday = datetime.date(2026, 11, 1)
    assert (L.measure([("P", "W")], bd, utc) == L.measure([("P", "W")], bd, sunday)
            == L.measure([("P", "W")], bd, datetime.date(2026, 11, 2)))
    assert group_cap.session_ends(utc)[0] == datetime.date(2026, 10, 30)
    # spring forward, Sun 2026-03-08
    bd2 = _bundles_to(pd.Timestamp("2026-03-06"))
    spring = datetime.datetime(2026, 3, 9, 3, 0, tzinfo=datetime.timezone.utc)   # Sun 23:00 EST
    assert L.measure([("P", "W")], bd2, spring) == L.measure([("P", "W")], bd2, datetime.date(2026, 3, 8))
    assert group_cap.session_ends(spring)[0] == datetime.date(2026, 3, 6)


# ═════════════════ a decision that couldn't run is fail-closed, never Grow-only ═════════════════
def _broken_names(monkeypatch, grow, allocs, held=("X", "Y")):
    def _boom(*_a, **_k):
        raise RuntimeError("lane_offered exploded")
    with monkeypatch.context() as m:
        m.setattr(L.budget_view, "lane_offered", _boom)
        return L.link_names(grow, allocs, set(held))


def test_a_failed_decision_returns_every_pair_with_failed_true(monkeypatch):
    allocs = {"E": {"shares": 1, "dollars": 100.0}}
    g = _grow([_gpick("P")], [_gcard("W")])
    names = _broken_names(monkeypatch, g, allocs)
    assert names["failed"] is True and names["base"] == ["P"]
    assert sorted(names["extra"]) == ["E", "W"]
    assert names["pairs"] == [("E", "P"), ("E", "W"), ("P", "W")]


def test_the_fallback_ignores_held_and_a_held_day_and_reads_released_rows_too(monkeypatch):
    allocs = {"REL": {"shares": 1, "dollars": 1.0, "released_at": "2026-10-16T13:48:00+00:00"}}
    g = _grow([_gpick("P")], [_gcard("W")], entry_hold={"check": "trend"})
    assert L.link_names(g, allocs, {"P", "W", "REL"}) is None       # decided: a held day, nothing to extend
    names = L._worst_names(g, allocs)                              # the fallback fails closed instead
    assert names["failed"] is True and sorted(names["extra"]) == ["REL", "W"]
    assert names["pairs"] == [("P", "REL"), ("P", "W"), ("REL", "W")]


def test_the_fallback_is_none_only_when_fewer_than_two_names_can_be_read(monkeypatch):
    assert _broken_names(monkeypatch, _grow([_gpick("P")], []), {}) is None
    assert _broken_names(monkeypatch, "junk", {"E": {}}) is None
    assert L._worst_names(object(), object()) is None


def test_extend_with_empty_states_and_failed_reads_every_pair_linked_and_every_name_worst():
    g = _grow([_gpick("P"), _gpick("P2")], [_gcard("W")])
    g["room_links"] = {"neighbours": {"P": ["P2"], "P2": ["P"]}, "components": [["P", "P2"]],
                       "worst": []}                                  # a confirmed Grow-only link
    names = {"base": ["P", "P2"], "extra": ["E", "W"],
             "pairs": [("E", "P"), ("E", "P2"), ("E", "W"), ("P", "P2"), ("P", "W"), ("P2", "W")],
             "failed": True}
    out = L.extend(g, names, {})["room_links"]
    assert out["neighbours"] == {"E": ["P", "P2", "W"], "P": ["E", "P2", "W"],
                                 "P2": ["E", "P", "W"], "W": ["E", "P", "P2"]}
    assert out["components"] == [["E", "P", "P2", "W"]]
    assert out["worst"] == ["E", "P", "P2", "W"]


def test_a_failed_decision_cuts_the_pick_end_to_end(monkeypatch):
    allocs = {"W": {"shares": 3, "dollars": 300.0}}
    locked = _gcard("W", 60, 3, tier=wl.TIER_LOCKED)
    b = _brief([_gpick("P", shares=5)], lane=_lane([locked]))
    plain = _per(_post(b, allocs=allocs, port_df=_book_df()))
    assert plain["P"]["shares"] == 5                                  # Grow-only links: no cut
    names = _broken_names(monkeypatch, b["grow_today"], allocs)
    assert names["failed"] is True
    out = _post(L.extend_brief(b, names, {}), allocs=allocs, port_df=_book_df())
    assert _per(out)["P"]["shares"] == 2 and _per(out)["P"]["cut_by"] == "group"
    assert _per(out)["P"]["shares"] < plain["P"]["shares"]


# ═════════════════ C3b-8b: the cron leg's pure half (`also`, `held_from_frame`, the log line) ═════════════════
def test_t1_also_joins_not_held_not_base_blanks_dropped_and_deduped_against_the_allocations():
    g = _grow([_gpick("P")], [])
    allocs = {"A1": {"shares": 1, "dollars": 100.0}, "W2": {"shares": 1, "dollars": 100.0}}
    names = L.link_names(g, allocs, {"X"}, also=["w1", "X", "P", "", None, "W2", "  ", "W1"])
    assert names["base"] == ["P"]
    assert names["extra"] == ["A1", "W2", "W1"]                    # allocations first, then `also`
    # pairs = base x extra + extra x extra (every pair over base + extra with an extra name)
    assert set(names["pairs"]) == {("A1", "P"), ("A1", "W1"), ("A1", "W2"), ("P", "W1"), ("P", "W2"),
                                   ("W1", "W2")}
    assert len(names["pairs"]) == 6
    assert "failed" not in names


def test_t2_home_identity_also_none_empty_or_absent_is_the_call_the_home_makes():
    cases = [
        (_grow([_gpick("P")], [_gcard("W")]), {}, {"X"}),
        (_grow([_gpick("P")], [_gcard("W")], state="not_yet"), {"W": {"shares": 3, "dollars": 300.0}}, set()),
        (_grow([_gpick("P"), _gpick("P2")], []), {"E": {"shares": 1, "dollars": 9.0}}, None),
        (_grow([_gpick("P")], []), {}, {"X"}),                                  # nothing to add -> None
        (_grow([_gpick("P")], [_gcard("W")], entry_hold={"check": "trend"}), {}, set()),  # held day
        (_grow([_gpick("P")], [_gcard("W")], tone="bear"), {}, set()),
    ]
    for g, allocs, held in cases:
        base = L.link_names(g, allocs, held)
        for also in (None, [], (), set(), "junk", {"W": 1}, [None, "", "  "]):
            assert L.link_names(g, allocs, held, also=also) == base, (also, base)
    for also in (None, [], "junk"):
        assert L._worst_names(cases[0][0], {"E": {}}, also=also) == L._worst_names(cases[0][0], {"E": {}})


def test_t3_a_non_empty_also_lifts_the_held_day_short_circuit_and_nothing_else_does():
    for kw in ({"entry_hold": {"check": "trend"}}, {"tone": "bear"}):
        g = _grow([_gpick("P")], [], **kw)
        assert L.link_names(g, {}, set()) is None
        assert L.link_names(g, {}, set(), also=[]) is None
        names = L.link_names(g, {}, set(), also=["W"])
        assert names["extra"] == ["W"] and ("P", "W") in names["pairs"]
        # also names that are held / base / blank do not lift anything
        assert L.link_names(g, {}, {"W"}, also=["W", "", "P"]) is None
    assert L.link_names("junk", {}, set(), also=["W"]) is None and L.link_names(None, {}, set(), also=["W"]) is None


def test_t4_the_worst_case_names_include_also():
    g = _grow([_gpick("P")], [])
    names = L._worst_names(g, {"E": {"shares": 1, "dollars": 1.0}}, also=["w1", "e", ""])
    assert names["failed"] is True and names["extra"] == ["E", "W1"]
    assert names["pairs"] == [("E", "P"), ("E", "W1"), ("P", "W1")]
    assert L._worst_names(_grow([_gpick("P")], []), {}, also=["W"])["pairs"] == [("P", "W")]


def test_t5_held_from_frame_reads_only_an_ok_frame():
    frame = cap_room.frame_of(_book_df())
    assert L.held_from_frame(frame) == {"X", "Y"}
    assert L.held_from_frame(cap_room.frame_of(pd.DataFrame())) is None           # state unknown
    for junk in (None, "junk", 3, {}, {"state": "ok"}, {"state": "ok", "mv": [1]},
                 {"state": "unknown", "mv": {"X": 1.0}}, cap_room.NOT_WIRED):
        assert L.held_from_frame(junk) is None
    assert L.held_from_frame({"state": "ok", "mv": {" x ": 1.0, "": 2.0, None: 3.0}}) == {"X"}


def test_t6_an_empty_grow_still_links_two_also_names_to_each_other():
    names = L.link_names({}, None, None, also=["P", "W"])
    assert names == {"base": [], "extra": ["P", "W"], "pairs": [("P", "W")]}
    states = L.measure(names["pairs"], _bundles(), MON)
    assert states == {("P", "W"): "linked"}
    out = L.extend({}, names, states)["room_links"]
    assert out["neighbours"] == {"P": ["W"], "W": ["P"]} and out["components"] == [["P", "W"]]
    assert out["worst"] == []
    assert L.link_names({}, None, None, also=["W"]) == {"base": [], "extra": ["W"], "pairs": []}
    assert L.link_names(None, None, None, also=["P", "W"]) is None                 # the cron passes {}


def test_the_log_line_states_the_names_the_pairs_and_the_fetches():
    names = {"base": ["P", "Q", "R"], "extra": ["W1", "W2"],
             "pairs": [("P", "W1"), ("P", "W2"), ("Q", "W1"), ("W1", "W2")]}
    states = {("P", "W1"): "linked", ("P", "W2"): "clear", ("Q", "W1"): "unmeasured"}   # last is missing
    line = L.links_log_line(names, states, 1, 0)
    assert line == ("room links: +2 name(s) (W1, W2) over 3 Grow name(s); 4 pair(s): 1 linked, 1 clear, "
                    "2 unmeasured; histories fetched 1, failed 0")
    assert L.links_log_line(None, {}) == "room links: nothing to add"
    assert L.links_log_line(names, {}, 0, 2, "RuntimeError: boom") == (
        "room links: FAILED (RuntimeError: boom) -- every pair read linked")
    assert L.links_log_line("junk", None).startswith("room links:")
    assert L.links_log_line({"extra": 5, "pairs": 5, "base": 5}, 5, "x", "y").startswith("room links:")

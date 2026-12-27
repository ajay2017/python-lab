"""BuyWindowSplit Part 2 C3b-2: the pure lane rules (not wired).

Grow Today's risk holds veto a lane buy (`grow_vetoes`, after the day holds), the 09:45 race guard
(an ok record counts once the scan heartbeat has caught up), the helpers the Home wiring will call
(`emailed_open`, `lane_held_set`, `scan_row`, `merge_brief`, `pacing_override`), `postpass` never
offering a lane name bought today, and `_gt_result`'s lane wording.
"""
import copy
import datetime
import json
import pathlib

import pandas as pd
import pytest

from stock_analyzer import budget_view as bv
from stock_analyzer import daily_budget as dbud
from stock_analyzer import group_cap_surfaces, redeploy_buy_check, trend_hold
from stock_analyzer import watchlist_lane as wl
from tests import test_watchlist_lane_budget as B
from tests import test_watchlist_lane_decide as D

pytestmark = pytest.mark.fast

GOLDEN = pathlib.Path(__file__).resolve().parent / "fixtures" / "grow_today_golden.json"
_ALL_CLASSES = (set(wl.OWN_KEYS) | set(wl.VETO_KEYS) | set(wl.PACING_KEYS)
                | set(wl.LANE_DECIDES_KEYS) | set(wl.IGNORED_KEYS))


def _full_grow(**over):
    """A grow that carries every always-present hold list (and no group keys)."""
    return D._grow(**over)


def _veto_grow(key, *tickers):
    g = _full_grow()
    if key in wl._GROUP_VETO_KEYS:
        g["group_cap"] = {"state": "ok", "as_of": None}
        for k in wl._GROUP_VETO_KEYS:
            g[k] = []
    g[key] = [{"ticker": t} for t in tickers]
    return g


def _golden_grows():
    data = json.loads(GOLDEN.read_text(encoding="utf-8"))
    return data


# ═════════════════ the classification ═════════════════
def test_the_grow_pick_hold_buckets_are_a_subset_of_the_veto_keys():
    assert set(redeploy_buy_check._GROW_PICK_HOLD_BUCKETS) <= set(wl.VETO_KEYS)
    for extra in ("composite_skipped", "etf_screened_out", "trend_held_picks"):
        assert extra in wl.VETO_KEYS


def test_the_classes_do_not_overlap():
    groups = [wl.OWN_KEYS, wl.VETO_KEYS, wl.PACING_KEYS, wl.LANE_DECIDES_KEYS, wl.IGNORED_KEYS]
    flat = [k for g in groups for k in g]
    assert len(flat) == len(set(flat))
    assert wl.PACING_KEYS == ("overflow_picks",)
    assert wl.LANE_DECIDES_KEYS == ("composite_unavailable",)


def test_every_list_valued_key_of_the_golden_grow_is_classified():
    data = _golden_grows()
    assert data
    unclassified = {}
    for name, grow in data.items():
        for k, v in grow.items():
            if isinstance(v, list) and k not in _ALL_CLASSES:
                unclassified.setdefault(k, name)
    assert not unclassified, f"classify these Grow Today list keys in watchlist_lane: {unclassified}"


def test_every_always_present_key_is_in_every_golden_scenario():
    for name, grow in _golden_grows().items():
        for k in wl._ALWAYS_KEYS:
            if k == "trend_held_picks":
                continue              # set by `trend_hold.apply_to_grow`, a later pass than the golden
            assert isinstance(grow.get(k), list), (name, k)


def _home_chain(grow, read):
    """The Home brief's final passes, in `daily_briefing` order (~6055-6067): the trend pass, then,
    when a group read is wired, the group cap, the overflow hold, the room links and the greyed-card
    annotation."""
    held_prices: dict = {}
    g = trend_hold.apply_to_grow(grow, None, add_prices=held_prices)
    if read is None:                       # `group_read` None = not wired: no group pass at all
        return g
    g = group_cap_surfaces.apply_grow_safely(g, read, {}, held_prices)
    g = group_cap_surfaces.hold_overflow(g, read, {})
    g = group_cap_surfaces.attach_room_links(g, read, {}, datetime.date(2026, 10, 15))
    return group_cap_surfaces.annotate_trend_held(g, read, {})


def test_the_full_home_chain_on_a_non_held_day_adds_only_classified_keys_and_the_holds_veto():
    grow = _golden_grows()["bull__multi_mixed"]
    assert grow["entry_hold"] is None and grow["tone"] == "bull" and grow["new_picks"]
    # a group read that ACTUALLY holds something: an unread read holds every pick and add
    # (`group_held_picks`) and every overflow name (`group_held_other`)
    g = _home_chain(grow, {"state": "unread", "reason": "the group check didn't complete"})
    assert g["group_held_picks"] and g["group_held_other"] and g["new_picks"] == []
    for k, v in g.items():
        if isinstance(v, list):
            assert k in _ALL_CLASSES, k
    held = {str(i["ticker"]).upper() for k in ("group_held_picks", "group_held_other")
            for i in g[k]}
    v = wl.grow_vetoes(g)
    assert held and held <= v
    # the macro / news / earnings holds of the same grow veto alongside
    assert {str(i["ticker"]).upper() for k in ("news_skipped", "earnings_waiting")
            for i in grow[k]} <= v
    # the overflow name moved to the group hold is vetoed; one a group pass left alone is only pacing
    clear = _home_chain(grow, None)
    assert "group_held_other" not in clear
    assert wl.grow_vetoes(clear) is not None
    ovf = {str(i["ticker"]).upper() for i in grow["overflow_picks"]}
    assert ovf and not (ovf & wl.grow_vetoes(clear))


def test_the_full_home_chain_on_every_non_held_scenario_reads():
    for name, grow in _golden_grows().items():
        for read in (None, {"state": "unread", "reason": "x"}):
            g = _home_chain(grow, read)
            assert isinstance(wl.grow_vetoes(g), set), (name, read)
            for k, v in g.items():
                if isinstance(v, list):
                    assert k in _ALL_CLASSES, (name, k)


def test_a_golden_grow_with_the_trend_key_reads_for_every_scenario():
    for name, grow in _golden_grows().items():
        g = dict(grow, trend_held_picks=[])
        assert isinstance(wl.grow_vetoes(g), set), name


# ═════════════════ grow_vetoes ═════════════════
@pytest.mark.parametrize("key", wl.VETO_KEYS)
def test_every_veto_key_vetoes_its_tickers(key):
    assert wl.grow_vetoes(_veto_grow(key, "aaa", " Bbb ")) == {"AAA", "BBB"}


@pytest.mark.parametrize("key", list(wl.PACING_KEYS) + list(wl.LANE_DECIDES_KEYS)
                         + ["unevaluated_leads", "trend_held_other", "entry_held_adds"])
def test_pacing_lane_decides_and_ignored_lists_never_veto(key):
    g = _full_grow()
    g[key] = [{"ticker": "AAA"}]
    assert wl.grow_vetoes(g) == set()


@pytest.mark.parametrize("key", wl._ALWAYS_KEYS)
def test_a_missing_or_non_list_always_present_key_is_unread(key):
    g = _full_grow()
    del g[key]
    assert wl.grow_vetoes(g) is None
    for bad in (None, {}, "x", (), 5):
        g = _full_grow()
        g[key] = bad
        assert wl.grow_vetoes(g) is None


def test_group_keys_are_conditional_on_the_group_pass():
    # no group pass (no marker, no keys): a normal day
    assert wl.grow_vetoes(_full_grow()) == set()
    # the pass ran: all three must be there
    g = _veto_grow("group_held_picks", "AAA")
    assert wl.grow_vetoes(g) == {"AAA"}
    for k in wl._GROUP_VETO_KEYS:
        g2 = _veto_grow("group_held_picks", "AAA")
        del g2[k]
        assert wl.grow_vetoes(g2) is None
    # a present group key that isn't a list is unread, with or without the marker
    for marker in (True, False):
        g3 = _full_grow(group_held_other="junk")
        if marker:
            g3["group_cap"] = {}
        assert wl.grow_vetoes(g3) is None


def test_an_unreadable_veto_item_is_unread_never_an_empty_set():
    for item in (None, "AAA", 5, {}, {"ticker": ""}, {"ticker": None}, {"name": "AAA"}):
        g = _full_grow(news_skipped=[item])
        assert wl.grow_vetoes(g) is None


def test_a_grow_that_is_not_a_dict_is_unread():
    for g in (None, [], "x", 5):
        assert wl.grow_vetoes(g) is None


# ═════════════════ decide: the veto ═════════════════
@pytest.mark.parametrize("key", wl.VETO_KEYS)
def test_a_vetoed_unemailed_name_appears_nowhere_in_the_lane(key):
    cards = {"NVDA": D._card("NVDA"), "AMD": D._card("AMD")}
    rec = D._record(D._payload(ready=("NVDA", "AMD")))
    r = D._decide(rec, cards=cards, grow=_veto_grow(key, "nvda"))
    assert r["state"] == "ok"
    assert D._tks(r) == ["AMD"]
    for lst in ("withdrawn", "no_decision", "cooled"):
        assert "NVDA" not in D._tks(r, lst)
    assert "NVDA" not in r["lane_tickers"]


def test_a_vetoed_unemailed_name_with_a_non_buy_card_is_not_cooled_or_no_decision():
    cards = {"NVDA": D._card("NVDA", action="WAIT"), "AMD": D._card("AMD", action="WAIT")}
    rec = D._record(D._payload(ready=("NVDA", "AMD")))
    r = D._decide(rec, cards=cards, grow=_veto_grow("sector_blocked_picks", "NVDA"))
    assert D._tks(r, "cooled") == ["AMD"]
    assert r["no_decision"] == [] and r["withdrawn"] == []
    # no card at all: not no_decision either
    r2 = D._decide(rec, cards={}, grow=_veto_grow("sector_blocked_picks", "NVDA"))
    assert D._tks(r2, "no_decision") == ["AMD"]


@pytest.mark.parametrize("key", wl.VETO_KEYS)
def test_a_vetoed_emailed_name_is_withdrawn_with_the_exact_line(key):
    r = D._decide(grow=_veto_grow(key, "NVDA"), allocs={"NVDA": D._alloc(shares=7.0, dollars=700.0)})
    assert r["cards"] == [] and r["cooled"] == [] and r["no_decision"] == []
    assert len(r["withdrawn"]) == 1
    w = r["withdrawn"][0]
    assert w["line"] == ("NVDA: no longer a buy today (🏠 Grow Today holds it above). "
                         "Its 7 sh stay held.")
    assert (w["ticker"], w["reserved_shares"], w["reserved_dollars"]) == ("NVDA", 7.0, 700.0)
    assert w["action"] == wl.VETOED_ACTION


@pytest.mark.parametrize("source", ["scan:morning", "intraday"])
def test_a_vetoed_name_locked_by_another_source_is_dropped_silently(source):
    # NVDA is Ready (it reaches the lane through the record) and holds a Grow-source allocation: the
    # `scan:watchlist` withdrawn line is for the Watchlist email's names only; Grow's own row
    # already states this hold
    r = D._decide(grow=_veto_grow("news_skipped", "NVDA"),
                  allocs={"NVDA": D._alloc(shares=7.0, dollars=700.0, source=source)})
    assert r["cards"] == [] and r["withdrawn"] == [] and r["cooled"] == [] and r["no_decision"] == []
    assert "NVDA" not in r["lane_tickers"]
    # control: the same name locked by a scan:watchlist row IS withdrawn
    w = D._decide(grow=_veto_grow("news_skipped", "NVDA"),
                  allocs={"NVDA": D._alloc(shares=7.0, dollars=700.0)})
    assert D._tks(w, "withdrawn") == ["NVDA"]


def test_a_non_vetoed_name_locked_by_another_source_is_still_a_locked_card():
    r = D._decide(allocs={"NVDA": D._alloc(shares=7.0, dollars=700.0, source="scan:morning")})
    assert D._tks(r) == ["NVDA"] and r["cards"][0]["tier"] == wl.TIER_LOCKED


def test_a_vetoed_emailed_name_without_a_readable_size_keeps_its_room_line():
    for sh in (None, 0, "x"):
        r = D._decide(grow=_veto_grow("news_skipped", "NVDA"),
                      allocs={"NVDA": D._alloc(shares=sh, dollars=None)})
        assert r["withdrawn"][0]["line"] == (
            "NVDA: no longer a buy today (🏠 Grow Today holds it above). Its room stays held.")


def test_a_vetoed_emailed_name_is_withdrawn_even_when_the_record_is_unread():
    r = D._decide(wl.read_run(None, D.DAY), beat={}, grow=_veto_grow("news_skipped", "NVDA"),
                  allocs={"NVDA": D._alloc(shares=3.0)})
    assert r["state"] == "unread" and r["cards"] == []
    assert D._tks(r, "withdrawn") == ["NVDA"]


def test_overflow_and_composite_unavailable_do_not_veto():
    for key in ("overflow_picks", "composite_unavailable"):
        g = _full_grow()
        g[key] = [{"ticker": "NVDA"}]
        r = D._decide(grow=g)
        assert D._tks(r) == ["NVDA"], key


def test_the_dedupe_skips_only_veto_names_and_never_an_emailed_one():
    cards = {"AAA": D._card("AAA", action="WAIT"), "BBB": D._card("BBB", action="WAIT"),
             "EEE": D._card("EEE", action="WAIT")}
    rec = D._record(D._payload(ready=("AAA", "BBB", "EEE")))
    g = _full_grow(news_skipped=[{"ticker": "AAA"}], overflow_picks=[{"ticker": "BBB"}],
                   earnings_waiting=[{"ticker": "EEE"}])
    r = D._decide(rec, cards=cards, grow=g, allocs={"EEE": D._alloc()})
    assert D._tks(r, "cooled") == ["BBB"]                # a pacing name is NOT deduped
    assert D._tks(r, "withdrawn") == ["EEE"]             # an emailed veto name is shown, as vetoed
    assert r["withdrawn"][0]["action"] == wl.VETOED_ACTION


def test_an_unreadable_grow_hold_list_is_unread_with_no_card():
    g = _full_grow()
    del g["news_skipped"]
    r = D._decide(grow=g, allocs={"NVDA": D._alloc()})
    assert r["state"] == "unread" and r["cards"] == [] and r["banner"]
    assert "Grow Today's holds" in r["banner"]


def test_a_held_day_never_turns_unread_for_a_missing_key():
    g = {"tone": "up", "entry_hold": {"reason": "trend"}, "new_picks": [], "add_positions": []}
    assert D._decide(grow=g)["state"] == "held"
    g2 = {"tone": "bear", "entry_hold": None, "new_picks": [], "add_positions": []}
    assert D._decide(grow=g2)["state"] == "held"
    g3 = {"tone": "up", "entry_hold": None, "new_picks": [], "add_positions": []}
    assert D._decide(grow=g3)["state"] == "unread"


def test_a_closed_day_never_reads_the_grow_lists_either():
    r = D._decide(now=D._et(D.SAT, 10), today=D.SAT,
                  grow={"tone": "up", "entry_hold": None, "new_picks": [], "add_positions": []})
    assert r["state"] == "closed"


# ═════════════════ the 09:45 race guard ═════════════════
def _beat(iso):
    return {"lane": "scan", "last_run_at": iso, "status": "ok"}


def test_a_heartbeat_before_the_record_reads_not_yet_with_emailed_names_at_their_size():
    cards = {"NVDA": D._card("NVDA"), "EEE": D._card("EEE")}
    r = D._decide(beat=_beat("2026-12-23T09:45:00-05:00"), cards=cards,
                  allocs={"EEE": D._alloc(shares=4.0, dollars=400.0)})
    assert r["state"] == "not_yet" and r["banner"].startswith("Today's scan hasn't finished")
    assert D._tks(r) == ["EEE"]                                # Ready names are not offered
    assert r["cards"][0]["reserved_shares"] == 4.0 and r["cards"][0]["tier"] == wl.TIER_LOCKED


def test_a_heartbeat_equal_to_or_after_the_record_reads_ok():
    for beat in (D.AT, "2026-12-23T09:45:11-05:00", "2026-12-23T14:46:00+00:00", "2026-12-23T11:00:00-05:00"):
        assert D._decide(beat=_beat(beat))["state"] == "ok", beat


def test_a_heartbeat_from_yesterday_or_no_scan_row_reads_not_yet():
    assert D._decide(beat=_beat("2026-12-22T09:46:00-05:00"))["state"] == "not_yet"
    assert D._decide(beat={})["state"] == "not_yet"


@pytest.mark.parametrize("beat", [None, "x", 5, [], {"last_run_at": "not a time"},
                                  {"last_run_at": "junk"}, {"last_run_at": "2026-12-23T09:46:00"},
                                  {"last_run_at": None}, {"lane": "scan"}])
def test_an_ok_record_with_an_unreadable_heartbeat_is_unread_like_the_no_record_path(beat):
    cards = {"NVDA": D._card("NVDA"), "EEE": D._card("EEE")}
    allocs = {"EEE": D._alloc(shares=4.0, dollars=400.0)}
    r = D._decide(beat=beat, cards=cards, allocs=allocs)
    assert r["state"] == "unread" and r["banner"].startswith(wl._B_SCAN_UNREAD)
    assert r["banner"] == wl._B_SCAN_UNREAD + wl._KEEP       # an emailed name keeps its size
    assert D._tks(r) == ["EEE"]                              # Ready names are not offered
    c = r["cards"][0]
    assert c["tier"] == wl.TIER_LOCKED and c["emailed"] and c["reserved_shares"] == 4.0
    # the same heartbeat on the no-record path says the same thing
    no_rec = D._decide(wl.read_run({}, D.DAY), beat=beat)
    assert no_rec["state"] == "unread" and no_rec["banner"] == wl._B_SCAN_UNREAD


def test_an_unparseable_record_time_with_a_readable_heartbeat_is_unread():
    rec = D._record(D._payload())
    rec["record"]["at"] = "x"          # in-session check fails first: a forced / unreadable time
    r = D._decide(rec)
    assert r["state"] == "unread"
    assert wl._record_vs_heartbeat({"at": "x"}, D.BEAT, D.DAY) == "unread"
    assert wl._record_vs_heartbeat({"at": D.AT}, D.BEAT, D.DAY) == "done"
    assert wl._record_vs_heartbeat({"at": D.AT}, {}, D.DAY) == "not_yet"
    assert wl._record_vs_heartbeat({"at": D.AT}, None, D.DAY) == "unread"


def test_the_edt_1045_rerun_waits_for_its_own_heartbeat():
    d = datetime.date(2027, 3, 15)
    rec = D._record(D._payload(), day=d, at="2027-03-15T10:45:10-04:00")
    now = D._et(d, 10, 50)
    early = wl.decide(rec, d, now, _beat("2027-03-15T09:46:00-04:00"), {"NVDA": D._card("NVDA")},
                      _full_grow(), set(), set(), {})
    late = wl.decide(rec, d, now, _beat("2027-03-15T10:46:00-04:00"), {"NVDA": D._card("NVDA")},
                     _full_grow(), set(), set(), {})
    assert early["state"] == "not_yet" and late["state"] == "ok"


# ═════════════════ the helpers ═════════════════
def test_emailed_open_lists_unreleased_watchlist_rows_not_held_or_sold():
    allocs = {"bbb": D._alloc(), "AAA": D._alloc(), "HHH": D._alloc(), "SSS": D._alloc(),
              "REL": D._alloc(released_at="2026-12-23T15:00:00+00:00"),
              "GRO": D._alloc(source="scan:morning"), "INT": D._alloc(source="intraday")}
    assert wl.emailed_open(allocs, {"hhh"}, ["SSS"]) == ["AAA", "BBB"]
    assert wl.emailed_open({}, set(), set()) == []


def test_emailed_open_is_none_when_any_input_is_unread():
    assert wl.emailed_open(None, set(), set()) is None
    assert wl.emailed_open([], set(), set()) is None
    assert wl.emailed_open({"A": "junk"}, set(), set()) is None
    assert wl.emailed_open({}, None, set()) is None
    assert wl.emailed_open({}, set(), None) is None
    assert wl.emailed_open({}, "AAA", set()) is None
    assert wl.emailed_open({}, pd.Index(["A"]), set()) is None


def test_lane_held_set_is_the_upper_cased_union():
    assert wl.lane_held_set(["aaa", " bbb"], {"ccc": 10.0}) == {"AAA", "BBB", "CCC"}
    assert wl.lane_held_set(("A",), {}) == {"A"}
    assert wl.lane_held_set({"a"}, {"B": 1}) == {"A", "B"}
    assert wl.lane_held_set(frozenset({"a"}), {}) == {"A"}
    assert wl.lane_held_set([], {}) == set()                 # checked, nothing held (not unread)


@pytest.mark.parametrize("holdings,bought", [
    (None, {}), ([], None), (pd.Index(["A"]), {}), (pd.Series(["A"]), {}), ({"A": 1}, {}),
    ("AAA", {}), ([], ["A"]), ([], {"A"}), ([], pd.Index(["A"])), (["A", None], {}),
    (["A", 5], {}), ([], {5: 1.0}), (5, {})])
def test_lane_held_set_is_none_for_anything_unreadable(holdings, bought):
    assert wl.lane_held_set(holdings, bought) is None


def test_scan_row_reads_the_heartbeat_store_shape():
    rows = [{"lane": "premarket", "last_run_at": "x"},
            {"lane": "scan", "last_run_at": "2026-12-23T09:46:00-05:00", "status": "ok"}]
    assert wl.scan_row(rows)["last_run_at"] == "2026-12-23T09:46:00-05:00"
    assert wl.scan_row([rows[0]]) == {}                      # read, no scan row
    assert wl.scan_row([]) == {}
    assert wl.scan_row(None) is None
    for bad in ("x", {}, 5, ()):
        assert wl.scan_row(bad) is None
    assert wl.scan_row([rows[1], dict(rows[1])]) is None     # two scan rows: which is current?
    assert wl.scan_row([None, 5, rows[1]]) == rows[1]


def _brief_with_grow():
    return {"act_today": [{"ticker": "X"}], "grow_today": _full_grow(new_picks=[{"ticker": "P"}])}


def test_merge_brief_replaces_grow_today_with_the_merged_lane_and_never_mutates():
    brief = _brief_with_grow()
    lane = B._lane([B._lcard("LLL", 70, shares=1)])
    snap = copy.deepcopy((brief, lane))
    out = wl.merge_brief(brief, lane, lambda p, s, lo, hi: {"shares": 9})
    assert (brief, lane) == snap
    assert out is not brief and out["grow_today"] is not brief["grow_today"]
    assert "watchlist_lane" not in brief["grow_today"]
    assert out["act_today"] == brief["act_today"]
    assert out["grow_today"]["new_picks"] == brief["grow_today"]["new_picks"]
    assert out["grow_today"]["watchlist_lane"]["cards"][0]["ticker"] == "LLL"
    assert out["grow_today"]["watchlist_lane"]["cards"][0]["sizing"] == {"shares": 9} or \
        out["grow_today"]["watchlist_lane"]["cards"][0]["sizing"]["shares"] == 1
    assert out["grow_today"] == wl.merge(brief["grow_today"], lane, lambda p, s, lo, hi: {"shares": 9})


def test_merge_brief_returns_an_offline_or_unusable_brief_unchanged():
    lane = B._lane([])
    for brief in (None, "offline", 5, [], {}, {"grow_today": None}, {"grow_today": "x"},
                  {"grow_today": []}):
        assert wl.merge_brief(brief, lane) is brief
    brief = _brief_with_grow()
    assert wl.merge_brief(brief, None) is brief               # the lane isn't wired


def test_merge_brief_with_a_malformed_lane_merges_an_unread_lane():
    out = wl.merge_brief(_brief_with_grow(), "junk")
    assert out["grow_today"]["watchlist_lane"]["state"] == wl.STATE_UNREAD


def test_pacing_override_names_a_sized_card_whatever_the_lane_state():
    sized = {"ticker": "LLL", "sizing": {"shares": 3}}
    ok = {"state": "ok", "cards": [sized, {"ticker": "NO", "sizing": {"budget_exhausted": True}},
                                   {"ticker": "Z", "sizing": {"shares": 0}}, {"ticker": "N"}]}
    assert wl.pacing_override("lll", ok) == "📋 A buy in the Watchlist lane below"
    assert wl.pacing_override(" LLL ", ok) == wl.PACING_OVERRIDE_TEXT
    for tk in ("NO", "Z", "N", "ABSENT", "", None):
        assert wl.pacing_override(tk, ok) is None
    # not_yet / unread still card (and the budget sizes) the emailed names: the pacing row must agree
    for state in ("not_yet", "unread"):
        assert wl.pacing_override("LLL", dict(ok, state=state)) == wl.PACING_OVERRIDE_TEXT
    # held / closed carry no cards, so there is nothing to override
    for state in ("held", "closed"):
        assert wl.pacing_override("LLL", {"state": state, "cards": []}) is None
        assert wl.pacing_override("LLL", {"state": state}) is None
    for lane in (None, "x", {}, {"state": "ok"}, {"state": "ok", "cards": "x"}):
        assert wl.pacing_override("LLL", lane) is None


# ═════════════════ budget_view.postpass: a lane name bought today ═════════════════
def test_postpass_never_offers_a_lane_name_bought_today():
    trades = pd.DataFrame([["2026-10-16T13:00:00+00:00", "BUY", "LLL", 5, 100.0]], columns=B._COLS)
    brief = B._brief([B._pick("G", 60)], lane=B._lane([B._lcard("LLL", 90, tier=wl.TIER_LOCKED),
                                                       B._lcard("MMM", 70)]))
    snap = copy.deepcopy(brief)
    out = B._post(brief, allocs={"LLL": {"shares": 10, "dollars": 1000.0}}, trades=trades)
    assert brief == snap
    per = B._per(out)
    assert "LLL" not in per                                    # never offered to allocate
    assert per["MMM"]["status"] in (dbud.SIZED, dbud.BUDGET_PARTIAL)
    assert out["cache"]["lane_tickers"] == ["MMM"]
    # its raw F-255 size never leaves unbudgeted (the fail-closed sweep)
    sz = B._lane_card(out, "LLL")["sizing"]
    assert "shares" not in sz and sz.get("budget_unknown") is True


def test_postpass_with_nothing_bought_today_is_unchanged():
    brief = B._brief([B._pick("G", 60)], lane=B._lane([B._lcard("MMM", 70)]))
    assert bv._without_logged_lane(brief["grow_today"], {}) is brief["grow_today"]
    assert bv._without_logged_lane(brief["grow_today"], None) is brief["grow_today"]
    assert bv._without_logged_lane(brief["grow_today"], {"OTHER": 1.0}) is brief["grow_today"]
    assert bv._without_logged_lane({"new_picks": []}, {"MMM": 1.0}) == {"new_picks": []}


# ═════════════════ budget_view._gt_result: the lane wording ═════════════════
def _ps(n=24):
    return {"shares": n, "total_cost": n * 100.0, "stop": 94.0, "uncapped_shares": n}


def _entry(status=dbud.SIZED, shares=10, **kw):
    return dict({"status": status, "shares": shares}, **kw)


def test_gt_result_lane_texts():
    assert bv.LANE_SIZED_NOTE == "Sized in Grow Today's 📋 Watchlist lane — see 🏠 Home"
    assert bv.LANE_MIRROR_NOTE == "Same size as today's Watchlist-lane card — see 🏠 Home"
    r = bv._gt_result(_ps(), _entry(), False, False, lane=True)
    assert r["note"] == bv.LANE_SIZED_NOTE and r["status"] == "grow_today"
    r = bv._gt_result(_ps(24), _entry(shares=10), False, True, lane=True)
    assert r["note"] == bv.LANE_MIRROR_NOTE and r["ps"]["shares"] == 10
    r = bv._gt_result(_ps(6), _entry(shares=10), False, True, lane=True)
    assert r["note"] == ("Buy 6: 🏠 Home's 📋 From your Watchlist block sized 10 at its price; "
                         "at today's price the size limits allow 6.")
    r = bv._gt_result(_ps(), _entry(dbud.BUDGET_EXHAUSTED, shares=None), False, False, lane=True)
    assert r["note"].startswith(bv.LANE_UNSIZED_PREFIX) and "Grow Today today" not in r["note"]
    r = bv._gt_result(_ps(), _entry(dbud.BUDGET_UNKNOWN, shares=None, reason="why"), False, False,
                      lane=True)
    assert r["note"].startswith(bv.LANE_UNSIZED_PREFIX)


@pytest.mark.parametrize("status,shares,mirror,ps", [
    (dbud.SIZED, 10, False, 24), (dbud.SIZED, 10, True, 24), (dbud.BUDGET_PARTIAL, 10, True, 6),
    (dbud.BUDGET_RESERVED, 10, True, 24), (dbud.BUDGET_EXHAUSTED, None, False, 24),
    (dbud.BUDGET_EXHAUSTED, None, True, 24), (dbud.BUDGET_UNKNOWN, None, False, 24),
    (dbud.BUDGET_UNKNOWN, None, True, 24), (dbud.PASSTHROUGH, None, True, 24), (None, None, True, 24)])
def test_gt_result_lane_false_is_byte_identical(status, shares, mirror, ps):
    entry = {"status": status, "shares": shares, "reason": "r"} if status else None
    default = bv._gt_result(_ps(ps), entry, False, mirror)
    assert bv._gt_result(_ps(ps), entry, False, mirror, lane=False) == default
    assert "Watchlist lane" not in json.dumps(default, default=str)


def test_plan_words_a_lane_ticker_as_the_lanes_and_a_grow_ticker_as_grow_todays():
    cache = B._published(B._brief([B._pick("AAA", 80)], lane=B._lane([B._lcard("LLL", 90)])))
    for mirror in (False, True):
        res = bv.plan_downstream(B.INPUTS, B.NO_TRADES, {}, cache, B.TODAY, B.NOW,
                                 [B._ask("LLL", 24), B._ask("AAA", 24)], mirror_gt=mirror)
        lane_note, grow_note = res["results"]["LLL"]["note"], res["results"]["AAA"]["note"]
        assert "Watchlist lane" in lane_note or "Watchlist-lane" in lane_note
        assert "Watchlist" not in grow_note and "Grow Today" in grow_note
    res = bv.plan_downstream(B.INPUTS, B.NO_TRADES, {}, cache, B.TODAY, B.NOW,
                             [B._ask("LLL", 24)], mirror_gt=False)
    assert res["results"]["LLL"]["note"] == bv.LANE_SIZED_NOTE


# ═════════════════ the price-dispute class (agreed with lane A 2026-12-25) ═════════════════
def test_price_dispute_is_a_held_call_not_an_abstention():
    assert "price_dispute" not in wl._ABSTAIN_HOLD
    assert "price_dispute" not in wl._ABSTAIN_SUPPRESSION
    card = D._card("NVDA", action="ENTRY_HELD", hold_kind="price_dispute",
                   hold_reason="Price Unconfirmed, Held Today")
    assert wl._is_abstention(card) is False


def test_a_price_disputed_emailed_name_is_withdrawn_and_an_unemailed_one_is_cooled():
    card = D._card("NVDA", action="ENTRY_HELD", hold_kind="price_dispute",
                   hold_reason="Price Unconfirmed, Held Today")
    r = D._decide(cards={"NVDA": card}, allocs={"NVDA": D._alloc(shares=5.0)})
    assert D._tks(r, "withdrawn") == ["NVDA"] and r["no_decision"] == [] and r["cooled"] == []
    assert "no longer a buy today (Price Unconfirmed, Held Today)" in r["withdrawn"][0]["line"]
    r = D._decide(cards={"NVDA": card})
    assert D._tks(r, "cooled") == ["NVDA"] and r["no_decision"] == [] and r["withdrawn"] == []

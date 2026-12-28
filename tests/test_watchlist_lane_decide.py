"""BuyWindowSplit Part 2 C3a-1: `watchlist_lane.decide`, the pure lane decision (not wired).

Every state, the session boundaries (09:29 / 09:30, a Saturday, a holiday, the half-day close),
the day holds, emailed names (withdrawn / no decision / kept sized when the record is unread), the
R3 release, the drop list, tiers and order, and "malformed input never raises, never an all-clear".
The run record is built through the real codec (`build_run` -> `encode_run` -> `read_run`).
"""
import copy
import itertools
from datetime import date, datetime

import pytest

from stock_analyzer import watchlist_lane as wl
from stock_analyzer.market_time import ET

pytestmark = pytest.mark.fast

DAY = date(2026, 12, 23)          # a Wednesday, a full session
HALF = date(2026, 12, 24)         # Christmas Eve: closes 13:00
SAT = date(2026, 12, 26)
HOLIDAY = date(2026, 12, 25)
AT = "2026-12-23T09:45:10-05:00"
BEAT = {"lane": "scan", "last_run_at": "2026-12-23T09:46:00-05:00", "status": "ok"}


def _et(d, h, m=0):
    return ET.localize(datetime(d.year, d.month, d.day, h, m))


NOW = _et(DAY, 10, 0)


def _payload(ready=("NVDA",), still=(), etf=(), go=(), **over):
    p = {"entries": [{"ticker": t, "score": 70.0} for t in ready],
         "still_ready": [{"ticker": t, "score": 66.0} for t in still],
         "trend_held": [], "scanner_go_ready": list(go),
         "asset_types": {t: "etf" for t in etf},
         "entries_unchecked": [], "reason": None}
    p.update(over)
    return p


def _record(payload=None, day=DAY, at=AT, crashed=False, stored_day=None):
    rec = wl.build_run(_payload() if payload is None else payload, crashed,
                       day=stored_day or day, at_iso=at)
    return wl.read_run({"last_fingerprint": wl.encode_run(rec)}, day)


def _card(tk, action="ENTER_NOW", score=70.0, **kw):
    c = {"ticker": tk, "action": action, "score": score, "price": 100.0}
    c.update(kw)
    return c


def _alloc(shares=5.0, dollars=500.0, source=wl.WATCHLIST_SOURCE, released_at=None):
    return {"shares": shares, "dollars": dollars, "source": source,
            "created_at": "2026-12-23T14:45:20+00:00", "released_at": released_at}


def _grow(**over):
    g = {"tone": "up", "entry_hold": None, "new_picks": [], "add_positions": [],
         **{k: [] for k in wl._ALWAYS_KEYS}}      # C3b-2: the always-present Grow hold lists
    g.update(over)
    return g


def _decide(record=None, *, now=NOW, today=DAY, beat=BEAT, cards=None, grow=None, held=(),
            sold=(), allocs=None):
    return wl.decide(_record() if record is None else record, today, now, beat,
                     {"NVDA": _card("NVDA")} if cards is None else cards,
                     _grow() if grow is None else grow, set(held), set(sold),
                     {} if allocs is None else allocs)


def _tks(res, key="cards"):
    return [c["ticker"] for c in res[key]]


# ═════════════════ ok ═════════════════
def test_ok_sizes_an_enter_now_card_with_no_banner():
    r = _decide()
    assert r["state"] == "ok" and r["banner"] is None
    assert _tks(r) == ["NVDA"] and r["lane_tickers"] == ["NVDA"]
    c = r["cards"][0]
    assert c["tier"] == wl.TIER_STILL_READY and c["tier_name"] == "still_ready"
    assert c["emailed"] is False and c["reserved_shares"] is None and c["is_etf"] is False


def test_checked_empty_ready_set_is_ok_and_empty():
    r = _decide(_record(_payload(ready=())), cards={})
    assert r["state"] == "ok" and r["cards"] == [] and r["no_decision"] == []


def test_card_fields_pass_through():
    stamped = _card("NVDA", group_room={"x": 1}, sector="Technology", sector_exempt=True)
    c = _decide(cards={"NVDA": stamped})["cards"][0]
    assert c["group_room"] == {"x": 1} and c["sector"] == "Technology"
    assert c["sector_exempt"] is True and c["is_etf"] is True
    assert "tier" not in stamped                      # the caller's card is never mutated


def test_cards_may_be_a_list():
    assert _tks(_decide(cards=[_card("NVDA")])) == ["NVDA"]


# ═════════════════ closed (Q-F) ═════════════════
def test_0929_is_not_sized_and_0930_is_sized():
    at = "2026-12-23T09:30:00-05:00"
    rec = _record(at=at)
    before = _decide(rec, now=_et(DAY, 9, 29))
    assert before["state"] == "closed" and before["cards"] == [] and before["lane_tickers"] == []
    assert before["banner"] == "No Watchlist name is sized before the 9:30 AM ET open."
    assert _decide(rec, now=_et(DAY, 9, 30))["state"] == "ok"
    assert _tks(_decide(rec, now=_et(DAY, 9, 30))) == ["NVDA"]


@pytest.mark.parametrize("d", [SAT, HOLIDAY])
def test_a_weekend_or_holiday_is_closed(d):
    r = _decide(_record(day=d, at=f"{d.isoformat()}T10:00:00-05:00"), now=_et(d, 11), today=d)
    assert r["state"] == "closed" and r["cards"] == []
    assert r["banner"] == "No Watchlist name is sized today: the market is closed."


def test_after_the_close_is_closed():
    r = _decide(now=_et(DAY, 16, 0))
    assert r["state"] == "closed" and r["cards"] == []
    assert r["banner"] == "No Watchlist name is sized after the close."


def test_a_half_day_closes_at_1300():
    at = "2026-12-24T09:45:10-05:00"
    rec = _record(day=HALF, at=at)
    beat = {"last_run_at": "2026-12-24T09:46:00-05:00"}
    ok = _decide(rec, now=_et(HALF, 12, 59), today=HALF, beat=beat)
    late = _decide(rec, now=_et(HALF, 13, 0), today=HALF, beat=beat)
    assert ok["state"] == "ok" and _tks(ok) == ["NVDA"]
    assert late["state"] == "closed" and late["cards"] == []


def test_closed_sizes_even_an_emailed_name():
    r = _decide(now=_et(DAY, 16, 30), allocs={"NVDA": _alloc()})
    assert r["state"] == "closed" and r["cards"] == [] and r["withdrawn"] == []


# ═════════════════ held (day-level) ═════════════════
def test_a_bear_day_is_held_with_no_size():
    r = _decide(grow=_grow(tone="bear"), allocs={"NVDA": _alloc()})
    assert r["state"] == "held" and r["cards"] == []
    assert r["banner"] == ("Holding new buys (the S&P 500 is down 0.5% or more in its latest session): no Watchlist "
                           "name is sized.")


def test_an_entry_hold_is_held_and_quotes_its_reason():
    hold = {"check": "tone_not_today", "reason": "the market read is from the last session."}
    r = _decide(grow=_grow(entry_hold=hold))
    assert r["state"] == "held" and r["cards"] == []
    assert r["banner"] == ("Holding new buys (the market read is from the last session): "
                           "no Watchlist name is sized.")


def test_an_entry_hold_without_a_reason_still_holds():
    r = _decide(grow=_grow(entry_hold={"check": "tone_unread"}))
    assert r["state"] == "held" and "an entry check holds the day" in r["banner"]


# ═════════════════ not_yet / unread: the scan and the record ═════════════════
def test_no_record_and_no_heartbeat_today_is_not_yet():
    nr = wl.read_run({}, DAY)
    r = _decide(nr, beat={})
    assert nr["status"] == "no_record"
    assert r["state"] == "not_yet" and r["cards"] == []
    assert r["banner"].startswith("Today's scan hasn't finished its Watchlist check yet")


def test_other_day_record_with_yesterdays_heartbeat_is_not_yet():
    old = _record(day=DAY, stored_day=date(2026, 12, 22))
    assert old["status"] == "other_day"
    beat = {"last_run_at": "2026-12-22T09:46:00-05:00"}
    assert _decide(old, beat=beat)["state"] == "not_yet"


def test_a_forced_preopen_heartbeat_is_not_todays_scan():
    beat = {"last_run_at": "2026-12-23T07:00:00-05:00"}
    assert _decide(wl.read_run({}, DAY), beat=beat)["state"] == "not_yet"


def test_heartbeat_today_but_no_record_is_unread_not_checked():
    r = _decide(wl.read_run({}, DAY))
    assert r["state"] == "unread" and r["cards"] == []
    assert r["banner"] == ("No decision on Watchlist buys: today's scan ran but did not check "
                           "the Watchlist.")
    # a UTC-stamped heartbeat reads the same (09:46 ET)
    utc = {"last_run_at": "2026-12-23T14:46:00+00:00"}
    assert _decide(wl.read_run({}, DAY), beat=utc)["banner"] == r["banner"]


def test_an_unreadable_heartbeat_with_no_record_is_unread():
    for beat in (None, {"last_run_at": "not a time"}, {"last_run_at": "2026-12-23T09:46:00"}, "x"):
        r = _decide(wl.read_run({}, DAY), beat=beat)
        assert r["state"] == "unread"
        assert r["banner"] == ("No decision on Watchlist buys: whether today's scan has run "
                               "couldn't be read.")


def test_offline_is_unread_and_differs_from_no_row():
    off = _decide(wl.read_run(None, DAY), beat={})
    nor = _decide(wl.read_run({}, DAY), beat={})
    assert off["state"] == "unread" and nor["state"] == "not_yet"
    assert off["banner"] == ("No decision on Watchlist buys: today's Watchlist check couldn't "
                             "be loaded (the database is offline).")


def test_an_undecodable_row_is_unread():
    rec = wl.read_run({"last_fingerprint": "{not json"}, DAY)
    assert rec["status"] == "unreadable"
    r = _decide(rec)
    assert r["state"] == "unread" and "stored in a form that couldn't be read" in r["banner"]


@pytest.mark.parametrize("payload,crashed", [
    (None, True), (_payload(entries_unchecked=["x"]), False),
    ({"reason": "db_unavailable", "entries": None}, False)])
def test_an_unfinished_run_is_unread(payload, crashed):
    r = _decide(_record(payload, crashed=crashed))
    assert r["state"] == "unread"
    assert r["banner"] == ("No decision on Watchlist buys: today's scan couldn't finish its "
                           "Watchlist check.")


def test_a_forced_run_outside_the_session_is_unread():
    rec = _record(at="2026-12-23T06:50:00-05:00")
    r = _decide(rec)
    assert r["state"] == "unread" and r["cards"] == []
    assert "manual run outside the session" in r["banner"]
    # an unreadable / naive `at` fails the same way
    assert _decide(_record(at="2026-12-23T09:45:10"))["state"] == "unread"
    assert _decide(_record(at=None))["state"] == "unread"


def test_the_record_day_must_match_today():
    rec = _record()
    rec["record"] = dict(rec["record"], day="2026-12-22")
    assert _decide(rec)["state"] == "unread"


def test_a_malformed_ready_item_is_unread_not_dropped():
    rec = _record()
    rec["record"] = dict(rec["record"], ready=[{"ticker": "NVDA"}, "junk"])
    r = _decide(rec)
    assert r["state"] == "unread" and r["cards"] == []


# ═════════════════ emailed names ═════════════════
def test_an_emailed_name_renders_with_its_reserved_size_when_the_record_is_unread():
    for rec, beat in ((wl.read_run(None, DAY), {}), (wl.read_run({}, DAY), {}),
                      (wl.read_run({}, DAY), BEAT)):
        r = _decide(rec, beat=beat, allocs={"NVDA": _alloc(shares=7.0, dollars=700.0)})
        c = r["cards"][0]
        assert r["state"] in ("unread", "not_yet") and _tks(r) == ["NVDA"]
        assert c["emailed"] is True and c["reserved_shares"] == 7.0 and c["reserved_dollars"] == 700.0
        assert c["tier"] == wl.TIER_LOCKED and c["tier_name"] == "locked"
        assert r["banner"].endswith("Names already emailed with a size keep it.")


def test_an_emailed_name_missing_from_the_record_is_still_the_lanes():
    # the EDT 10:45 overwrite dropped it from `ready`; the allocation keeps it
    r = _decide(_record(_payload(ready=("AAPL",))), cards={"AAPL": _card("AAPL"),
                                                           "NVDA": _card("NVDA")},
                allocs={"NVDA": _alloc()})
    assert _tks(r) == ["NVDA", "AAPL"]
    assert [c["tier"] for c in r["cards"]] == [wl.TIER_LOCKED, wl.TIER_STILL_READY]


def test_an_emailed_name_no_longer_ready_is_withdrawn_with_reason_and_room():
    card = _card("NVDA", "ENTRY_HELD", hold_reason="the price ran 4 ATR above its average",
                 hold_kind="stretch")
    r = _decide(cards={"NVDA": card}, allocs={"NVDA": _alloc(shares=6.0)})
    assert r["state"] == "ok" and r["cards"] == [] and r["lane_tickers"] == []
    w = r["withdrawn"][0]
    assert w["ticker"] == "NVDA" and w["action"] == "ENTRY_HELD"
    assert w["reason"] == "the price ran 4 ATR above its average"
    assert w["reserved_shares"] == 6.0 and w["reserved_dollars"] == 500.0
    assert w["line"] == ("NVDA: no longer a buy today (the price ran 4 ATR above its average). "
                         "Its 6 sh stay held in today's budget.")
    assert "$" not in w["line"]


def test_a_withdrawn_name_without_a_hold_reason_says_its_new_call():
    r = _decide(cards={"NVDA": _card("NVDA", "NEAR_ENTRY")}, allocs={"NVDA": _alloc(shares=None)})
    w = r["withdrawn"][0]
    assert w["reason"] == "its entry call is now near entry"
    assert w["line"].endswith("Its room stays held in today's budget.")


def test_a_record_only_name_no_longer_ready_is_cooled_not_silent():
    r = _decide(cards={"NVDA": _card("NVDA", "NEAR_ENTRY")})
    assert r["cards"] == [] and r["withdrawn"] == []
    assert r["cooled"] == [{
        "ticker": "NVDA", "action": "NEAR_ENTRY", "reason": "its entry call is now near entry",
        "line": "NVDA: not a buy today (its entry call is now near entry)."}]
    assert "$" not in r["cooled"][0]["line"]


# ═════════════════ the R3 release and the drop list ═════════════════
def test_a_released_allocation_is_not_in_the_lane():
    a = {"NVDA": _alloc(released_at="2026-12-23T15:10:00+00:00")}
    r = _decide(allocs=a)                 # NVDA is also in the record's ready set
    assert r["cards"] == [] and r["withdrawn"] == [] and r["no_decision"] == []
    # released and no longer ready: not withdrawn either (it holds no room)
    r2 = _decide(cards={"NVDA": _card("NVDA", "NEAR_ENTRY")}, allocs=a)
    assert r2["withdrawn"] == [] and r2["cooled"] == []


def test_held_and_sold_today_and_grow_names_are_dropped():
    rec = _record(_payload(ready=("HELD", "SOLD", "PICK", "ADD", "KEEP")))
    cards = {t: _card(t) for t in ("HELD", "SOLD", "PICK", "ADD", "KEEP")}
    grow = _grow(new_picks=[{"ticker": "pick"}], add_positions=[{"ticker": "ADD"}])
    r = _decide(rec, cards=cards, grow=grow, held={"held"}, sold={"SOLD"})
    assert _tks(r) == ["KEEP"]


def test_an_emailed_name_now_held_or_sold_is_dropped_not_withdrawn():
    r = _decide(cards={"NVDA": _card("NVDA", "NEAR_ENTRY")}, allocs={"NVDA": _alloc()},
                held={"NVDA"})
    assert r["withdrawn"] == [] and r["cards"] == []


# ═════════════════ no decision ═════════════════
def test_a_name_with_no_card_is_no_decision_never_dropped():
    r = _decide(cards={})
    assert r["state"] == "ok" and r["cards"] == []
    nd = r["no_decision"][0]
    assert nd["ticker"] == "NVDA" and nd["emailed"] is False
    assert nd["reason"] == "no Watchlist card could be built for it today"
    assert nd["line"] == "NVDA: no decision today (no Watchlist card could be built for it today)."
    none_cards = wl.decide(_record(), DAY, NOW, BEAT, None, _grow(), set(), set(), {})
    assert none_cards["no_decision"][0]["ticker"] == "NVDA"


def test_an_emailed_name_with_no_card_is_no_decision_and_keeps_its_room():
    r = _decide(cards={}, allocs={"NVDA": _alloc(shares=4.0)})
    nd = r["no_decision"][0]
    assert nd["emailed"] is True and nd["reserved_shares"] == 4.0
    assert nd["line"].endswith("Its 4 sh stay held in today's budget.")


@pytest.mark.parametrize("card", [
    _card("NVDA", "NEAR_ENTRY", suppression_kind="fit_unknown", title="Portfolio fit couldn't run"),
    _card("NVDA", "NEAR_ENTRY", suppression_kind="group_unread"),
    _card("NVDA", "ENTRY_HELD", hold_kind="stretch_unread", hold_reason="price stretch couldn't be measured"),
    _card("NVDA", "ENTRY_HELD", hold_kind="check_failed"),
    _card("NVDA", "DATA_UNAVAILABLE"),
    _card("NVDA", "NEAR_ENTRY", suppression_kind="sector_unknown"),
    _card("NVDA", "ENTRY_HELD", hold_kind="macro_unknown_sector",
          hold_reason="sector unknown (macro check)"),
    # a cached-data fallback hold (`stale_as_of`: no gate value) is an abstention
    _card("NVDA", "ENTRY_HELD", hold_kind="stale", gate_value=None,
          hold_reason="score uses cached data from 2026-12-22"),
    {"ticker": "NVDA"},                                   # no action
    {"ticker": "NVDA", "action": 5}])
def test_an_abstention_or_unusable_card_is_no_decision_even_when_emailed(card):
    r = _decide(cards={"NVDA": card}, allocs={"NVDA": _alloc()})
    assert r["withdrawn"] == [] and r["cards"] == []
    assert [n["ticker"] for n in r["no_decision"]] == ["NVDA"]


def test_a_firm_hold_is_withdrawn_not_no_decision():
    card = _card("NVDA", "ENTRY_HELD", hold_kind="tone", hold_reason="market risk-off")
    r = _decide(cards={"NVDA": card}, allocs={"NVDA": _alloc()})
    assert [w["ticker"] for w in r["withdrawn"]] == ["NVDA"] and r["no_decision"] == []


# ═════════════════ tiers, order, ETF ═════════════════
def _three():
    rec = _record(_payload(ready=("LOW", "HIGH", "MID"), etf=("ETFX",), still=("ETFX",)))
    cards = {"LOW": _card("LOW", score=60.0), "HIGH": _card("HIGH", score=90.0),
             "MID": _card("MID", score=75.0), "ETFX": _card("ETFX", score=99.0)}
    return rec, cards


def test_locked_tier_first_then_composite_first_with_an_etf_last():
    rec, cards = _three()
    r = _decide(rec, cards=cards, allocs={"LOW": _alloc()})
    # LOW is locked (tier 0) despite the lowest score; then HIGH, MID; the ETF ranks last in its tier
    assert _tks(r) == ["LOW", "HIGH", "MID", "ETFX"]
    assert [c["tier"] for c in r["cards"]] == [-1, 1, 1, 1]
    assert wl.TIER_LOCKED < 0 < wl.TIER_STILL_READY      # Grow Today's candidates sit at 0 between
    assert r["cards"][-1]["is_etf"] is True


def test_an_etf_ranks_last_within_a_tier_even_locked():
    rec, cards = _three()
    r = _decide(rec, cards=cards, allocs={"ETFX": _alloc(), "LOW": _alloc()})
    assert _tks(r)[:2] == ["LOW", "ETFX"]


def test_the_output_is_order_invariant():
    rec, cards = _three()
    allocs = {"LOW": _alloc(), "MID": _alloc(shares=2.0)}
    base = _decide(rec, cards=cards, allocs=allocs)
    items = list(cards.items())
    arecs = list(allocs.items())
    for perm in itertools.islice(itertools.permutations(items), 6):
        for aperm in (arecs, arecs[::-1]):
            assert _decide(rec, cards=dict(perm), allocs=dict(aperm)) == base
            assert _decide(rec, cards=[c for _, c in perm], allocs=dict(aperm)) == base
    rec2 = _record(_payload(ready=("MID", "HIGH", "LOW"), etf=("ETFX",), still=("ETFX",)))
    assert _decide(rec2, cards=cards, allocs=allocs) == base


# ═════════════════ blocking inputs ═════════════════
@pytest.mark.parametrize("kw,what", [
    ({"grow": "x"}, "Grow Today's call"),
    ({"held": None}, "your holdings"),
    ({"sold": None}, "today's sales"),
    ({"allocs": None}, "today's emailed sizes")])
def test_an_unread_blocking_input_is_unread_with_no_card(kw, what):
    args = dict(allocs={"NVDA": _alloc()})
    args.update(kw)
    grow = args.pop("grow", _grow())
    held = args.pop("held", set())
    sold = args.pop("sold", set())
    allocs = args.pop("allocs")
    r = wl.decide(_record(), DAY, NOW, BEAT, {"NVDA": _card("NVDA")}, grow, held, sold, allocs)
    assert r["state"] == "unread" and r["cards"] == []
    assert r["banner"] == f"No decision on Watchlist buys: {what} couldn't be read."


def test_grow_lists_that_cant_be_read_are_unread():
    for g in (_grow(new_picks=None), _grow(add_positions="x"), _grow(new_picks=["junk"])):
        assert _decide(grow=g)["state"] == "unread"


def test_an_unreadable_clock_is_unread():
    for now in (None, "x", datetime(2026, 12, 23, 10, 0), _et(date(2026, 12, 22), 10)):
        r = _decide(now=now)
        assert r["state"] == "unread" and r["cards"] == []
        assert r["banner"] == "No decision on Watchlist buys: the market clock couldn't be read."
    assert _decide(today="2026-12-23")["state"] == "unread"
    assert _decide(today=datetime(2026, 12, 23, 10, 0))["state"] == "ok"   # a datetime reads as its date


def test_a_malformed_allocation_row_is_unread():
    assert _decide(allocs={"NVDA": "junk"})["state"] == "unread"


# ═════════════════ safety ═════════════════
def test_decide_never_raises_on_garbage_and_never_reads_ok_with_a_card():
    garbage = [None, "x", 5, [], {}, {"status": "ok"}, {"status": "ok", "record": []},
               {"status": object(), "record": object()}]
    for rec in garbage:
        for cards in (None, 5, [None, 3], {"NVDA": None}, {None: _card("NVDA")}):
            for allocs in ({}, {"NVDA": None}, {"NVDA": {"source": 5, "released_at": object()}}):
                r = wl.decide(rec, DAY, NOW, object(), cards, _grow(), set(), set(), allocs)
                assert r["state"] in {wl.STATE_UNREAD, wl.STATE_NOT_YET, wl.STATE_OK}
                assert r["cards"] == [] or r["state"] != wl.STATE_UNREAD or any(
                    c["emailed"] for c in r["cards"])
    r = wl.decide(None, None, None, None, None, None, None, None, None)
    assert r["state"] == "unread" and r["cards"] == [] and r["banner"]


def test_decide_does_not_mutate_its_inputs_or_touch_grow_tickers():
    rec, cards = _three()
    allocs = {"LOW": _alloc()}
    grow = _grow(new_picks=[{"ticker": "ZZZ"}])
    snap = copy.deepcopy((rec, cards, allocs, grow))
    r = wl.decide(rec, DAY, NOW, BEAT, cards, grow, {"AAA"}, {"BBB"}, allocs)
    assert (rec, cards, allocs, grow) == snap
    assert "grow_tickers" not in r and "grow_tickers" not in grow
    assert set(r) == {"state", "cards", "withdrawn", "no_decision", "cooled", "lane_tickers",
                      "banner"}


def test_decide_reads_no_clock_module():
    import inspect
    src = inspect.getsource(wl)
    for bad in ("datetime.now", "date.today", "utcnow", "import streamlit", "time.time("):
        assert bad not in src


# ═════════════════ the C2 carried fix: run_state ═════════════════
@pytest.mark.parametrize("go", [None, "GOGO", {"GOGO"}, 5, ("GOGO",)])
def test_a_scanner_go_ready_that_is_not_a_list_is_unchecked(go):
    p = _payload(scanner_go_ready=go)
    assert wl.run_state(p, False) == "unchecked"
    rec = wl.build_run(p, False, day=DAY, at_iso=AT)
    assert rec["state"] == "unchecked" and rec["ready"] is None
    assert wl.decode_run(wl.encode_run(rec)) is not None     # the stored record stays readable


def test_a_missing_scanner_go_ready_is_unchecked():
    p = _payload()
    del p["scanner_go_ready"]
    assert wl.run_state(p, False) == "unchecked"


def test_an_empty_scanner_go_ready_list_is_still_ok():
    assert wl.run_state(_payload(scanner_go_ready=[]), False) == "ok"


# ═════════════════ review round 1: firm vs abstaining holds ═════════════════
def test_a_fundamentals_age_hold_is_a_firm_hold_not_no_decision():
    # `stale` with a gate value is `fund_age`: the call is a firm hold, so an emailed name is withdrawn
    card = _card("NVDA", "ENTRY_HELD", hold_kind="stale", gate_value=45, gate_threshold=30,
                 hold_reason="fundamentals 45 days old")
    r = _decide(cards={"NVDA": card}, allocs={"NVDA": _alloc()})
    assert [w["ticker"] for w in r["withdrawn"]] == ["NVDA"] and r["no_decision"] == []


def test_the_abstention_kinds_match_the_sources_spelling():
    import inspect
    from stock_analyzer import entry_eligibility, watchlist_advisor
    adv, elig = inspect.getsource(watchlist_advisor), inspect.getsource(entry_eligibility)
    for kind in ("sector_unknown", "fit_unknown", "beta_unknown", "fit_unpriced"):
        assert f'"{kind}"' in adv
    assert '"DATA_UNAVAILABLE"' in adv
    for kind in ("macro_unknown_sector", "macro_unread", "stale"):
        assert f'"{kind}"' in elig


# ═════════════════ review round 1: scanner_go_ready names (Fix D) ═════════════════
def test_a_cron_go_name_home_lacks_reaches_the_lane():
    rec = _record(_payload(ready=(), go=("GOGO",)))
    r = _decide(rec, cards={"GOGO": _card("GOGO")})
    assert r["state"] == "ok" and _tks(r) == ["GOGO"]
    assert r["cards"][0]["tier"] == wl.TIER_STILL_READY


def test_a_go_name_with_no_card_is_no_decision():
    rec = _record(_payload(ready=(), go=("GOGO",)))
    r = _decide(rec, cards={})
    assert r["cards"] == [] and [n["ticker"] for n in r["no_decision"]] == ["GOGO"]


def test_a_go_name_that_is_a_grow_pick_is_dropped():
    rec = _record(_payload(ready=(), go=("GOGO", "KEEP")))
    r = _decide(rec, cards={"GOGO": _card("GOGO"), "KEEP": _card("KEEP")},
                grow=_grow(new_picks=[{"ticker": "GOGO"}]))
    assert _tks(r) == ["KEEP"]


def test_a_go_name_that_is_held_sold_or_released_is_dropped():
    rec = _record(_payload(ready=(), go=("A", "B", "C", "D")))
    cards = {t: _card(t) for t in "ABCD"}
    r = _decide(rec, cards=cards, held={"A"}, sold={"B"},
                allocs={"C": _alloc(released_at="2026-12-23T15:10:00+00:00")})
    assert _tks(r) == ["D"]


def test_a_non_string_go_item_makes_the_record_unreadable():
    rec = _record()
    rec["record"] = dict(rec["record"], scanner_go_ready=["GOGO", 5])
    r = _decide(rec)
    assert r["state"] == "unread" and r["cards"] == []
    assert "stored in a form that couldn't be read" in r["banner"]
    rec["record"] = dict(rec["record"], scanner_go_ready=None)
    assert _decide(rec)["state"] == "unread"


# ═════════════════ review round 1: a lock is any unreleased allocation ═════════════════
@pytest.mark.parametrize("source", ["scan:morning", "intraday", wl.WATCHLIST_SOURCE])
def test_any_unreleased_allocation_locks_a_ready_name(source):
    r = _decide(allocs={"NVDA": _alloc(shares=3.0, dollars=300.0, source=source)})
    c = r["cards"][0]
    assert c["tier"] == wl.TIER_LOCKED and c["tier_name"] == "locked" and c["emailed"] is True
    assert c["reserved_shares"] == 3.0 and c["reserved_dollars"] == 300.0


def test_a_released_allocation_of_any_source_still_drops_the_name():
    a = {"NVDA": _alloc(source="scan:morning", released_at="2026-12-23T15:10:00+00:00")}
    r = _decide(allocs=a)
    assert r["cards"] == [] and r["withdrawn"] == [] and r["no_decision"] == []


def test_only_an_unreleased_watchlist_row_adds_a_name():
    # a Grow Today (scan:morning) row on a name that is not in the record adds nothing
    r = _decide(cards={"NVDA": _card("NVDA"), "ZZZ": _card("ZZZ")},
                allocs={"ZZZ": _alloc(source="scan:morning")})
    assert _tks(r) == ["NVDA"]
    # a Watchlist row does add it
    r2 = _decide(cards={"NVDA": _card("NVDA"), "ZZZ": _card("ZZZ")},
                 allocs={"ZZZ": _alloc(source=wl.WATCHLIST_SOURCE)})
    assert _tks(r2) == ["ZZZ", "NVDA"]


def test_a_locked_non_watchlist_name_no_longer_ready_keeps_its_room_in_the_withdrawn_line():
    r = _decide(cards={"NVDA": _card("NVDA", "NEAR_ENTRY")},
                allocs={"NVDA": _alloc(shares=9.0, source="intraday")})
    w = r["withdrawn"][0]
    assert w["reserved_shares"] == 9.0 and "Its 9 sh stay held" in w["line"]


# ═════════════════ review round 1: reasons never read the title ═════════════════
def test_a_withdrawal_reason_is_hold_reason_then_conditions_missing_never_the_title():
    card = _card("NVDA", "NEAR_ENTRY", title="NVDA — Setup Ready, But Sector Over Cap",
                 suppression_kind="sector",
                 conditions_missing=["Sector at 36% — cap is 35%", "second"])
    r = _decide(cards={"NVDA": card}, allocs={"NVDA": _alloc(shares=5.0)})
    line = r["withdrawn"][0]["line"]
    assert r["withdrawn"][0]["reason"] == "Sector at 36% — cap is 35%"
    assert "Setup Ready" not in line and line.count("NVDA") == 1
    # hold_reason wins over conditions_missing
    card2 = dict(card, hold_reason="market risk-off")
    assert _decide(cards={"NVDA": card2}, allocs={"NVDA": _alloc()})["withdrawn"][0]["reason"] \
        == "market risk-off"
    # non-string / blank entries are skipped; with none usable the action is said in words
    card3 = _card("NVDA", "NEAR_ENTRY", title="Setup Ready", conditions_missing=[None, "", "  ", 5])
    assert _decide(cards={"NVDA": card3}, allocs={"NVDA": _alloc()})["withdrawn"][0]["reason"] \
        == "its entry call is now near entry"
    # the cooled line follows the same rule
    cool = _decide(cards={"NVDA": card})["cooled"][0]
    assert cool["reason"] == "Sector at 36% — cap is 35%"
    assert cool["line"] == "NVDA: not a buy today (Sector at 36% — cap is 35%)."


# ═════════════════ review round 1: duplicate cards ═════════════════
def test_two_cards_for_one_ticker_read_no_decision_in_either_order():
    a, b = _card("NVDA", score=70.0), _card("NVDA", "NEAR_ENTRY", score=80.0)
    r1 = _decide(cards=[a, b])
    r2 = _decide(cards=[b, a])
    assert r1 == r2 and r1["cards"] == [] and r1["cooled"] == []
    nd = r1["no_decision"][0]
    assert nd["ticker"] == "NVDA"
    assert nd["reason"] == "two different Watchlist cards were built for it today"
    # a dict whose keys collide after normalising is the same case
    r3 = _decide(cards={"NVDA": a, "nvda": b})
    assert r3["cards"] == [] and r3["no_decision"][0]["ticker"] == "NVDA"
    # a duplicate for one name leaves the other names alone
    r4 = _decide(_record(_payload(ready=("NVDA", "AAPL"))),
                 cards=[a, b, _card("AAPL")])
    assert _tks(r4) == ["AAPL"] and [n["ticker"] for n in r4["no_decision"]] == ["NVDA"]


# ═════════════════ review round 1: the Grow keys decide reads ═════════════════
def test_decide_reads_the_same_two_grow_keys_collect_candidates_reads():
    import inspect
    from stock_analyzer import budget_view
    cc, gn = inspect.getsource(budget_view.collect_candidates), inspect.getsource(wl._grow_names)
    for key in ("new_picks", "add_positions"):
        assert f'"{key}"' in cc and f'"{key}"' in gn
    grow = _grow(new_picks=[{"ticker": "pick", "composite_score": 80.0, "score": 70.0, "price": 10.0}],
                 add_positions=[{"ticker": "ADD", "score": 75.0, "price": 20.0}])
    assert wl._grow_names(grow) == {c["ticker"] for c in budget_view.collect_candidates(grow)}
    assert wl._grow_names(grow) == {"PICK", "ADD"}


# ═════════════════ review round 1: the time matrix (DST) ═════════════════
@pytest.mark.parametrize("d,off", [
    (date(2026, 11, 2), "-05:00"),     # first EST session after the fall-back
    (date(2027, 3, 8), "-05:00"),      # the Monday before the spring-forward: still EST
    (date(2027, 3, 15), "-04:00"),     # first EDT session (DST starts Sun 2027-03-14)
])
def test_a_record_and_heartbeat_read_ok_on_both_sides_of_a_dst_change(d, off):
    iso = d.isoformat()
    rec = _record(day=d, at=f"{iso}T09:45:10{off}")
    beat = {"last_run_at": f"{iso}T09:46:00{off}"}
    r = _decide(rec, now=_et(d, 10, 0), today=d, beat=beat)
    assert r["state"] == "ok" and _tks(r) == ["NVDA"]
    # the same wall-clock 09:29 / 09:30 boundary holds on the day
    ok_rec = _record(day=d, at=f"{iso}T09:30:00{off}")
    assert _decide(ok_rec, now=_et(d, 9, 29), today=d, beat=beat)["state"] == "closed"
    assert _decide(ok_rec, now=_et(d, 9, 30), today=d, beat=beat)["state"] == "ok"
    # a record stamped 09:15 local (before the open) is a manual run, on either side of the change
    early = _record(day=d, at=f"{iso}T09:15:00{off}")
    assert _decide(early, now=_et(d, 10, 0), today=d, beat=beat)["state"] == "unread"


def test_the_edt_1045_run_overwrites_the_record_but_the_emailed_name_keeps_its_lock():
    d = date(2027, 3, 15)
    first = wl.build_run(_payload(ready=("NVDA",)), False, day=d, at_iso="2027-03-15T09:45:10-04:00")
    second = wl.build_run(_payload(ready=("AAPL",)), False, day=d, at_iso="2027-03-15T10:45:10-04:00")
    merged = wl.merge_run(first, second)
    assert merged["ready"] == second["ready"]             # the 10:45 recheck replaced the 09:45 record
    rec = wl.read_run({"last_fingerprint": wl.encode_run(merged)}, d)
    beat = {"last_run_at": "2027-03-15T10:46:00-04:00"}
    cards = {"NVDA": _card("NVDA", score=70.0), "AAPL": _card("AAPL", score=90.0)}
    r = _decide(rec, now=_et(d, 11, 0), today=d, beat=beat, cards=cards,
                allocs={"NVDA": _alloc(shares=5.0, dollars=500.0)})
    assert r["state"] == "ok" and _tks(r) == ["NVDA", "AAPL"]
    nvda, aapl = r["cards"]
    assert nvda["tier"] == wl.TIER_LOCKED and nvda["reserved_shares"] == 5.0
    assert nvda["reserved_dollars"] == 500.0 and nvda["emailed"] is True
    assert aapl["tier"] == wl.TIER_STILL_READY and aapl["reserved_shares"] is None

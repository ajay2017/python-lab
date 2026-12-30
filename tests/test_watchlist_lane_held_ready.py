"""D1 C5 (spec c:/tmp/planner_1229/d1_c5_build_spec.md §7, §12 items 30-35): the scan's Watchlist run record
carries the held Ready names (`held_ready`), `decide` states each one on 🏠 Home, and Home and the morning
email call the same names the same way.

Chunk C5b-B (the record, `decode_run`, `_resolve_record`, the `_decide` merge). The Home input widening
(`app.py`, lane A) and its AST pin are not here.

Owner Q-A (2026-12-29, answered (a)): a name the 09:45 scan held whose hold lifts later that session is a
buy on Home: sized as a Still Ready name, after Grow Today's own picks, from the room left. Pinned below.
"""
import copy
import json

import pytest

from stock_analyzer import email_held_list as H
from stock_analyzer import watchlist_card_call as C
from stock_analyzer import watchlist_lane as wl
from tests.test_watchlist_card_call_held import ABSTAIN, FIRM, _g42
from tests.test_watchlist_lane_decide import (
    AT, BEAT, DAY, NOW, SAT, _alloc, _card, _decide, _et, _grow, _payload, _record, _tks,
)

pytestmark = pytest.mark.fast


def _held_card(tk, base, score=70.0):
    c = copy.deepcopy(base())
    c["ticker"], c["score"] = tk, score
    return c


def _hpayload(held=(("HG42", _g42),), unbuilt=(), **over):
    """An engine-shaped payload carrying `held_ready` (the card dicts) and `unbuilt`."""
    return _payload(held_ready=[_held_card(tk, b) for tk, b in held], unbuilt=list(unbuilt), **over)


def _cards_of(payload):
    return {c["ticker"]: c for c in payload["held_ready"]}


# ═════════════ 30: build_run ═════════════
def test_build_run_ok_writes_the_held_rows_cards_plus_unbuilt_sorted_and_deduped():
    p = _hpayload(held=(("ZZZ", _g42), ("AAA", FIRM["macro"]), ("AAA", FIRM["news"])),
                  unbuilt=["UB2", "AAA", "ub1"], asset_types={"UB1": "etf"})
    rec = wl.build_run(p, False, day=DAY, at_iso=AT)
    assert rec["state"] == "ok" and rec["v"] == 1
    assert rec["held_ready"] == [
        {"ticker": "AAA", "score": 70.0, "asset_type": None},      # the card wins over unbuilt; first card kept
        {"ticker": "UB1", "score": None, "asset_type": "etf", "unbuilt": True},   # D1 C5 fix B2: marked
        {"ticker": "UB2", "score": None, "asset_type": None, "unbuilt": True},
        {"ticker": "ZZZ", "score": 70.0, "asset_type": None}]


def test_build_run_ok_with_nothing_held_stores_an_empty_list_not_none():
    rec = wl.build_run(_hpayload(held=()), False, day=DAY, at_iso=AT)
    assert rec["state"] == "ok" and rec["held_ready"] == []


def test_a_payload_without_the_key_writes_no_key_and_stays_ok():
    rec = wl.build_run(_payload(), False, day=DAY, at_iso=AT)
    assert rec["state"] == "ok" and "held_ready" not in rec
    assert wl.run_state(_payload(), False) == "ok"


@pytest.mark.parametrize("payload, crashed", [
    (None, True), (_payload(), True), ({"reason": "db_unavailable"}, False),
    (_payload(entries_unchecked=["trades"]), False), (_payload(still_ready=None), False),
    (_payload(held_ready=None, unbuilt=None), False)])
def test_a_run_that_is_not_ok_writes_held_ready_none(payload, crashed):
    rec = wl.build_run(payload, crashed, day=DAY, at_iso=AT)
    assert rec["state"] != "ok" and rec["held_ready"] is None


def test_the_key_present_with_none_reads_unchecked_never_ok():
    assert wl.run_state(_payload(held_ready=None, unbuilt=None), False) == "unchecked"
    assert wl.run_state(_payload(held_ready=[], unbuilt=None), False) == "unchecked"
    assert wl.run_state(_payload(held_ready="x", unbuilt=[]), False) == "unchecked"
    assert wl.run_state(_payload(held_ready=[], unbuilt=[]), False) == "ok"
    assert wl.run_state(_payload(held_ready=[]), False) == "ok"              # unbuilt absent: not wired


def test_junk_rows_are_skipped_in_the_record():
    p = _payload(held_ready=[None, 5, {"ticker": ""}, {"ticker": "ok1", "score": 3}], unbuilt=[None, "", "u"])
    rec = wl.build_run(p, False, day=DAY, at_iso=AT)
    assert [r["ticker"] for r in rec["held_ready"]] == ["OK1", "U"]


# ═════════════ 31: decode_run / _resolve_record ═════════════
def _enc(rec):
    return json.dumps(rec)


def test_decode_an_ok_record_without_the_key_is_valid():
    rec = wl.build_run(_payload(), False, day=DAY, at_iso=AT)
    assert "held_ready" not in rec and wl.decode_run(_enc(rec)) == rec


def test_decode_round_trips_the_held_list():
    rec = wl.build_run(_hpayload(), False, day=DAY, at_iso=AT)
    assert wl.decode_run(wl.encode_run(rec)) == rec


@pytest.mark.parametrize("bad", ["x", None, {"a": 1}, 5])
def test_decode_an_ok_record_with_a_malformed_key_is_none(bad):
    rec = wl.build_run(_payload(), False, day=DAY, at_iso=AT)
    rec["held_ready"] = bad
    assert wl.decode_run(_enc(rec)) is None


def test_decode_a_non_ok_record_with_a_held_list_is_none_and_with_none_or_absent_is_valid():
    rec = wl.build_run(None, True, day=DAY, at_iso=AT)
    assert rec["held_ready"] is None and wl.decode_run(_enc(rec)) == rec
    del rec["held_ready"]
    assert wl.decode_run(_enc(rec)) == rec
    rec["held_ready"] = [{"ticker": "X"}]
    assert wl.decode_run(_enc(rec)) is None


def test_resolve_record_returns_the_held_names_with_their_items():
    rec = _record(_hpayload(held=(("HG42", _g42),), unbuilt=["UB"]))
    status, ready, go, banner, held = wl._resolve_record(rec, DAY, BEAT)
    assert status == "ok" and banner is None and set(held) == {"HG42", "UB"}
    assert held["HG42"]["score"] == 70.0
    status, _r, _g, _b, held = wl._resolve_record(_record(_payload()), DAY, BEAT)
    assert status == "ok" and held == {}                                       # an older record: none listed


@pytest.mark.parametrize("bad", ["x", [None], [{"ticker": ""}], [5]])
def test_resolve_record_a_malformed_held_item_is_unread(bad):
    rec = _record(_hpayload())
    rec["record"] = dict(rec["record"], held_ready=bad)
    status, ready, go, banner, held = wl._resolve_record(rec, DAY, BEAT)
    assert (status, ready, go, held) == ("unread", None, None, None) and banner == wl._B_UNREADABLE


def test_resolve_record_a_non_ok_status_returns_no_held():
    rec = _record(wl.build_run(None, True, day=DAY, at_iso=AT) and None, crashed=True)
    status, _r, _g, _b, held = wl._resolve_record(rec, DAY, BEAT)
    assert status == "unread" and held is None


# ═════════════ 32: _decide ═════════════
def _home(payload, cards, **kw):
    return _decide(_record(payload), cards=cards, **kw)


def test_a_held_g42_name_that_was_not_emailed_is_cooled_with_the_clear_price():
    p = _hpayload(ready=(), held=(("HG42", _g42),))
    card = _cards_of(p)["HG42"]
    r = _home(p, {"HG42": card})
    assert r["state"] == "ok" and r["cards"] == []
    (c,) = r["cooled"]
    assert c["ticker"] == "HG42" and c["action"] == "ENTRY_HELD"
    assert f"{card['chart_hold']['clear_price']:.2f}" in c["line"]
    assert c["line"] == f"HG42: not a buy today ({card['hold_reason'].strip().rstrip('.')})."


def test_a_held_abstention_is_no_decision_with_its_reason():
    p = _hpayload(ready=(), held=(("HABS", ABSTAIN["tone_unread"]),))
    card = _cards_of(p)["HABS"]
    r = _home(p, {"HABS": card})
    assert r["cooled"] == [] and r["cards"] == []
    (n,) = r["no_decision"]
    assert n["line"] == f"HABS: no decision today ({card['hold_reason'].strip().rstrip('.')})."


def test_a_held_name_that_was_emailed_with_a_size_is_withdrawn_keeping_its_room():
    p = _hpayload(ready=(), held=(("HG42", _g42),))
    r = _home(p, {"HG42": _cards_of(p)["HG42"]}, allocs={"HG42": _alloc(6.0, 600.0)})
    assert r["cooled"] == [] and [w["ticker"] for w in r["withdrawn"]] == ["HG42"]
    assert "Its 6 sh stay held" in r["withdrawn"][0]["line"]


def test_a_held_name_grow_today_vetoes_is_dropped_not_cooled():
    p = _hpayload(ready=(), held=(("HG42", _g42),))
    r = _home(p, {"HG42": _cards_of(p)["HG42"]}, grow=_grow(news_skipped=[{"ticker": "HG42"}]))
    assert r["cooled"] == [] and r["no_decision"] == [] and r["withdrawn"] == [] and r["cards"] == []


def test_a_held_name_that_is_owned_or_sold_today_or_grows_own_is_not_stated():
    p = _hpayload(ready=(), held=(("HG42", _g42), ("HMAC", FIRM["macro"]), ("HNEWS", FIRM["news"])))
    cards = _cards_of(p)
    r = _home(p, cards, held={"HG42"}, sold={"HMAC"}, grow=_grow(new_picks=[{"ticker": "HNEWS"}]))
    assert r["cooled"] == [] and r["no_decision"] == []


def test_q_a_a_held_name_whose_hold_lifted_is_sized_as_a_still_ready_name_after_grows_picks():
    """Owner Q-A = (a), 2026-12-29: a 📋 name held at 09:45 whose live card now reads ENTER_NOW is a buy on
    Home at TIER_STILL_READY (after Grow Today's own picks, from the room left), like any Still Ready name."""
    p = _hpayload(ready=("NVDA",), held=(("HLIFT", _g42),))
    cards = {"NVDA": _card("NVDA"), "HLIFT": _card("HLIFT")}        # HLIFT's live card is ENTER_NOW now
    r = _home(p, cards)
    assert set(_tks(r)) == {"NVDA", "HLIFT"}
    lifted = next(c for c in r["cards"] if c["ticker"] == "HLIFT")
    assert lifted["tier"] == wl.TIER_STILL_READY and lifted["tier_name"] == "still_ready"
    assert lifted["emailed"] is False and lifted["reserved_shares"] is None
    assert wl.TIER_STILL_READY > 0 > wl.TIER_LOCKED                    # Grow's own candidates sit at tier 0
    assert r["cooled"] == [] and r["no_decision"] == []


def test_q_a_a_lifted_fund_ranks_as_a_fund_from_the_records_asset_type():
    p = _hpayload(ready=("NVDA",), held=(("HETF", _g42),), asset_types={"HETF": "etf"})
    rec = _record(p)
    assert rec["record"]["held_ready"][0]["asset_type"] == "etf"
    r = _decide(rec, cards={"NVDA": _card("NVDA", score=60.0), "HETF": _card("HETF", score=95.0)})
    assert _tks(r) == ["NVDA", "HETF"]                                # a fund sorts last in its tier
    assert next(c for c in r["cards"] if c["ticker"] == "HETF")["is_etf"] is True


def test_a_held_name_with_no_card_reads_no_decision_no_card_could_be_built():
    p = _hpayload(ready=(), held=(("HG42", _g42),))
    r = _home(p, {})
    (n,) = r["no_decision"]
    assert n["line"] == "HG42: no decision today (no Watchlist card could be built for it today)."


_UB_WHY = "its data couldn't be loaded at the scan"


def test_an_unbuilt_name_is_no_decision_whether_or_not_home_can_build_a_card():
    """D1 C5 fix B2 (LateWatchlistAddNoSize, "keep rule"): a name the scan never checked gets no size that
    day, whatever its live card says. No "all day" and no "the next scan decides it" claim: in EST there is
    no 10:45 re-scan, in EDT the rerun replaces the record."""
    p = _hpayload(ready=(), held=(), unbuilt=["UB"])
    want = f"UB: no decision today ({_UB_WHY})."
    for cards in ({}, {"UB": _card("UB")}):                      # an ENTER_NOW live card is never sized
        r = _home(p, cards)
        assert r["cards"] == [] and r["cooled"] == [] and r["withdrawn"] == []
        assert [n["line"] for n in r["no_decision"]] == [want]
        assert r["no_decision"][0]["emailed"] is False and r["no_decision"][0]["reason"] == _UB_WHY


def test_an_unbuilt_name_that_was_emailed_is_still_no_decision_never_sized_with_its_room_kept():
    p = _hpayload(ready=(), held=(), unbuilt=["UB"])
    r = _home(p, {"UB": _card("UB")}, allocs={"UB": _alloc(6.0, 600.0)})
    assert r["cards"] == []
    (n,) = r["no_decision"]
    assert n["line"].startswith(f"UB: no decision today ({_UB_WHY}).") and "6 sh" in n["line"]
    assert n["emailed"] is True


def test_an_unbuilt_name_that_the_record_also_lists_ready_is_decided_as_ready():
    """Only an unbuilt-ONLY name (it reaches the lane through `held` alone) is withheld."""
    p = _hpayload(ready=("UB",), held=(), unbuilt=["UB"])
    r = _home(p, {"UB": _card("UB")})
    assert _tks(r) == ["UB"] and r["no_decision"] == []


def test_a_built_held_name_whose_hold_lifted_is_still_sized_when_another_name_is_unbuilt():
    p = _hpayload(ready=(), held=(("HLIFT", _g42),), unbuilt=["UB"])
    r = _home(p, {"HLIFT": _card("HLIFT"), "UB": _card("UB")})
    assert _tks(r) == ["HLIFT"] and [n["ticker"] for n in r["no_decision"]] == ["UB"]


def test_the_unbuilt_marker_is_only_on_unbuilt_sourced_items_and_round_trips():
    p = _hpayload(held=(("HG42", _g42),), unbuilt=["UB", "HG42"])
    rec = wl.build_run(p, False, day=DAY, at_iso=AT)
    items = {r["ticker"]: r for r in rec["held_ready"]}
    assert "unbuilt" not in items["HG42"] and items["UB"]["unbuilt"] is True     # a card keeps the card item
    assert wl.decode_run(wl.encode_run(rec)) == rec


@pytest.mark.parametrize("bad", ["yes", 1, 0, None, [], {}])
def test_a_non_bool_unbuilt_marker_makes_the_record_unreadable(bad):
    rec = wl.build_run(_hpayload(held=(), unbuilt=["UB"]), False, day=DAY, at_iso=AT)
    rec["held_ready"][0]["unbuilt"] = bad
    assert wl.decode_run(_enc(rec)) is None
    stored = _record(_hpayload(held=(), unbuilt=["UB"]))
    stored["record"] = dict(stored["record"], held_ready=[dict(stored["record"]["held_ready"][0], unbuilt=bad)])
    status, ready, go, banner, held = wl._resolve_record(stored, DAY, BEAT)
    assert (status, ready, go, held) == ("unread", None, None, None) and banner == wl._B_UNREADABLE


def test_a_record_item_without_the_marker_reads_as_before():
    rec = wl.build_run(_hpayload(), False, day=DAY, at_iso=AT)
    assert all("unbuilt" not in r for r in rec["held_ready"]) and wl.decode_run(wl.encode_run(rec)) == rec


# ═════════════ 33: an old record changes nothing ═════════════
def test_a_record_without_the_key_decides_exactly_as_a_record_with_none_listed():
    base = dict(ready=("NVDA",), still=("AAPL",))
    cards = {"NVDA": _card("NVDA"), "AAPL": _card("AAPL", action="NEAR_ENTRY", suppression_kind=None)}
    old = _decide(_record(_payload(**base)), cards=cards)
    new = _decide(_record(_payload(held_ready=[], unbuilt=[], **base)), cards=cards)
    assert old == new


def test_an_old_record_with_held_cards_in_hand_never_lists_them():
    """Cards for names the record doesn't list are never stated (the lane's names come from the record)."""
    p = _payload()
    r = _decide(_record(p), cards={"NVDA": _card("NVDA"), "HG42": _held_card("HG42", _g42)})
    assert _tks(r) == ["NVDA"] and r["cooled"] == [] and r["no_decision"] == []


# ═════════════ 34: one decision, two surfaces ═════════════
def test_the_emails_held_list_and_homes_lane_call_the_same_names_the_same_way():
    kinds = [("HG42", _g42), ("HMAC", FIRM["macro"]), ("HTREND", FIRM["trend"]),
             ("HSTR", FIRM["stretch"]), ("HTONE", ABSTAIN["tone_unread"]),
             ("HTRD", ABSTAIN["trades_unread"]), ("HSTALE", ABSTAIN["stale_as_of"])]
    p = _hpayload(ready=(), held=tuple(kinds))
    cards = _cards_of(p)
    email = H.listing(list(p["held_ready"]), [], [], held_unread=False, called=False)
    home = _home(p, cards)
    home_not_buy = {c["ticker"] for c in home["cooled"]}
    home_nodec = {n["ticker"] for n in home["no_decision"]}
    email_not_buy = {i["ticker"] for i in email if i["kind"] == C.KIND_NOT_TODAY}
    email_nodec = {i["ticker"] for i in email if i["kind"] == C.KIND_NO_DECISION}
    assert email_not_buy == home_not_buy and email_nodec == home_nodec
    assert email_not_buy | email_nodec == {tk for tk, _b in kinds}
    # the reason words agree too (the email prefixes its own call, the reason is Home's)
    for i in email:
        reason = wl._reason_of(cards[i["ticker"]], cards[i["ticker"]]["action"])
        assert reason in i["line"], i["ticker"]


# ═════════════ 35: the time context ═════════════
def test_closed_days_and_hours_state_no_held_line():
    p = _hpayload(ready=(), held=(("HG42", _g42),))
    cards = {"HG42": _cards_of(p)["HG42"]}
    sat = _decide(_record(p), cards=cards, now=_et(SAT, 11), today=SAT)
    assert sat["state"] == "closed" and sat["cooled"] == [] and sat["no_decision"] == []
    for hh in (8, 16):
        r = _decide(_record(p), cards=cards, now=_et(DAY, hh))
        assert r["state"] == "closed" and r["cooled"] == [] and r["no_decision"] == [], hh


def test_a_grow_day_hold_states_the_banner_only_never_a_held_line():
    p = _hpayload(ready=(), held=(("HG42", _g42),))
    cards = {"HG42": _cards_of(p)["HG42"]}
    for grow in (_grow(entry_hold={"reason": "the market read is stale."}), _grow(tone="bear")):
        r = _decide(_record(p), cards=cards, grow=grow)
        assert r["state"] == "held" and r["cooled"] == [] and r["no_decision"] == [] and r["cards"] == []
        assert r["banner"].startswith("Holding new buys")


def test_merge_run_keeps_the_0945_held_list_when_the_1045_run_did_not_finish_and_takes_1045s_when_ok():
    early = wl.build_run(_hpayload(held=(("HG42", _g42),)), False, day=DAY, at_iso=AT)
    failed = wl.build_run(None, True, day=DAY, at_iso="2026-12-23T10:45:10-05:00")
    kept = wl.merge_run(early, failed)
    assert [r["ticker"] for r in kept["held_ready"]] == ["HG42"] and kept["later_run"]["state"] == "failed"
    late = wl.build_run(_hpayload(held=(("HMAC", FIRM["macro"]),)), False, day=DAY,
                        at_iso="2026-12-23T10:45:10-05:00")
    assert [r["ticker"] for r in wl.merge_run(early, late)["held_ready"]] == ["HMAC"]


def test_the_producer_key_is_the_one_the_engine_returns_and_the_record_stores():
    """Both ends of the key pin (the consumer read in `app.py` is lane A's AST test)."""
    import inspect
    from stock_analyzer import headless_alert_engine as hae
    assert '"held_ready": _held_ready' in inspect.getsource(hae.compute_watchlist_entries)
    assert 'rec["held_ready"]' in inspect.getsource(wl.build_run)
    assert wl._HELD_KEYS == ("held_ready", "unbuilt")

"""C5a (docs: c:/tmp/c4_handoff/c5_planner.md): the morning email applies 🏠 Grow Today's holds to its
📋 Watchlist buys, exactly as Home's Watchlist lane does.

Pins: `watchlist_lane.email_gate` (every branch, `_decide`'s banners unchanged), the pure
`morning_email.leave_out_grow_held` (every `VETO_KEYS` key, fail closed on held / unread / malformed,
no mutation), the new "grow_unread" box, and the REAL `cron_runner._run_scan` through the harness of
tests/test_one_morning_email_cron.py (a vetoed entry is not sized / allocated / listed, a vetoed Still
Ready name is not listed, a held day, an unread Grow read, the run record stays unfiltered, the
fingerprint and the sent-names row are what they were, the log line is truthful).
"""
import copy

import pytest

import cron_runner as cr
from stock_analyzer import morning_email as me
from stock_analyzer import watchlist_lane as wl
from tests.test_cron_daily_budget import grow_ok
from tests.test_one_morning_email_cron import NOW, TODAY, Run, _entry, _esc, _pick
from tests.test_watchlist_lane_decide import _grow, _decide

HELD_LINE = "held by 🏠 Grow Today"
GROW_UNREAD_BODY = ("🏠 Grow Today's holds couldn't be read this run, so no 📋 Watchlist name is "
                    "sized or listed in this email. 🏠 Grow Today states today's call on each Ready "
                    "Watchlist name, or that it can't decide, when you open it.")
TITLE = "📋 Watchlist names couldn't be checked this run"


def _veto(*tickers, key="flat_day_held", **over):
    return grow_ok(**{key: [{"ticker": t} for t in tickers]}, **over)


# ═════════════════ email_gate ═════════════════
def test_gate_ok_carries_the_vetoes_as_a_frozenset():
    g = wl.email_gate(_veto("hubb", "ROK", key="news_skipped"))
    assert g["state"] == "ok" and g["why"] is None
    assert g["vetoes"] == frozenset({"HUBB", "ROK"}) and isinstance(g["vetoes"], frozenset)


def test_gate_ok_with_no_holds_is_an_empty_set_not_none():
    g = wl.email_gate(grow_ok())
    assert g == {"state": "ok", "vetoes": frozenset(), "why": None}


@pytest.mark.parametrize("grow", [None, "x", [], 5])
def test_gate_not_a_dict_is_unread_call(grow):
    assert wl.email_gate(grow) == {"state": "unread", "vetoes": None, "why": "Grow Today's call"}


def test_gate_entry_hold_dict_is_held_with_its_stripped_reason():
    g = wl.email_gate(grow_ok(entry_hold={"reason": "the market read is from the last session."}))
    assert g == {"state": "held", "vetoes": None, "why": "the market read is from the last session"}
    g2 = wl.email_gate(grow_ok(entry_hold={"check": "tone_unread"}))
    assert g2["state"] == "held" and g2["why"] == "an entry check holds the day"


def test_gate_bear_tone_is_held():
    g = wl.email_gate(grow_ok(tone="bear"))
    assert g == {"state": "held", "vetoes": None, "why": "the S&P 500 is down 0.5% or more in its latest session"}


def test_gate_a_held_day_never_turns_unread_because_a_list_is_missing():
    # the day holds are read BEFORE the vetoes, as in `_decide`
    assert wl.email_gate({"tone": "bear"})["state"] == "held"
    assert wl.email_gate({"entry_hold": {"reason": "x"}})["state"] == "held"


def test_gate_a_missing_veto_list_is_unread_holds():
    g = wl.email_gate({"tone": "bull", "entry_hold": None})
    assert g == {"state": "unread", "vetoes": None, "why": "Grow Today's holds"}
    bad = grow_ok()
    bad["flat_day_held"] = [{"no_ticker": 1}]
    assert wl.email_gate(bad)["state"] == "unread"


def test_gate_an_internal_error_is_unread(monkeypatch):
    def _boom(_g):
        raise RuntimeError("boom")
    monkeypatch.setattr(wl, "grow_vetoes", _boom)
    assert wl.email_gate(grow_ok()) == {"state": "unread", "vetoes": None,
                                        "why": "Grow Today's holds"}


# `_decide`'s banners are byte-identical to what they were before the refactor
def test_decide_banner_not_a_dict():
    r = wl.decide(_decide_record(), *_decide_args(grow="x"))
    assert r["state"] == "unread"
    assert r["banner"] == "No decision on Watchlist buys: Grow Today's call couldn't be read."


def test_decide_banner_entry_hold():
    r = _decide(grow=_grow(entry_hold={"check": "tone_not_today",
                                       "reason": "the market read is from the last session."}))
    assert r["state"] == "held"
    assert r["banner"] == ("Holding new buys (the market read is from the last session): "
                           "no Watchlist name is sized.")


def test_decide_banner_bear():
    r = _decide(grow=_grow(tone="bear"))
    assert r["state"] == "held"
    assert r["banner"] == ("Holding new buys (the S&P 500 is down 0.5% or more in its latest session): no Watchlist "
                           "name is sized.")


def test_decide_banner_vetoes_unread():
    g = _grow()
    del g["flat_day_held"]
    r = _decide(grow=g)
    assert r["state"] == "unread" and r["cards"] == []
    assert r["banner"] == "No decision on Watchlist buys: Grow Today's holds couldn't be read."


def _decide_record():
    from tests.test_watchlist_lane_decide import _record
    return _record()


def _decide_args(grow):
    from tests.test_watchlist_lane_decide import BEAT, DAY, NOW as LNOW, _card
    return DAY, LNOW, BEAT, {"NVDA": _card("NVDA")}, grow, set(), set(), {}


# ═════════════════ leave_out_grow_held ═════════════════
def _items(*tks):
    return [{"ticker": t, "score": 70.0} for t in tks]


@pytest.mark.parametrize("key", wl.VETO_KEYS)
def test_every_veto_key_drops_its_name_and_keeps_the_others(key):
    gate = wl.email_gate(grow_ok(**{key: [{"ticker": "hubb"}]}))
    assert gate["state"] == "ok"
    kept, left = me.leave_out_grow_held(_items("HUBB", "ROK", "ETN"), gate)
    assert [i["ticker"] for i in kept] == ["ROK", "ETN"] and left == ["HUBB"]


def test_no_veto_keeps_everything_in_order():
    kept, left = me.leave_out_grow_held(_items("B", "A"), wl.email_gate(grow_ok()))
    assert [i["ticker"] for i in kept] == ["B", "A"] and left == []


@pytest.mark.parametrize("gate", [
    {"state": "held", "vetoes": None, "why": "x"},
    {"state": "unread", "vetoes": None, "why": "Grow Today's holds"},
    {"state": "ok", "vetoes": None, "why": None},          # ok without a set: malformed
    {"state": "ok", "vetoes": ["HUBB"], "why": None},      # a list is not the contract
    {"state": "weird"}, {}, None, "ok", 5])
def test_held_unread_and_malformed_gates_drop_every_name(gate):
    kept, left = me.leave_out_grow_held(_items("HUBB", "ROK", "hubb"), gate)
    assert kept == [] and left == ["HUBB", "ROK"]


def test_bare_tickers_are_matched_too():
    gate = wl.email_gate(_veto("ETN"))
    kept, left = me.leave_out_grow_held(["etn", "MU"], gate)
    assert kept == ["MU"] and left == ["ETN"]


def test_leave_out_never_mutates_the_input_and_never_raises():
    items = _items("HUBB", "ROK")
    before = copy.deepcopy(items)
    me.leave_out_grow_held(items, wl.email_gate(_veto("HUBB")))
    me.leave_out_grow_held(items, None)
    assert items == before
    assert me.leave_out_grow_held(None, None) == ([], [])
    assert me.leave_out_grow_held(5, wl.email_gate(grow_ok())) == ([], [])

    class _Bad:
        def __iter__(self):
            raise RuntimeError("boom")
    assert me.leave_out_grow_held(_Bad(), None) == ([], [])


def test_leave_out_error_inside_fails_closed(monkeypatch):
    class _Item(dict):
        def get(self, *_a):
            raise RuntimeError("boom")
    kept, left = me.leave_out_grow_held([_Item(ticker="X")], wl.email_gate(grow_ok()))
    assert kept == [] and left == []     # no ticker could be read, nothing is kept


def test_the_grow_unread_box_and_the_folded_pointers():
    assert me.unchecked_box("grow_unread") == (TITLE, GROW_UNREAD_BODY)
    for state in ("crashed", "db_unavailable", "transitions_unchecked", "render_crashed"):
        box = me.unchecked_box(state, ["HUBB"])
        assert "Open 📋 Watchlist" not in box[1]
        assert box[1].endswith("🏠 Grow Today states today's call on each Ready Watchlist "
                               "name, or that it can't decide, when you open it.")
    assert me.watchlist_state({"entries": [], "still_ready": [], "reason": None}, False) == "ok"


# ═════════════════ the cron path ═════════════════
def _spy_records(monkeypatch):
    recs = []
    real = wl.build_run

    def _spy(*a, **k):
        rec = real(*a, **k)
        recs.append(rec)
        return rec
    monkeypatch.setattr(wl, "build_run", _spy)
    return recs


_OK_RUN = {"trend_held": [], "scanner_go_ready": [], "entries_unchecked": []}


@pytest.mark.parametrize("key", wl.VETO_KEYS)
def test_i_a_vetoed_entry_is_not_sized_allocated_or_listed(monkeypatch, key):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB"), _entry("ROK")],
            morning_extra={"grow": grow_ok(**{key: [{"ticker": "HUBB"}]})})
    assert r.labels == ["morning-action"]
    (_t, _bi, emailed, _o), = r.budget_calls
    assert emailed == [("pick", "AAA"), ("entry", "ROK")]
    assert sorted(a["ticker"] for a in r.alloc_saved) == ["AAA", "ROK"]       # the control still writes
    assert "HUBB" not in r.subject and "HUBB" not in r.renders[-1]["preview_text"]
    assert "HUBB" not in r.html and "ROK" in r.html
    assert r.subject == "DRISHTA · Buy AAA, ROK"
    assert any(HELD_LINE in m and "HUBB" in m for m in r.logs)


def test_ii_a_vetoed_still_ready_name_is_not_listed(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [], morning_extra={"grow": _veto("ETN", key="news_skipped")},
            still_ready=[{"ticker": "ETN", "score": 70.0}, {"ticker": "MU", "score": 69.0}])
    assert "Still Ready since yesterday: " in r.html
    assert "MU" in r.html and "ETN" not in r.html
    # an all-vetoed list leaves no line at all
    r2 = Run(monkeypatch, [_pick("AAA")], [], morning_extra={"grow": _veto("ETN", "MU")},
             still_ready=[{"ticker": "ETN"}, {"ticker": "MU"}])
    assert "Still Ready" not in r2.html and r2.labels == ["morning-action"]


def test_ii_the_payload_still_ready_list_is_not_mutated(monkeypatch):
    sr = [{"ticker": "ETN", "score": 70.0}, {"ticker": "MU", "score": 69.0}]
    r = Run(monkeypatch, [_pick("AAA")], [], morning_extra={"grow": _veto("ETN")}, still_ready=sr)
    assert [x["ticker"] for x in sr] == ["ETN", "MU"] and "ETN" not in r.html


HOLD = {"kind": "trend", "state": "falling", "reason": "the S&P 500 trend is falling."}


def test_iii_a_held_day_with_no_pick_sends_nothing_and_says_why(monkeypatch):
    r = Run(monkeypatch, [], [_entry("HUBB")], morning_extra={"grow": grow_ok(entry_hold=HOLD)})
    assert r.sent == [] and r.saved == [] and r.alloc_saved == [] and r.rc == 0
    assert any("every newly Ready Watchlist name is held by 🏠 Grow Today" in m and "HUBB" in m
               for m in r.logs)
    assert not any("marked Not buying today" in m for m in r.logs)


def test_iii_a_held_day_with_a_pick_sends_the_pick_and_no_watchlist_name(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")], still_ready=[{"ticker": "ETN"}],
            morning_extra={"grow": grow_ok(tone="bear")})
    assert r.labels == ["morning-action"] and r.subject == "DRISHTA · Buy AAA"
    assert "HUBB" not in r.html and "ETN" not in r.html
    assert "WATCHLIST · NEWLY READY" not in r.html
    assert r.rc == 0 and _esc(TITLE) not in r.html          # a held day is logged only, no box
    assert any(HELD_LINE in m and "down 0.5% or more in its latest session" in m for m in r.logs)


def test_iv_an_unread_grow_read_with_a_pick_shows_the_box_and_no_name(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")], still_ready=[{"ticker": "ETN"}],
            morning_extra={"grow": {"tone": "bull", "entry_hold": None}})
    assert r.labels == ["morning-action"]
    assert _esc(TITLE) in r.html and _esc(GROW_UNREAD_BODY) in r.html
    assert r.subject == "DRISHTA · Buy AAA · Watchlist not checked"
    assert "Still Ready" not in r.html and "HUBB" not in r.html and "ETN" not in r.html
    assert r.rc == 1
    d = cr._LAST_LANE_FAILURE_DETAIL
    assert "watchlist_grow_holds_unread" in d and "HUBB" in d and "ETN" in d
    assert "🏠 Grow Today decides them when you open it" in d
    (_t, _bi, emailed, _o), = r.budget_calls
    assert emailed == [("pick", "AAA")] and [a["ticker"] for a in r.alloc_saved] == ["AAA"]


def test_iv_an_unread_grow_read_with_no_pick_sends_nothing_and_records_the_failure(monkeypatch):
    r = Run(monkeypatch, [], [_entry("HUBB")], morning_extra={"grow": {}})
    assert r.sent == [] and r.alloc_saved == [] and r.rc == 1
    assert "watchlist_grow_holds_unread -- HUBB" in cr._LAST_LANE_FAILURE_DETAIL
    # C5aResiduals (1): an unread read is not a hold, so the log does not say "held"
    assert any("every newly Ready Watchlist name can't be checked against 🏠 Grow Today's holds"
               in m for m in r.logs)
    assert not any("is held by 🏠 Grow Today" in m for m in r.logs)


def test_iv_an_unread_grow_read_with_no_names_is_not_a_failure(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [], still_ready=[], morning_extra={"grow": {}})
    assert r.labels == ["morning-action"] and r.rc == 0
    assert _esc(TITLE) not in r.html and r.subject == "DRISHTA · Buy AAA"


def test_iv_a_grow_that_never_reached_the_run_is_unread_too(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")], morning_extra={"grow": None})
    assert _esc(GROW_UNREAD_BODY) in r.html and "HUBB" not in r.html


def test_v_the_run_record_still_lists_the_vetoed_name(monkeypatch):
    recs = _spy_records(monkeypatch)
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB"), _entry("ROK")],
            still_ready=[{"ticker": "ETN", "score": 70.0}], wle_extra=_OK_RUN,
            morning_extra={"grow": _veto("HUBB", "ETN")})
    assert "HUBB" not in r.html
    rec, = recs
    assert rec["state"] == "ok"
    assert [x["ticker"] for x in rec["ready"]] == ["ETN", "HUBB", "ROK"]


def test_vi_the_fingerprint_and_sent_names_are_unchanged_when_nothing_is_filtered(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA", 80.0)], [_entry("HUBB")])
    want = cr._daily_action_fingerprint({"ticker": "AAA", "composite_score": 80.0}, [], True,
                                        new_ready=["HUBB"])
    assert r.states[cr._BUY_ROW]["last_fingerprint"] == want
    assert me.new_since(r.states[cr._MORNING_SENT_ROW], TODAY, ["AAA", "HUBB", "ZZZ"]) == (
        "9:45 AM", ["ZZZ"])


def test_vi_a_filtered_run_fingerprints_what_it_emailed(monkeypatch):
    held = Run(monkeypatch, [_pick("AAA", 80.0)], [_entry("HUBB"), _entry("ROK")],
               morning_extra={"grow": _veto("ROK")})
    plain = Run(monkeypatch, [_pick("AAA", 80.0)], [_entry("HUBB")])
    assert (held.states[cr._BUY_ROW]["last_fingerprint"]
            == plain.states[cr._BUY_ROW]["last_fingerprint"])
    assert me.new_since(held.states[cr._MORNING_SENT_ROW], TODAY, ["AAA", "HUBB", "ROK"]) == (
        "9:45 AM", ["ROK"])


def test_vii_the_not_buying_today_line_is_only_for_the_release_filter(monkeypatch):
    grow_only = Run(monkeypatch, [], [_entry("HUBB")], morning_extra={"grow": _veto("HUBB")})
    assert grow_only.sent == []
    assert not any("marked Not buying today" in m for m in grow_only.logs)
    assert any("every newly Ready Watchlist name is held by 🏠 Grow Today (HUBB)" in m
               for m in grow_only.logs)
    # control: nothing held, one name released -> the existing line
    monkeypatch.setattr(cr, "_released_today", lambda _d: {"HUBB"})
    rel_only = Run(monkeypatch, [], [_entry("HUBB")], morning_extra={"grow": grow_ok()})
    assert any("was marked Not buying today — no email." in m for m in rel_only.logs)
    assert not any(HELD_LINE in m for m in rel_only.logs)


def test_vii_a_mixed_release_and_grow_hold_gets_a_truthful_line(monkeypatch):
    monkeypatch.setattr(cr, "_released_today", lambda _d: {"ROK"})
    r = Run(monkeypatch, [], [_entry("HUBB"), _entry("ROK")],
            morning_extra={"grow": _veto("HUBB")})
    assert r.sent == []
    msg, = [m for m in r.logs if "no email." in m and "Not buying today" in m]
    assert "held by 🏠 Grow Today (HUBB)" in msg


def test_the_filter_sits_after_the_release_filter_and_before_the_budget_in_run_scan():
    import ast
    import pathlib
    src = pathlib.Path(cr.__file__).read_text(encoding="utf-8")
    a = src.index("_wle_entries = _leave_out_released(_wle_entries, _rel)")
    b = src.index("morning_email.leave_out_grow_held(_wle_entries, _grow_gate)")
    c = src.index("_emailed_items = ")
    assert a < b < c
    assert 'watchlist_lane.email_gate(payload.get("grow"))' in src
    ast.parse(src)

"""D1 C5 (spec c:/tmp/planner_1229/d1_c5_build_spec.md §4, §6, §12 items 15-24): the REAL
`cron_runner._run_scan` (the harness of tests/test_one_morning_email_cron.py, only I/O mocked) lists the
held 📋 names in the morning email it sends, and NEVER lets a held row move when it sends.

The send rule is R13 (owner 2026-12-29): a held row is never a counted part of the send gate, and when the
email sends is unchanged. Where R13's example says "G-42 + an exit item sends", the code wins: an exit item
alone never sends the morning email (`_will_send` needs a pick or an entry), so:
  (a) held rows + an exit item, no pick / entry  -> no morning email (pinned);
  (b) held rows + entries all firm-cap-held + an exit item -> sends (the `send_gate` exit keep), listing them.
"""
import copy
import json

import pytest

import cron_runner as cr
from stock_analyzer import email_held_list as H
from stock_analyzer import watchlist_card_call as C
from tests import _held_day_fixtures as F
from tests.test_cron_daily_budget import grow_ok
from tests.test_email_held_day_cron import _firm, _run, _skip_lines, _SKIP
from tests.test_one_morning_email_cron import HOT_INPUTS, NOW, Run, _entry, _esc, _pick
from tests.test_watchlist_card_call_held import ABSTAIN, FIRM, _g42, _stretch_g42

pytestmark = pytest.mark.fast

NO_EMAIL = "morning email: no top pick and no newly Ready Watchlist name — no email."


def _card(tk, base, score=70.0):
    c = copy.deepcopy(base())
    c["ticker"], c["score"] = tk, score
    return c


def _held(*specs):
    """The engine's `held_ready` / `unbuilt` keys for `Run(wle_extra=...)`; specs are (ticker, builder)."""
    return {"held_ready": [_card(tk, b) for tk, b in specs], "unbuilt": []}


SIX = [("HG42", _g42), ("HTONE", FIRM["tone_bear"]), ("HTREND", FIRM["trend"]),
       ("HMAC", FIRM["macro"]), ("HDET", ABSTAIN["deterioration_unread"]), ("HEARN", ABSTAIN["trades_unread"])]


def _text(r):
    import html as _h
    import re
    return re.sub(r"\s+", " ", _h.unescape(re.sub(r"<[^>]+>", " ", r.html))).strip()


# ═════════════ 15-18: the send rule (R13) ═════════════
def test_only_held_rows_send_nothing_and_log_todays_line(monkeypatch):
    r = Run(monkeypatch, [], [], wle_extra=_held(*SIX))
    assert r.sent == [] and r.rc == 0 and r.saved == []
    assert NO_EMAIL in r.logs
    assert not [m for m in r.logs if m.startswith("morning email: listed")]


def test_held_rows_plus_an_exit_item_and_no_pick_or_entry_send_no_morning_email(monkeypatch):
    items = [{"ticker": "ZZZ", "signal_type": "EXIT", "pnl_pct": -3.2, "dd_from_peak_pct": 12.0}]
    r = _run(monkeypatch, [], [], exit_items=items, wle_extra=_held(*SIX))
    assert r.sent == [] and NO_EMAIL in r.logs


def test_held_rows_beside_a_leverage_held_entry_send_with_the_entry_card_first(monkeypatch):
    r = Run(monkeypatch, [], [_entry("HUBB")], budget_inputs=HOT_INPUTS, wle_extra=_held(*SIX))
    assert r.labels == ["morning-action"]
    t = _text(r)
    assert t.index("HUBB") < t.index("HG42") < t.index("HMAC")
    for tk, _b in SIX:
        assert tk in t, tk
    assert r.subject == "DRISHTA · Not buying HUBB"          # a held row never reaches the subject


def test_held_rows_beside_firm_capped_entries_skip_and_with_an_exit_item_send(monkeypatch):
    e = dict(_entry("XYZ"), sizing=dict(F.CEILING))
    r = _run(monkeypatch, [], [e], wle_extra=_held(*SIX))
    assert r.sent == [] and _skip_lines(r) == [f"{_SKIP}XYZ (single-name cap)"]
    assert not [m for m in r.logs if m.startswith("morning email: listed")]
    items = [{"ticker": "ZZZ", "signal_type": "EXIT", "pnl_pct": -3.2, "dd_from_peak_pct": 12.0}]
    r = _run(monkeypatch, [], [dict(e)], exit_items=items, wle_extra=_held(*SIX))
    assert r.labels == ["morning-action"] and _skip_lines(r) == []
    t = _text(r)
    assert "HANDLE EXITS BEFORE ENTERING NEW POSITIONS" in t
    for tk, _b in SIX:
        assert tk in t, tk


def test_the_log_line_on_a_send_names_each_listed_name_and_its_call(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [], wle_extra=_held(("HG42", _g42), ("HDET", ABSTAIN["tone_unread"])))
    line = [m for m in r.logs if m.startswith("morning email: listed")]
    assert line == ["morning email: listed 2 📋 name(s) not bought today "
                    "(HG42 not_today, HDET no_decision)"]


# ═════════════ 19: nothing a held row can touch ═════════════
def _snapshot(held_kw):
    """Everything the spec says a held row must not move, from one real `_run_scan`."""
    with pytest.MonkeyPatch.context() as mp:
        gate_calls, owner_calls = [], []
        real_gate = cr.email_day_call.send_gate
        real_owner = cr._owner_sectors_email_line

        def gate(*a, **k):
            gate_calls.append((copy.deepcopy(a), copy.deepcopy(k)))
            return real_gate(*a, **k)

        def owner(now, **k):
            owner_calls.append(copy.deepcopy(k.get("candidates")))
            return real_owner(now, **k)
        mp.setattr(cr.email_day_call, "send_gate", gate)
        mp.setattr(cr, "_owner_sectors_email_line", owner)
        r = Run(mp, [_pick("AAA"), _pick("OTH", 70.0)], [_entry("HUBB")], **held_kw)
    return {
        "send_gate": gate_calls, "subject": r.subject, "preview": r.renders[-1]["preview_text"],
        "fp": r.states[cr._BUY_ROW]["last_fingerprint"],
        "sent_names": json.loads(r.states[cr._MORNING_SENT_ROW]["last_fingerprint"])["names"],
        "budget_calls": r.budget_calls, "wash": r.wash_calls, "owner": owner_calls,
        "alloc": r.alloc_saved, "saved_rows": r.rows_saved(), "new_tags": r.renders[-1]["new_tags"],
        "wl_entries": [e["ticker"] for e in r.renders[-1]["watchlist_entries"]],
        "still_ready": r.renders[-1]["still_ready"],
    }


def test_a_held_row_changes_no_gate_name_fingerprint_subject_budget_allocation_or_candidate():
    without = _snapshot({})
    with_held = _snapshot({"wle_extra": {**_held(*SIX), "unbuilt": ["UB1", "UB2"]}})
    assert with_held == without
    assert without["sent_names"] == ["AAA", "HUBB"] and without["wl_entries"] == ["HUBB"]


# ═════════════ 20: a changed held list never re-sends ═════════════
def test_a_second_slot_with_the_same_buys_and_a_different_held_list_does_not_resend(monkeypatch):
    states = {}
    r1 = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")], states=states,
             wle_extra=_held(("HG42", _g42)))
    assert r1.labels == ["morning-action"]
    later = NOW.replace(hour=10, minute=45)
    with monkeypatch.context() as m:
        r2 = Run(m, [_pick("AAA")], [_entry("HUBB")], states=states, now=later,
                 wle_extra=_held(("HMAC", FIRM["macro"]), ("HTONE", FIRM["tone_bear"])))
    assert r2.labels == []
    assert any(m.startswith("morning action unchanged since last send") for m in r2.logs)


# ═════════════ 21: Grow Today's holds ═════════════
def _veto(key, *items, **over):
    return {"grow": grow_ok(**{key: list(items)}, **over)}


def test_a_grow_vetoed_entry_is_listed_with_grows_reason_and_never_dropped(monkeypatch):
    reason = "own chart reads EXIT (15.0% below its 3-month high); clears at or above about 88.01"
    r = Run(monkeypatch, [], [_entry("HUBB"), _entry("ROK", 68.0)], wle_extra={"held_ready": [], "unbuilt": []},
            morning_extra=_veto("deterioration_held_picks", {"ticker": "HUBB", "reason": reason}))
    assert r.labels == ["morning-action"]
    assert [e["ticker"] for e in r.renders[-1]["watchlist_entries"]] == ["ROK"]
    t = _text(r)
    assert f"{H.GROW_HELD_LEAD}: {reason}." in t and "HUBB" in t
    assert t.index("ROK") < t.index("HUBB")
    assert "NOT A BUY AT 9:45 AM · HUBB" in t


def test_a_grow_left_still_ready_name_is_listed_not_dropped(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [], still_ready=[{"ticker": "ETN", "score": 70.0},
                                                          {"ticker": "MU", "score": 69.0}],
            wle_extra={"held_ready": [], "unbuilt": []},
            morning_extra=_veto("news_skipped", {"ticker": "ETN", "reason": "its news conflicts"}))
    t = _text(r)
    assert f"{H.GROW_HELD_LEAD}: its news conflicts." in t and "NOT A BUY AT 9:45 AM · ETN" in t
    assert "Still Ready since yesterday: MU" in t and "ETN ." not in t


def test_a_grow_abstention_is_listed_as_no_decision(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")], wle_extra={"held_ready": [], "unbuilt": []},
            morning_extra=_veto("deterioration_unread_picks", {"ticker": "HUBB", "check": "deterioration_unread"}))
    t = _text(r)
    assert f"{H.GROW_NODEC_LEAD}: its own chart couldn't be read." in t and "NO DECISION · HUBB" in t


def test_a_grow_day_hold_lists_each_left_out_name_with_the_gates_why(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")], still_ready=[{"ticker": "ETN", "score": 70.0}],
            wle_extra={"held_ready": [], "unbuilt": []},
            morning_extra={"grow": grow_ok(entry_hold={"reason": "the market read is from the last session."})})
    t = _text(r)
    assert t.count(f"{H.GROW_HELD_LEAD}: the market read is from the last session.") == 2
    assert "HUBB" in t and "ETN" in t and r.renders[-1]["watchlist_entries"] == []


def test_an_unread_grow_read_renders_the_grow_unread_box_and_no_held_block(monkeypatch):
    bad = grow_ok()
    del bad["flat_day_held"]
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")], wle_extra=_held(("HG42", _g42)),
            morning_extra={"grow": bad})
    assert r.renders[-1]["watchlist_state"] == "grow_unread" and r.renders[-1]["watchlist_held"] is None
    t = _text(r)
    assert "HG42" not in t and H.HELD_POINTER not in t and "FROM YOUR WATCHLIST" not in t


# ═════════════ 22: the owner's own release ═════════════
def test_a_name_marked_not_buying_today_is_not_listed(monkeypatch):
    monkeypatch.setattr(cr, "_released_today", lambda day: {"HG42", "UB1"})
    r = Run(monkeypatch, [_pick("AAA")], [], wle_extra={**_held(("HG42", _g42), ("HMAC", FIRM["macro"])),
                                                         "unbuilt": ["UB1", "UB2"]})
    t = _text(r)
    assert "HG42" not in t and "UB1" not in t
    assert "HMAC" in t and "UB2" in t


# ═════════════ 23: a Watchlist state that is not ok, and a list that couldn't be built ═════════════
@pytest.mark.parametrize("kw", [dict(wl_raises=True), dict(wl_unavailable=True)], ids=["crashed", "db_unavailable"])
def test_a_watchlist_that_is_not_ok_passes_no_held_block(monkeypatch, kw):
    r = Run(monkeypatch, [_pick("AAA")], [], **kw)
    assert r.renders[-1]["watchlist_held"] is None
    assert H.HELD_POINTER not in r.html and "FROM YOUR WATCHLIST" not in r.html


def test_transitions_unchecked_passes_no_held_block(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [], still_ready=None, wle_extra=_held(("HG42", _g42)))
    assert r.renders[-1]["watchlist_state"] == "transitions_unchecked"
    assert r.renders[-1]["watchlist_held"] is None and "HG42" not in r.html


def test_held_ready_none_with_an_ok_state_prints_the_unlisted_line_and_reddens_the_lane(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [], wle_extra={"held_ready": None, "unbuilt": None,
                                                         "entries_unchecked": []})
    assert r.renders[-1]["watchlist_state"] == "ok"
    t = _text(r)
    assert H.UNLISTED_LINE in t
    lane = [d for lane_, d in r.notified if isinstance(d, list)]
    assert any(any(f.startswith("watchlist_held_unlisted -- ") for f in fl) for fl in lane)


def test_a_payload_without_the_held_keys_is_a_legacy_payload_and_renders_as_before(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")])
    assert r.renders[-1]["watchlist_held"] is None
    assert H.UNLISTED_LINE not in r.html and "morning email: listed" not in " ".join(r.logs)


def test_an_ok_run_with_nothing_held_prints_no_block_and_no_log_line(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")], wle_extra={"held_ready": [], "unbuilt": []})
    assert r.renders[-1]["watchlist_held"] == []
    assert not [m for m in r.logs if m.startswith("morning email: listed")]


def test_unbuilt_names_are_one_grouped_no_decision_row(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [], wle_extra={"held_ready": [], "unbuilt": ["UB2", "UB1"]})
    t = _text(r)
    assert "NO DECISION · UB1, UB2" in t and H.UNBUILT_MANY in t and H.UNBUILT_POINTER_MANY in t


# ═════════════ 24: the render-crash fallback names what it isn't showing ═════════════
def test_the_render_crash_fallback_box_names_the_held_tickers_too(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")],
            wle_extra={**_held(("HG42", _g42)), "unbuilt": ["UB1"]},
            render_raises=lambda kw: kw["watchlist_state"] == "ok")
    assert r.labels == ["morning-action"]
    box = r.renders[-1]
    assert box["watchlist_state"] == "render_crashed"
    assert box["unchecked_names"] == ["HUBB", "HG42", "UB1"]
    assert "HG42" in _text(r) and "UB1" in _text(r)


def test_the_render_crash_box_never_says_the_budget_counts_a_held_names_size(monkeypatch):
    """N4: "although today's budget counts their sizes" is true of the entry names only. With a held /
    unbuilt name in the same box the clause is dropped; with entry names alone it is kept."""
    both = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")],
               wle_extra={**_held(("HG42", _g42)), "unbuilt": ["UB1"]},
               render_raises=lambda kw: kw["watchlist_state"] == "ok")
    assert both.renders[-1]["unchecked_budget_counts"] is False
    assert "although today's budget counts" not in _text(both)
    entries_only = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")], wle_extra={"held_ready": [], "unbuilt": []},
                       render_raises=lambda kw: kw["watchlist_state"] == "ok")
    assert entries_only.renders[-1]["unchecked_budget_counts"] is True
    assert "although today's budget counts their sizes" in _text(entries_only)


def test_a_released_still_ready_name_that_grow_holds_is_not_listed_as_held(monkeypatch):
    monkeypatch.setattr(cr, "_released_today", lambda day: {"ETN"})
    r = Run(monkeypatch, [_pick("AAA")], [], still_ready=[{"ticker": "ETN", "score": 70.0},
                                                          {"ticker": "MU", "score": 69.0}],
            wle_extra={"held_ready": [], "unbuilt": []},
            morning_extra=_veto("news_skipped", {"ticker": "ETN", "reason": "x"},
                                {"ticker": "MU", "reason": "y"}))
    t = _text(r)
    assert "Held by 🏠 Grow Today: y." in t and "Held by 🏠 Grow Today: x." not in t

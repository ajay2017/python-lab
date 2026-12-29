"""HeldDayEmailBuyWords chunk 4: the REAL `cron_runner._run_scan` (the harness of
tests/test_one_morning_email_cron.py, only I/O mocked) states the call on every part and decides when a
morning with no buy sends nothing.

  * the subject / preview group the top pick by what its card states (R2, C1, C4);
  * D9: a sized OTHER buy joins the subject's Buy group when nothing else in it is a buy;
  * the two additive budget keys `left_after_others` / `leverage_left_after_others` (Q2 = a'),
    pass 2's room, None unless pass 2 is "ok";
  * the send gate (Q3 = b'): a morning with at least one counted part, none a buy, every one held by a
    firm per-name cap sends nothing and logs ONE line; anything else sends (grid below);
  * the time-context matrix: a held day at 09:45, a name sized at the EDT 10:45 slot, a Saturday
    --force run, the 2026-11-27 half day;
  * EmailKindFlipNoResend is pinned as the KNOWN GAP (today's behaviour, not chosen behaviour).
"""
import datetime
import json

import pytest

import cron_runner as cr
from stock_analyzer import daily_budget, morning_email
from tests import _held_day_fixtures as F
from tests.test_one_morning_email_cron import (BUDGET_INPUTS, HOT_INPUTS, Run, _entry, _pick)

_ET = cr._ET
_SKIP = "morning email skipped: every name held by a firm cap: "
_OPEN_ROW = {"last_emailed_date": "2026-10-16", "last_fingerprint": "{}"}


def _firm(tk, sizing, comp=80.0):
    return dict(_pick(tk, comp), sizing=dict(sizing))


def _run(mp, picks=(), entries=(), *, exit_items=(), exit_unavailable=False, **kw):
    """`Run` with a READABLE exit state (the plain harness reads row 10 as unreadable, which discloses
    "could not check" and so always sends) and the exit box the caller wants."""
    mp.setattr(cr._protective_resend, "exit_box_items",
               lambda *a, **k: (list(exit_items), exit_unavailable))
    states = kw.pop("states", None)
    states = {} if states is None else states
    states.setdefault(cr._PROTECTIVE_OPEN_ROW, dict(_OPEN_ROW))
    return Run(mp, picks, entries, states=states, **kw)


def _hot(day):
    """A leverage-held book whose cash record is stamped that morning (no stale-cash correction)."""
    return dict(HOT_INPUTS, cash_as_of=f"{day}T13:40:00+00:00")


def _skip_lines(r):
    return [m for m in r.logs if m.startswith("morning email skipped")]


# ── the subject and the preview state the pick's call ─────────────────────────

def test_a_leverage_held_day_subject_says_not_buying_for_the_pick_and_the_card(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")], budget_inputs=HOT_INPUTS)
    assert r.labels == ["morning-action"]
    assert r.subject == "DRISHTA · Not buying AAA, HUBB"            # no " · no sizes": nothing is a buy
    assert "AAA (not a buy)" in r.renders[-1]["preview_text"] and "HUBB (not a buy)" in r.renders[-1]["preview_text"]
    assert "HIGH CONVICTION" not in r.html and "TOP SCAN PICK · NOT A BUY AT 9:45 AM" in r.html.replace("\n", " ")
    assert r.html.count("⛔ Not buying today") == 1


def test_c1_the_calls_change_no_buy_name_no_fingerprint_and_no_sent_record(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")], budget_inputs=HOT_INPUTS)
    want_fp = cr._daily_action_fingerprint({"ticker": "AAA", "composite_score": 80.0}, [], True,
                                           new_ready=["HUBB"])
    assert r.states[cr._BUY_ROW]["last_fingerprint"] == want_fp
    assert json.loads(r.states[cr._MORNING_SENT_ROW]["last_fingerprint"])["names"] == ["AAA", "HUBB"]
    assert r.alloc_saved == []


def test_c4_the_render_crash_fallback_subject_carries_the_top_picks_kind(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")], budget_inputs=HOT_INPUTS,
            render_raises=lambda kw: kw["watchlist_state"] == "ok")
    assert r.labels == ["morning-action"]
    assert r.subject == "DRISHTA · Not buying AAA · Watchlist not shown"
    assert "AAA (not a buy)" in r.renders[-1]["preview_text"]


def test_the_cron_builds_the_subject_kinds_from_the_new_module():
    import inspect
    src = inspect.getsource(cr._run_scan)
    assert "email_day_call.subject_kinds(" in src
    assert src.count("kinds=_wl_kinds") == 4


# ── D9: a sized OTHER buy keeps the subject honest ────────────────────────────

def test_d9_a_firm_capped_pick_beside_a_sized_other_buy_never_reads_not_buying_alone(monkeypatch):
    r = _run(monkeypatch, [_firm("AAA", F.CEILING), _pick("BBB", 72.0)])
    assert r.labels == ["morning-action"]                           # an OTHER buy sends (it holds a buy)
    assert r.subject == "DRISHTA · Buy BBB · Not buying AAA · no sizes"
    # the sent record, the fingerprint and NEW SINCE still read only the pick and the cards
    assert json.loads(r.states[cr._MORNING_SENT_ROW]["last_fingerprint"])["names"] == ["AAA"]


def test_d9_on_a_normal_day_the_subject_does_not_list_the_other_picks(monkeypatch):
    r = _run(monkeypatch, [_pick("AAA"), _pick("BBB", 72.0)], [_entry("HUBB")])
    assert r.subject == "DRISHTA · Buy AAA, HUBB"


# ── the two additive budget keys (Q2 = a') ────────────────────────────────────

def _recording(mp):
    out = []
    real = cr.run_daily_budget

    def rec(*a, **k):
        res = real(*a, **k)
        out.append(res)
        return res
    mp.setattr(cr, "run_daily_budget", rec)
    return out


def test_the_keys_are_pass_twos_room_and_change_no_size_allocation_or_count(monkeypatch):
    results = _recording(monkeypatch)
    r = _run(monkeypatch, [_pick("AAA", 80.0, shares=24), _pick("BBB", 70.0, shares=24)])
    b = results[-1]["budget"]
    # budget 4,000: pass 1 sizes AAA 24 x $100 (left 1,600); pass 2 sizes BBB 16 from what is left
    assert b["left"] == pytest.approx(1600.0)
    assert b["left_after_others"] == pytest.approx(0.0)
    assert b["leverage_left_after_others"] == pytest.approx(b["leverage_left"] - 1600.0)
    assert results[-1]["per_ticker"]["BBB"]["shares"] == 16 and results[-1]["per_ticker"]["AAA"]["shares"] == 24
    assert results[-1]["written"] == 1 and [a["ticker"] for a in r.alloc_saved] == ["AAA"]   # BBB never written


def test_with_no_other_picks_the_keys_equal_pass_ones_room_after_its_own_allocations(monkeypatch):
    results = _recording(monkeypatch)
    _run(monkeypatch, [_pick("AAA", 80.0, shares=10)])
    b = results[-1]["budget"]
    assert b["left_after_others"] == pytest.approx(b["left"], abs=0.01)
    assert b["leverage_left_after_others"] == pytest.approx(b["leverage_left"], abs=0.01)


@pytest.mark.parametrize("kw", [dict(budget_inputs=HOT_INPUTS), dict(trades=None)],
                         ids=["called", "unknown"])
def test_a_state_that_is_not_ok_leaves_the_keys_none(monkeypatch, kw):
    results = _recording(monkeypatch)
    _run(monkeypatch, [_pick("AAA")], **kw)
    b = results[-1]["budget"]
    assert b["state"] != "ok"
    assert b["left_after_others"] is None and b["leverage_left_after_others"] is None


def test_pass_two_not_ok_leaves_the_keys_none_and_still_ready_reads_no_decision(monkeypatch):
    real = daily_budget.allocate
    calls = []

    def flaky(basis, *a, **k):
        calls.append(1)
        if len(calls) == 2:      # pass 2 only: the allocator's own non-ok result (every candidate unknown)
            return real({"state": "unknown", "reason": "pass two couldn't read"}, *a, **k)
        return real(basis, *a, **k)
    monkeypatch.setattr(daily_budget, "allocate", flaky)
    results = _recording(monkeypatch)
    r = _run(monkeypatch, [_pick("AAA", 80.0, shares=10), _pick("BBB", 70.0, shares=10)],
             still_ready=[{"ticker": "ETN", "score": 70.0}])
    b = results[-1]["budget"]
    assert b["state"] == "ok" and b["left"] > 0                         # pass 1's room is real ...
    assert b["left_after_others"] is None and b["leverage_left_after_others"] is None
    assert "ETN</span> — no decision. 📐 Size withheld" in " ".join(r.html.split())
    assert "Each is a buy" not in r.html                               # ... and is never read for the call


def test_d8_pass_two_used_the_room_so_still_ready_is_not_a_buy_though_pass_one_left_room(monkeypatch):
    results = _recording(monkeypatch)
    r = _run(monkeypatch, [_pick("AAA", 80.0, shares=24), _pick("BBB", 70.0, shares=24)],
             still_ready=[{"ticker": "ETN", "score": 70.0}])
    b = results[-1]["budget"]
    assert b["left"] > 0 and b["left_after_others"] == pytest.approx(0.0)
    t = " ".join(r.html.split())
    assert "ETN</span> — not a buy at 9:45 AM. 📐 Not sized: today&#x27;s new-position budget" in t
    assert "BBB" in t and "A buy; no size in this email" in t          # BBB itself is a (partial) buy


def test_d8_with_room_left_after_every_other_pick_still_ready_keeps_the_qd_relay(monkeypatch):
    r = _run(monkeypatch, [_pick("AAA", 80.0, shares=10), _pick("BBB", 70.0, shares=10)],
             still_ready=[{"ticker": "ETN", "score": 70.0}])
    assert "ETN</span>. A buy; no size in this email" in " ".join(r.html.split())


# ── the send gate ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("sizing,cause", [(F.CEILING, "single-name cap"), (F.CAPITAL, "net-capital cap")])
def test_gate_a_firm_capped_pick_alone_sends_nothing_and_logs_one_line(monkeypatch, sizing, cause):
    r = _run(monkeypatch, [_firm("AAA", sizing)])
    assert r.sent == [] and r.rc == 0 and r.saved == []                 # no dedup row, no sent record
    assert _skip_lines(r) == [f"{_SKIP}AAA ({cause})"]
    assert not r.notified                                              # a skipped morning is not a failure


def test_gate_a_firm_capped_card_alone_sends_nothing(monkeypatch):
    e = dict(_entry("XYZ"), sizing=dict(F.CEILING))
    r = _run(monkeypatch, [], [e])
    assert r.sent == [] and _skip_lines(r) == [f"{_SKIP}XYZ (single-name cap)"]


def test_gate_a_firm_capped_other_row_beside_a_firm_pick_names_both(monkeypatch):
    r = _run(monkeypatch, [_firm("AAA", F.CEILING), _firm("BBB", F.CAPITAL, 72.0)])
    assert r.sent == []
    assert _skip_lines(r) == [f"{_SKIP}AAA (single-name cap), BBB (net-capital cap)"]


def test_gate_the_sector_room_at_its_ceiling_is_a_firm_cap(monkeypatch):
    """The real allocator with the harness frame (Financials hold 13,000 of 14,000): a Financials
    pick's sector is at the ceiling and today's buys did not use the room."""
    p = dict(_pick("AAA"), sector="Financials")
    r = _run(monkeypatch, [p])
    assert r.sent == [] and _skip_lines(r) == [f"{_SKIP}AAA (sector cap)"]


def test_gate_a_firm_cap_beside_a_leverage_held_card_sends(monkeypatch):
    r = _run(monkeypatch, [_firm("AAA", F.CEILING)], [_entry("HUBB")], budget_inputs=HOT_INPUTS)
    assert r.labels == ["morning-action"] and _skip_lines(r) == []
    assert r.subject == "DRISHTA · Not buying AAA, HUBB"


def test_gate_a_firm_cap_beside_a_no_decision_card_sends(monkeypatch):
    e = {k: v for k, v in _entry("XYZ").items() if k != "sizing"}
    r = _run(monkeypatch, [_firm("AAA", F.CEILING)], [e])
    assert r.labels == ["morning-action"] and "NO DECISION" in r.html


def test_gate_a_firm_cap_beside_a_buy_anywhere_sends(monkeypatch):
    for picks, entries in (([_firm("AAA", F.CEILING)], [_entry("HUBB")]),          # a buy card
                           ([_firm("AAA", F.CEILING), _pick("BBB", 72.0)], []),    # a buy OTHER row
                           ([_pick("AAA")], [dict(_entry("XYZ"), sizing=dict(F.CEILING))])):   # a buy pick
        r = _run(monkeypatch, picks, entries)
        assert r.labels == ["morning-action"], picks


def test_gate_an_exit_item_keeps_the_email_and_the_exit_box(monkeypatch):
    items = [{"ticker": "ZZZ", "signal_type": "EXIT", "pnl_pct": -3.2, "dd_from_peak_pct": 12.0}]
    r = _run(monkeypatch, [_firm("AAA", F.CEILING)], exit_items=items)
    assert r.labels == ["morning-action"] and _skip_lines(r) == []
    assert "HANDLE EXITS BEFORE ENTERING NEW POSITIONS" in r.html and "ZZZ" in r.html
    assert r.subject == "DRISHTA · Sell ZZZ · Not buying AAA"
    watch = [{"ticker": "WWW", "signal_type": "STOP — WATCH CLOSE", "breach_timing": "watch"}]
    assert _run(monkeypatch, [_firm("AAA", F.CEILING)], exit_items=watch).labels == ["morning-action"]


def test_gate_an_exit_check_that_could_not_run_keeps_the_email(monkeypatch):
    r = _run(monkeypatch, [_firm("AAA", F.CEILING)], exit_unavailable=True)
    assert r.labels == ["morning-action"] and _skip_lines(r) == []
    assert "could not" in r.html.lower() or "couldn" in r.html.lower()


def test_gate_the_plain_harness_reads_the_exit_row_as_unreadable_so_it_sends(monkeypatch):
    """Control: with row 10 unreadable the exit check is disclosed ("could not check") and the email goes."""
    r = Run(monkeypatch, [_firm("AAA", F.CEILING)])
    assert r.labels == ["morning-action"]


def test_gate_an_unchecked_watchlist_keeps_the_email(monkeypatch):
    r = _run(monkeypatch, [_firm("AAA", F.CEILING)], wl_raises=True)
    assert r.labels == ["morning-action"] and _skip_lines(r) == []
    assert "Watchlist names couldn't be checked" in r.html.replace("&#x27;", "'")


def test_gate_still_ready_alone_never_sends_and_never_rescues_a_skip(monkeypatch):
    r = _run(monkeypatch, [], [], still_ready=[{"ticker": "ETN", "score": 70.0}])
    assert r.sent == []
    r = _run(monkeypatch, [_firm("AAA", F.CEILING)], still_ready=[{"ticker": "ETN", "score": 70.0}])
    assert r.sent == [] and len(_skip_lines(r)) == 1              # a Still Ready line is not a counted part


def test_gate_a_skipped_morning_writes_no_dedup_row_and_a_later_send_is_fresh(monkeypatch):
    states = {}
    a = _run(monkeypatch, [_firm("AAA", F.CEILING)], states=states)
    assert a.sent == [] and cr._BUY_ROW not in states and cr._MORNING_SENT_ROW not in states
    b = _run(monkeypatch, [_pick("AAA")], states=states)
    assert b.labels == ["morning-action"] and "NEW SINCE" not in b.html


def test_gate_a_trend_hold_or_no_name_day_still_logs_its_own_line_not_the_skip_line(monkeypatch):
    r = _run(monkeypatch, [], [])
    assert r.sent == [] and _skip_lines(r) == []
    assert any("no top pick and no newly Ready Watchlist name — no email." in m for m in r.logs)


# ── the time-context matrix ───────────────────────────────────────────────────

def _edt(h, m, day=16):
    return _ET.localize(datetime.datetime(2027, 3, day, h, m))          # EDT (from 2027-03-14)


def test_time_a_held_day_at_0945_is_skipped_then_a_name_sized_at_the_edt_1045_slot_sends_fresh(monkeypatch):
    states = {}
    fresh = dict(BUDGET_INPUTS, cash_as_of="2027-03-16T13:40:00+00:00")
    a = _run(monkeypatch, [_firm("AAA", F.CEILING)], states=states, now=_edt(9, 45), budget_inputs=fresh)
    assert a.sent == [] and len(_skip_lines(a)) == 1
    b = _run(monkeypatch, [_pick("AAA")], states=states, now=_edt(10, 45), budget_inputs=fresh)
    assert b.labels == ["morning-action"]
    assert "NEW SINCE" not in b.html and "→ Buy today" in b.html          # sized, sent fresh
    assert b.subject == "DRISHTA · Buy AAA"


def test_time_a_saturday_force_run_is_skipped_the_same_way(monkeypatch):
    sat = _ET.localize(datetime.datetime(2026, 12, 26, 9, 45))
    r = _run(monkeypatch, [_firm("AAA", F.CEILING)], now=sat, force=True)
    assert r.sent == [] and _skip_lines(r) == [f"{_SKIP}AAA (single-name cap)"]


def test_time_a_saturday_force_run_that_sends_dates_its_header_with_the_runs_clock(monkeypatch):
    sat = _ET.localize(datetime.datetime(2026, 12, 26, 9, 45))
    r = Run(monkeypatch, [_pick("AAA")], budget_inputs=_hot("2026-12-26"), now=sat, force=True)
    assert "NOT A BUY AT 9:45 AM" in " ".join(r.html.split())


def test_time_the_2026_11_27_half_day_reads_its_own_clock(monkeypatch):
    half = _ET.localize(datetime.datetime(2026, 11, 27, 12, 45))
    r = Run(monkeypatch, [_pick("AAA")], budget_inputs=_hot("2026-11-27"), now=half)
    t = " ".join(r.html.split())
    assert "NOT A BUY AT 12:45 PM" in t and "AT 9:45" not in t


def test_time_the_first_est_monday_reads_the_0945_slot(monkeypatch):
    mon = _ET.localize(datetime.datetime(2026, 11, 2, 9, 45))
    r = Run(monkeypatch, [_pick("AAA")], budget_inputs=_hot("2026-11-02"), now=mon)
    assert "NOT A BUY AT 9:45 AM" in " ".join(r.html.split())


# ── EmailKindFlipNoResend: the KNOWN GAP, pinned as today's behaviour ─────────

def test_known_gap_EmailKindFlipNoResend_a_name_sized_at_1045_after_a_not_a_buy_0945_is_not_resent(monkeypatch):
    """NOT chosen behaviour: the fingerprint keys on the pick, the exits and the new Ready names, never
    the kinds, so a pick that read "NOT A BUY AT 9:45 AM" and is sized at the EDT 10:45 slot (the
    leverage hold lifted) is not re-sent and carries no NEW SINCE tag. Logged row: EmailKindFlipNoResend
    (M · buy; due before 2027-03-14, one fix with MorningEmailShrinkResend and EmailCallUpgradeNoSend).
    When that row ships, this test changes with it."""
    states = {}
    hot = _hot("2027-03-16")
    ok = dict(BUDGET_INPUTS, cash_as_of="2027-03-16T13:40:00+00:00")
    a = _run(monkeypatch, [_pick("AAA")], states=states, now=_edt(9, 45), budget_inputs=hot)
    assert a.labels == ["morning-action"] and "NOT A BUY AT 9:45 AM" in " ".join(a.html.split())
    b = _run(monkeypatch, [_pick("AAA")], states=states, now=_edt(10, 45), budget_inputs=ok)
    assert b.sent == []
    assert any("morning action unchanged since last send" in m for m in b.logs)


def test_the_morning_email_module_still_has_the_two_unchanged_sentences():
    assert morning_email.UNSIZED_BUY_ONE.startswith("A buy; no size in this email")
    assert morning_email.UNSIZED_BUY_EACH.startswith("Each is a buy; no size in this email")

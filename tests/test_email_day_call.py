"""HeldDayEmailBuyWords: `stock_analyzer.email_day_call`, the decision the morning email states for the
names it prints no size for (the top scan pick, the OTHER picks, the Still Ready line), the subject
grouping those calls feed, and the send gate (a morning with no buy and every name held by a firm
per-name cap sends nothing).

Pins (the plan's tests D1-D9 + the send-gate classifier; docs: c:/tmp/planner_1229/held_day_wording.md):
  * D1  `day_call`: the R1 table, row by row (leverage room first, a tie names leverage, a missing /
        NaN / bool / inf figure makes no claim, the `left == 0` and `left > 0` boundaries).
  * D2  parity with the REAL producer: `daily_budget.allocate` + `apply_to_sizing` on a real F-255 size,
        then `decide(card)` states exactly what `day_call(budget)` states; two documented optimism pins.
  * D3  `decide(note_kind="pick")` never moves the kind, and its line is Home's pick-card note.
  * D4  `other_groups`: grouped by call, buys first, no input mutation, garbage never raises.
  * D5  never a buy without an order line; never "not a buy" on a budget that wasn't read.
  * D6  the module reads no clock.
  * D7 / D9  `subject_kinds`, `subject_buy_names`.
  * D8  Still Ready reads the room left AFTER the cron sizes every other pick (pass 2); pass 2 not "ok"
        is no decision, never a fall back to pass 1.
"""
import ast
import copy
from pathlib import Path

import pytest

from stock_analyzer import budget_view, daily_budget, hold_reasons, morning_email, pick_order
from stock_analyzer import email_day_call as E
from stock_analyzer import watchlist_card_call as C
from tests import _card_call_grid as G
from tests import _held_day_fixtures as F

_NO_READ = ("Size withheld — today's new-position budget couldn't be checked "
            "(a required input was unavailable).")
_LEV_ROOM = ("Not buying today: what's left of the room under your 2.25× leverage limit buys less "
             "than one share.")
_USED = ("Not sized: today's new-position budget (40% of net capital) is already used. "
         "Resets tomorrow.")
_NET = "Not sized: net capital is at or below zero, so there is no new-position budget today."


def _ok(left, lev=None, **kw):
    b = {"state": "ok", "left": left, "leverage_max": 2.25}
    if lev is not None:
        b["leverage_left"] = lev
    b.update(kw)
    return b


def _kl(res):
    return res["kind"], res["line"]


# ── D1: the day call, row by row ──────────────────────────────────────────────

@pytest.mark.parametrize("budget", [None, "x", 5, [], {}, {"state": None}, {"state": "weird"}])
def test_d1_a_budget_that_is_not_a_readable_dict_is_no_decision(budget):
    assert _kl(E.day_call(budget, "9:45 AM")) == (E.KIND_NO_DECISION, _NO_READ)


def test_d1_unknown_state_is_no_decision_with_its_own_reason():
    got = E.day_call({"state": "unknown", "reason": "the trade log couldn't be read"}, "9:45 AM")
    assert _kl(got) == (E.KIND_NO_DECISION,
                        "Size withheld — today's new-position budget couldn't be checked "
                        "(the trade log couldn't be read).")
    assert _kl(E.day_call({"state": "unknown"}, None)) == (E.KIND_NO_DECISION, _NO_READ)
    hostile = E.day_call({"state": "unknown", "reason": F.LEV_WHY.replace("account", "<b>x</b>")}, None)
    assert hostile["kind"] == E.KIND_NO_DECISION and "<b>x</b>" in hostile["line"]   # escaped at the sink


def test_d1_called_by_leverage_is_not_a_buy_with_the_budgets_own_reason():
    b = {"state": "called", "called_by": "leverage", "leverage_max": 2.25, "reason": F.LEV_WHY}
    assert _kl(E.day_call(b, "9:45 AM")) == (E.KIND_NOT_TODAY, f"Not buying today: {F.LEV_WHY}.")
    bare = {"state": "called", "called_by": "leverage", "leverage_max": 2.25}
    assert _kl(E.day_call(bare, None)) == (
        E.KIND_NOT_TODAY, "Not buying today: account leverage is at or above your 2.25× limit.")


@pytest.mark.parametrize("called_by", [None, "", "net", "other"])
def test_d1_called_without_a_leverage_cause_is_net_capital(called_by):
    assert _kl(E.day_call({"state": "called", "called_by": called_by}, "9:45 AM")) == (
        E.KIND_NOT_TODAY, _NET)


@pytest.mark.parametrize("left", [0.0, 0, -5, -0.01])
def test_d1_the_day_budget_at_or_below_zero_is_not_a_buy(left):
    assert _kl(E.day_call(_ok(left, 1e6), "9:45 AM")) == (E.KIND_NOT_TODAY, _USED)


@pytest.mark.parametrize("left", [0.01, 1.0, 2980, 1e6])
def test_d1_the_day_budget_above_zero_is_a_buy_the_email_relays(left):
    got = E.day_call(_ok(left, 1e6), "9:45 AM")
    assert got["kind"] == E.KIND_BUY and got["line"] is None and got["phrase"] is None


@pytest.mark.parametrize("lev", [0.0, 0, -1.0, -0.01])
def test_d1_the_leverage_room_at_or_below_zero_is_not_a_buy_even_with_day_budget_left(lev):
    assert _kl(E.day_call(_ok(2980, lev), "9:45 AM")) == (E.KIND_NOT_TODAY, _LEV_ROOM)


def test_d1_a_tie_names_leverage_not_the_day_budget():
    assert _kl(E.day_call(_ok(0.0, 0.0), "9:45 AM")) == (E.KIND_NOT_TODAY, _LEV_ROOM)


def test_d1_left_zero_with_leverage_room_left_names_the_day_budget():
    assert _kl(E.day_call(_ok(0.0, 500.0), "9:45 AM")) == (E.KIND_NOT_TODAY, _USED)


@pytest.mark.parametrize("lev", [None, float("nan"), float("inf"), True, False, "x"])
def test_d1_an_unreadable_leverage_figure_makes_no_claim_so_the_day_budget_decides(lev):
    b = _ok(2980)
    b["leverage_left"] = lev
    assert E.day_call(b, None)["kind"] == E.KIND_BUY
    b0 = _ok(0.0)
    b0["leverage_left"] = lev
    assert _kl(E.day_call(b0, None)) == (E.KIND_NOT_TODAY, _USED)


@pytest.mark.parametrize("left", [None, float("nan"), float("inf"), -float("inf"), True, "x"])
def test_d1_no_readable_room_figure_at_all_is_no_decision(left):
    b = {"state": "ok", "left": left, "leverage_left": left, "leverage_max": 2.25}
    assert _kl(E.day_call(b, "9:45 AM")) == (E.KIND_NO_DECISION, _NO_READ)
    assert E.day_call({"state": "ok", "leverage_max": 2.25}, None)["kind"] == E.KIND_NO_DECISION


def test_d1_the_phrase_dates_a_not_a_buy_and_a_no_decision_is_undated():
    assert E.day_call(_ok(0.0, 5.0), "9:45 AM")["phrase"] == "not a buy at 9:45 AM"
    assert E.day_call(_ok(0.0, 5.0), "10:45 AM")["phrase"] == "not a buy at 10:45 AM"
    for slot in (None, "", "  ", 0, 5):
        assert E.day_call(_ok(0.0, 5.0), slot)["phrase"] == "not a buy today"
    assert E.day_call(None, "9:45 AM")["phrase"] == "no decision"
    assert E.header_label(E.KIND_NOT_TODAY, "9:45 AM") == "NOT A BUY AT 9:45 AM"
    assert E.header_label(E.KIND_NOT_TODAY, None) == "NOT A BUY TODAY"
    assert E.header_label(E.KIND_NO_DECISION, "9:45 AM") == "NO DECISION"
    assert E.header_label(E.KIND_BUY, "9:45 AM") == ""


@pytest.mark.parametrize("bad", [None, 0, [], {}, "x", float("nan"), object()])
def test_d1_garbage_never_raises_and_is_never_a_buy(bad):
    for fn in (lambda: E.day_call(bad, bad), lambda: E.pick_call(bad, bad),
               lambda: E.other_groups(bad, bad, bad), lambda: E.still_ready_tail(bad, bad, bad),
               lambda: E.subject_kinds(bad, bad, bad), lambda: E.subject_buy_names(bad, bad, bad, bad),
               lambda: E.send_gate(bad, bad, bad, bad, exit_items=bad, exit_check_unavailable=bad,
                                   watchlist_ok=bad)):
        fn()
    assert E.day_call(bad, bad)["kind"] != E.KIND_BUY
    assert E.pick_call(bad, bad)["kind"] != E.KIND_BUY


# ── D2: parity with the real producer ─────────────────────────────────────────

_BASIS_OK = {"state": "ok", "basis": 10000.0, "reason": None, "lag_adjustment": 0.0,
             "leverage_room": 1e9, "leverage_max": 2.25}
_F255 = {"shares": 6, "total_cost": 600.0, "stop": 90.0, "stop_pct": 10.0, "port_pct": 6.0,
         "entry_lo": 99.0, "entry_hi": 101.0, "uncapped_shares": 6, "ceiling_capped": False,
         "risk_budget": 100.0, "portfolio_value": 20000.0, "sizing_version": 3}


def _produce(basis, logged=None, allocs=None, shares=6):
    """The real allocator on a real F-255 size: (the lane card it produces, the budget the engine
    publishes: state / reason / left / leverage_left / leverage_max / called_by from the same result)."""
    sz = dict(_F255, shares=shares, total_cost=shares * 100.0, uncapped_shares=shares)
    cand = {"ticker": "LIN", "composite": 70.0, "momentum": 50.0, "is_etf": False, "price": 100.0,
            "sizing": sz}
    res = daily_budget.allocate(basis, {} if logged is None else logged,
                                {} if allocs is None else allocs, [cand])
    card = {"ticker": "LIN", "sizing": daily_budget.apply_to_sizing(sz, res["per_ticker"]["LIN"])}
    budget = {"state": res["state"], "reason": res.get("reason"), "left": res["left"],
              "leverage_left": res["leverage_left"], "leverage_max": basis.get("leverage_max"),
              "called_by": res.get("called_by")}
    return card, budget, res


_PARITY = {
    "called_leverage": dict(basis={"state": "called", "called_by": "leverage", "leverage_max": 2.25,
                                   "reason": F.LEV_WHY}),
    "called_net_capital": dict(basis={"state": "called", "reason": "net capital is at or below zero"}),
    "leverage_room_gone": dict(basis=dict(_BASIS_OK, leverage_room=0.0)),
    "tie_leverage_and_day_both_zero": dict(basis=dict(_BASIS_OK, leverage_room=0.0),
                                           logged={"X": 4000.0}),
    "day_budget_used": dict(basis=_BASIS_OK, logged={"X": 4000.0}),
}


@pytest.mark.parametrize("name", sorted(_PARITY))
def test_d2_the_card_the_real_allocator_makes_states_what_the_day_call_states(name):
    card, budget, res = _produce(**_PARITY[name])
    called = budget["state"] == "called"
    got = C.decide(card, called=called)
    want = E.day_call(budget, "9:45 AM")
    assert got["kind"] == want["kind"] == E.KIND_NOT_TODAY, name
    assert got["line"] == want["line"], name


def test_d2_the_three_b1_cases_name_the_right_room():
    # left > 0 with the leverage room at zero: leverage (the live regime, 12-28 ran 2.24-2.42x)
    card, b, res = _produce(basis=dict(_BASIS_OK, leverage_room=0.0))
    assert res["left"] > 0 and b["leverage_left"] == 0 and res["state"] == "ok"
    assert E.day_call(b, None)["line"] == C.decide(card)["line"] == _LEV_ROOM
    # left == 0 and leverage_left == 0: the tie names leverage
    card, b, res = _produce(basis=dict(_BASIS_OK, leverage_room=0.0), logged={"X": 4000.0})
    assert b["left"] == 0 and b["leverage_left"] == 0
    assert E.day_call(b, None)["line"] == C.decide(card)["line"] == _LEV_ROOM
    # left == 0 with leverage room left: the day budget used
    card, b, res = _produce(basis=_BASIS_OK, logged={"X": 4000.0})
    assert b["left"] == 0 and b["leverage_left"] > 0
    assert E.day_call(b, None)["line"] == C.decide(card)["line"] == _USED


def test_d2_documented_optimism_room_above_zero_but_under_one_share():
    """Not a parity case: the email relays "a buy" because it cannot know a Still Ready name's price;
    Home's lane card for a real size says "not sized". Q-D's tail covers it (rank rule 1)."""
    card, b, res = _produce(basis=_BASIS_OK, logged={"X": 3950.0})          # $50 left, a share is $100
    assert b["left"] == pytest.approx(50.0)
    assert C.decide(card)["kind"] == C.KIND_NOT_TODAY
    assert E.day_call(b, None)["kind"] == E.KIND_BUY


def test_d2_documented_optimism_room_above_zero_but_under_the_partial_floor():
    card, b, res = _produce(basis=_BASIS_OK, logged={"X": 3850.0})          # $150 = 1 of 6 shares
    assert b["left"] == pytest.approx(150.0)
    assert C.decide(card)["kind"] == C.KIND_NOT_TODAY
    assert E.day_call(b, None)["kind"] == E.KIND_BUY


# ── D8: the room left AFTER the cron sizes every other pick ───────────────────

def test_d8_pass_two_used_the_room_is_not_a_buy():
    b = _ok(2980, 5000.0, left_after_others=0.0, leverage_left_after_others=5000.0)
    assert _kl(E.day_call(b, "9:45 AM")) == (E.KIND_NOT_TODAY, _USED)
    b = _ok(2980, 5000.0, left_after_others=100.0, leverage_left_after_others=0.0)
    assert _kl(E.day_call(b, "9:45 AM")) == (E.KIND_NOT_TODAY, _LEV_ROOM)


def test_d8_pass_two_leaving_room_is_a_buy_even_when_pass_one_read_zero():
    b = _ok(0.0, 0.0, left_after_others=300.0, leverage_left_after_others=300.0)
    assert E.day_call(b, None)["kind"] == E.KIND_BUY


def test_d8_pass_two_not_ok_is_no_decision_never_a_fall_back_to_pass_one():
    b = _ok(2980, 5000.0, left_after_others=None, leverage_left_after_others=None)
    assert _kl(E.day_call(b, "9:45 AM")) == (E.KIND_NO_DECISION, _NO_READ)
    # the same with pass 1's room used up: still no decision (pass 1's figures are not read)
    b = _ok(0.0, 0.0, left_after_others=None, leverage_left_after_others=None)
    assert E.day_call(b, None)["kind"] == E.KIND_NO_DECISION


def test_d8_a_budget_without_the_keys_is_decided_by_its_own_room_figures():
    assert E.day_call(_ok(2980, 5000.0), None)["kind"] == E.KIND_BUY
    assert E.day_call(_ok(0.0, 5000.0), None)["kind"] == E.KIND_NOT_TODAY


def test_d8_the_after_keys_never_override_a_called_or_unknown_state():
    keys = dict(left_after_others=900.0, leverage_left_after_others=900.0)
    assert E.day_call(dict(F.BUDGET_CALLED_LEV, **keys), None)["kind"] == E.KIND_NOT_TODAY
    assert E.day_call(dict(F.BUDGET_UNKNOWN_STATE, **keys), None)["kind"] == E.KIND_NO_DECISION


# ── D3: the pick note kind ────────────────────────────────────────────────────

_GRID = [(cid, c, called) for cid, c, called in G.GRID + G.HOSTILE_CASES]


@pytest.mark.parametrize("cid,card,called", _GRID, ids=[g[0] for g in _GRID])
def test_d3_note_kind_never_moves_the_kind(cid, card, called):
    lane, pick = C.decide(card, called=called), C.decide(card, called=called, note_kind="pick")
    assert lane["kind"] == pick["kind"] and lane["order"] == pick["order"]
    assert lane["badge"] == pick["badge"] and lane["tone"] == pick["tone"]


@pytest.mark.parametrize("cid,card,called", _GRID, ids=[g[0] for g in _GRID])
def test_d3_the_default_output_is_unchanged_and_the_pick_line_is_homes_pick_note(cid, card, called):
    assert C.decide(card, called=called) == C.decide(card, called=called, note_kind="lane")
    sz = card.get("sizing")
    pick = C.decide(card, called=called, note_kind="pick")
    note = budget_view.card_note(sz, "pick", called)
    shares = sz.get("shares") if isinstance(sz, dict) else None
    sized = isinstance(shares, (int, float)) and not isinstance(shares, bool) and shares > 0
    if (not sized and isinstance(note, str) and note.strip()
            and note != hold_reasons.budget_note(hold_reasons.BUDGET_RESERVED)
            and isinstance(sz, dict) and card.get("sizing_failed") is not True):
        assert pick["line"] == note


def test_d3_an_exhausted_pick_reads_one_of_todays_picks_and_a_lane_card_does_not():
    card = G.card(G.unsized(budget_exhausted=True))
    assert C.decide(card, note_kind="pick")["line"].startswith("One of today's picks — not sized")
    assert C.decide(card)["line"].startswith("Not sized: today's new-position budget")


def test_d3_pick_call_is_decide_with_the_pick_note():
    p = F.pick(sizing=F.EXHAUSTED)
    assert E.pick_call(p, F.BUDGET_OK) == C.decide(p, called=False, note_kind="pick")
    assert E.pick_call(p, F.BUDGET_CALLED_NET) == C.decide(p, called=True, note_kind="pick")


# ── D4: the OTHER picks, grouped by call ──────────────────────────────────────

def _o(tk, sizing):
    return F.other(tk, sizing)


def test_d4_a_called_day_is_one_not_a_buy_group_holding_every_row_with_one_line():
    rows = [_o("CCC", F.LEVERAGE_HELD), _o("DDD", F.LEVERAGE_HELD), _o("EEE", F.LEVERAGE_HELD)]
    groups = E.other_groups(rows, F.BUDGET_CALLED_LEV, "9:45 AM")
    assert len(groups) == 1
    g = groups[0]
    assert g["kind"] == E.KIND_NOT_TODAY and g["tickers"] == ["CCC", "DDD", "EEE"]
    assert g["label"] == "NOT A BUY AT 9:45 AM" and g["line"].startswith("Not buying today: account leverage")


def test_d4_buys_first_then_not_a_buy_then_no_decision_in_head_order_within_a_group():
    rows = [_o("N1", F.EXHAUSTED), _o("B1", F.BUY_SZ), _o("D1", F.BUDGET_UNKNOWN),
            _o("N2", F.EXHAUSTED), _o("B2", F.BUY_SZ), _o("D2", None)]
    rows[-1] = {"ticker": "D2"}                                      # no sizing key at all
    groups = E.other_groups(rows, F.BUDGET_OK, "9:45 AM")
    assert [g["kind"] for g in groups] == [E.KIND_BUY, E.KIND_NOT_TODAY, E.KIND_NO_DECISION,
                                           E.KIND_NO_DECISION]
    assert [g["tickers"] for g in groups] == [["B1", "B2"], ["N1", "N2"], ["D1"], ["D2"]]
    buy = groups[0]
    assert buy["line"] == morning_email.UNSIZED_BUY_EACH and buy["label"] is None
    assert groups[1]["line"].startswith("One of today's picks — not sized: today's new-position budget")
    assert groups[2]["label"] == "NO DECISION" and groups[3]["label"] == "NO DECISION"


def test_d4_one_buy_row_reads_the_singular_call():
    groups = E.other_groups([_o("B1", F.BUY_SZ)], F.BUDGET_OK, "9:45 AM")
    assert groups[0]["line"] == morning_email.UNSIZED_BUY_ONE


def test_d4_rows_with_different_lines_form_separate_groups():
    rows = [_o("N1", F.EXHAUSTED), _o("N2", F.LEVERAGE_HELD), _o("N3", F.EXHAUSTED)]
    groups = E.other_groups(rows, F.BUDGET_OK, None)
    assert [g["tickers"] for g in groups] == [["N1", "N3"], ["N2"]]
    assert all(g["label"] == "NOT A BUY TODAY" for g in groups)


def test_d4_the_input_is_never_mutated_and_rows_are_the_callers_dicts():
    rows = [_o("B1", F.BUY_SZ), _o("N1", F.EXHAUSTED)]
    before = copy.deepcopy(rows)
    groups = E.other_groups(rows, F.BUDGET_OK, "9:45 AM")
    assert rows == before
    assert groups[0]["picks"][0] is rows[0] and groups[1]["picks"][0] is rows[1]


def test_d4_no_rows_no_groups_and_non_dict_rows_are_skipped():
    assert E.other_groups([], F.BUDGET_OK, "9:45 AM") == []
    assert E.other_groups(None, F.BUDGET_OK, "9:45 AM") == []
    assert [g["tickers"] for g in E.other_groups([None, "x", _o("B1", F.BUY_SZ)], F.BUDGET_OK, None)] == [["B1"]]


# ── Still Ready's tail ────────────────────────────────────────────────────────

def test_still_ready_a_buy_relay_keeps_the_default_tail():
    assert E.still_ready_tail([{"ticker": "BBB"}], _ok(2980, 5000.0), "9:45 AM") is None


def test_still_ready_a_not_a_buy_tail_is_dated_and_carries_homes_line():
    assert E.still_ready_tail([{"ticker": "BBB"}], F.BUDGET_CALLED_LEV, "9:45 AM") == (
        f" — not a buy at 9:45 AM. 📐 Not buying today: {F.LEV_WHY}.")
    assert E.still_ready_tail(["BBB"], _ok(0.0, 5.0), None) == f" — not a buy today. 📐 {_USED}"


def test_still_ready_a_no_decision_tail_is_undated_with_no_per_part_pointer():
    t = E.still_ready_tail([{"ticker": "BBB"}], F.BUDGET_UNKNOWN_STATE, "9:45 AM")
    assert t == (" — no decision. 📐 Size withheld — today's new-position budget couldn't be checked "
                 "(the trade log couldn't be read).")
    assert morning_email._GROW_STATES_CALL not in t


def test_still_ready_nothing_to_say_without_names():
    assert E.still_ready_tail([], F.BUDGET_CALLED_LEV, "9:45 AM") is None
    assert E.still_ready_tail(None, F.BUDGET_CALLED_LEV, "9:45 AM") is None


def test_still_ready_parts_take_a_tail_and_default_to_the_qd_sentence():
    sr = [{"ticker": "ETN"}, {"ticker": "MU"}]
    assert morning_email.still_ready_parts(sr)[2] == ". " + morning_email.UNSIZED_BUY_EACH
    assert morning_email.still_ready_parts(sr, tail=None)[2] == ". " + morning_email.UNSIZED_BUY_EACH
    assert morning_email.still_ready_parts(sr, tail=" — no decision.") == (
        "Still Ready since yesterday: ", "ETN, MU", " — no decision.")
    assert morning_email.still_ready_line(sr) == (
        "Still Ready since yesterday: ETN, MU. " + morning_email.UNSIZED_BUY_EACH)
    assert morning_email.still_ready_parts(None, tail=" x") is None


# ── D5: never a buy without a size; never "not a buy" on a budget nobody read ─

@pytest.mark.parametrize("cid,card,called", _GRID, ids=[g[0] for g in _GRID])
def test_d5_a_pick_or_other_row_is_a_buy_only_with_an_order_line(cid, card, called):
    budget = F.BUDGET_CALLED_NET if called else F.BUDGET_OK
    pick = dict(card, ticker="AAA")
    sz = card.get("sizing")
    has_line = isinstance(sz, dict) and pick_order.order_line(sz, mode=pick_order.MORNING) is not None
    assert (E.pick_call(pick, budget)["kind"] == E.KIND_BUY) == (
        has_line and card.get("sizing_failed") is not True and C.decide(card)["kind"] == E.KIND_BUY)
    groups = E.other_groups([pick], budget, "9:45 AM")
    assert (groups[0]["kind"] == E.KIND_BUY) == (E.pick_call(pick, budget)["kind"] == E.KIND_BUY)
    if groups[0]["kind"] == E.KIND_BUY:
        assert has_line


@pytest.mark.parametrize("budget", [None, "x", {}, {"state": "unknown"}, {"state": "weird"},
                                    {"state": "unknown", "left": 5000.0, "leverage_left": 5000.0}])
def test_d5_a_budget_nobody_read_is_never_a_not_a_buy_and_never_a_buy(budget):
    got = E.day_call(budget, "9:45 AM")
    assert got["kind"] == E.KIND_NO_DECISION
    assert E.still_ready_tail([{"ticker": "BBB"}], budget, "9:45 AM").startswith(" — no decision.")


def test_d5_a_firm_marker_passes_through_a_non_ok_state_as_not_a_buy():
    """F2: an F-255 marker (ceiling / capital infeasible) is PASSTHROUGH in a non-ok state, so its
    "not a buy" is the name's own cap, not a claim about the unread budget."""
    p = F.pick(sizing=F.CEILING)
    got = E.pick_call(p, F.BUDGET_UNKNOWN_STATE)
    assert got["kind"] == E.KIND_NOT_TODAY and "single-name cap" in got["line"]


def test_d5_the_still_ready_relay_only_on_an_ok_state_with_room():
    for b, want in [(_ok(1.0, 1.0), E.KIND_BUY), (_ok(1.0, 0.0), E.KIND_NOT_TODAY),
                    (_ok(0.0, 1.0), E.KIND_NOT_TODAY), (F.BUDGET_CALLED_LEV, E.KIND_NOT_TODAY),
                    (F.BUDGET_CALLED_NET, E.KIND_NOT_TODAY), (F.BUDGET_UNKNOWN_STATE, E.KIND_NO_DECISION)]:
        assert E.day_call(b, None)["kind"] == want
        relay = E.still_ready_tail([{"ticker": "B"}], b, None) is None
        assert relay == (want == E.KIND_BUY)


# ── D6: no clock ──────────────────────────────────────────────────────────────

_SRC = Path(E.__file__).read_text(encoding="utf-8")


def test_d6_the_module_reads_no_clock_and_imports_no_clock_module():
    tree = ast.parse(_SRC)
    imported = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom):
            imported |= {a.name for a in n.names} | {n.module or ""}
        elif isinstance(n, ast.Import):
            imported |= {a.name for a in n.names}
    for bad in ("market_time", "session_phase", "budget_room", "datetime", "date", "time", "streamlit",
                "db", "requests"):
        assert bad not in imported, bad
    attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert not ({"now", "today", "utcnow", "now_et", "today_et"} & attrs)


@pytest.mark.parametrize("slot", ["9:45 AM", "10:45 AM", "12:45 PM", "5:00 PM", None])
def test_d6_the_slot_only_dates_the_phrase_the_decision_and_line_are_the_same(slot):
    base = E.day_call(F.BUDGET_CALLED_LEV, "9:45 AM")
    got = E.day_call(F.BUDGET_CALLED_LEV, slot)
    assert (got["kind"], got["line"]) == (base["kind"], base["line"])
    assert [g["line"] for g in E.other_groups([_o("C", F.EXHAUSTED)], F.BUDGET_OK, slot)] == [
        g["line"] for g in E.other_groups([_o("C", F.EXHAUSTED)], F.BUDGET_OK, "9:45 AM")]


# ── D7 / D9: the subject's grouping ───────────────────────────────────────────

def test_d7_the_top_picks_kind_is_included_and_a_watchlist_duplicate_does_not_override_it():
    p = F.pick("AAA", F.LEVERAGE_HELD)
    entries = [F.entry("AAA"), F.entry("LIN", F.EXHAUSTED), F.entry("OK1")]       # AAA is a sized buy here
    got = E.subject_kinds(p, entries, F.BUDGET_OK)
    assert got["AAA"] == E.KIND_NOT_TODAY                                   # the pick's own kind wins
    assert got["LIN"] == E.KIND_NOT_TODAY and got["OK1"] == E.KIND_BUY


def test_d7_a_buy_pick_is_a_buy_and_no_pick_means_entries_only():
    assert E.subject_kinds(F.pick("AAA"), [], F.BUDGET_OK) == {"AAA": E.KIND_BUY}
    assert E.subject_kinds(None, [F.entry("LIN", F.EXHAUSTED)], F.BUDGET_OK) == {"LIN": E.KIND_NOT_TODAY}
    assert E.subject_kinds(F.pick("AAA", {}), [], F.BUDGET_OK) == {"AAA": E.KIND_NO_DECISION}


def test_d9_other_buys_join_the_buy_group_only_when_nothing_else_is_a_buy():
    names = ["AAA", "LIN"]
    kinds = {"AAA": E.KIND_NOT_TODAY, "LIN": E.KIND_NOT_TODAY}
    others = [_o("CCC", F.BUY_SZ), _o("DDD", F.EXHAUSTED), _o("EEE", F.BUY_SZ)]
    assert E.subject_buy_names(names, kinds, others, F.BUDGET_OK) == ["AAA", "LIN", "CCC", "EEE"]
    # a buy already in the group: the list is untouched (a normal day's subject is unchanged)
    assert E.subject_buy_names(["AAA", "LIN"], {"LIN": E.KIND_NOT_TODAY}, others, F.BUDGET_OK) == ["AAA", "LIN"]
    # no OTHER buys: untouched
    assert E.subject_buy_names(names, kinds, [_o("DDD", F.EXHAUSTED)], F.BUDGET_OK) == names
    assert E.subject_buy_names(names, kinds, [], F.BUDGET_OK) == names


def test_d9_the_subject_then_holds_a_buy_beside_a_not_buying_pick():
    names = ["AAA"]
    kinds = {"AAA": E.KIND_NOT_TODAY}
    got = E.subject_buy_names(names, kinds, [_o("CCC", F.BUY_SZ)], F.BUDGET_OK)
    assert morning_email.subject([], got, sizes_shown=False, watchlist_unchecked=False, new_names=[],
                                 kinds=kinds) == "DRISHTA · Buy CCC · Not buying AAA · no sizes"


# ── the pointer ───────────────────────────────────────────────────────────────

def test_needs_pointer_when_any_part_is_not_a_buy():
    assert E.needs_pointer([E.KIND_BUY, E.KIND_BUY]) is False
    assert E.needs_pointer([]) is False
    assert E.needs_pointer([E.KIND_BUY, E.KIND_NOT_TODAY]) is True
    assert E.needs_pointer([E.KIND_NO_DECISION]) is True


# ── the firm-cap classifier and the send gate ─────────────────────────────────

def test_firm_cap_the_three_kinds_and_nothing_else():
    assert E.firm_cap(F.CEILING) == "single-name cap"
    assert E.firm_cap(F.CAPITAL) == "net-capital cap"
    assert E.firm_cap(F.ROOM_AT_CAP) == "sector cap"
    assert E.firm_cap(dict(F.ROOM_AT_CAP, budget_room_kind="group")) == "group cap"
    # day-level or unknown: never firm
    for sz in (F.LEVERAGE_HELD, F.EXHAUSTED, F.BUDGET_UNKNOWN, F.ROOM_USED,
               dict(F.ROOM_AT_CAP, budget_room_used=True),        # today's charges used the room
               G.unsized(capital_infeasible=True, one_share_capital_pct=None),   # net capital <= 0
               G.unsized(budget_exhausted=True, budget_floor_held=True),
               G.unsized(budget_exhausted=True, budget_released=True),
               G.unsized(holding_unknown=True, ceiling_infeasible=True),
               F.BUY_SZ, {}, None, "x", 5):
        assert E.firm_cap(sz) is None, sz


def test_firm_cap_a_firm_flag_beside_a_day_level_hold_is_not_firm():
    assert E.firm_cap(dict(F.CEILING, budget_leverage_held=True)) is None
    assert E.firm_cap(dict(F.CAPITAL, budget_unknown=True)) is None


def _gate(top=None, entries=(), others=(), budget=None, **kw):
    kw.setdefault("exit_items", [])
    kw.setdefault("exit_check_unavailable", False)
    kw.setdefault("watchlist_ok", True)
    return E.send_gate(top, list(entries), list(others), F.BUDGET_OK if budget is None else budget, **kw)


_FIRM = [("ceiling", F.CEILING, "single-name cap"), ("capital", F.CAPITAL, "net-capital cap"),
         ("room", F.ROOM_AT_CAP, "sector cap")]


@pytest.mark.parametrize("name,sz,cause", _FIRM, ids=[f[0] for f in _FIRM])
def test_gate_a_morning_held_only_by_a_firm_cap_is_skipped_and_names_the_name_and_why(name, sz, cause):
    for kw in (dict(top=F.pick("AAA", sz)), dict(entries=[F.entry("XYZ", sz)]),
               dict(others=[F.other("XYZ", sz)])):
        g = _gate(**kw)
        tk = "AAA" if "top" in kw else "XYZ"
        assert g["skip"] is True and g["held"] == [(tk, cause)]
        assert g["line"] == f"morning email skipped: every name held by a firm cap: {tk} ({cause})"


def test_gate_every_counted_part_must_be_firm_and_all_are_named():
    g = _gate(top=F.pick("AAA", F.CEILING), entries=[F.entry("BBB", F.CAPITAL)],
              others=[F.other("CCC", F.ROOM_AT_CAP)])
    assert g["skip"] is True
    assert g["held"] == [("AAA", "single-name cap"), ("BBB", "net-capital cap"), ("CCC", "sector cap")]
    assert g["line"] == ("morning email skipped: every name held by a firm cap: AAA (single-name cap), "
                         "BBB (net-capital cap), CCC (sector cap)")


def test_gate_a_firm_cap_beside_a_leverage_held_pick_sends():
    g = _gate(top=F.pick("AAA", F.LEVERAGE_HELD), entries=[F.entry("XYZ", F.CEILING)])
    assert g["skip"] is False and g["held"] == [] and g["line"] is None


@pytest.mark.parametrize("day_level", [F.EXHAUSTED, F.ROOM_USED, F.BUDGET_UNKNOWN,
                                       G.unsized(budget_exhausted=True, budget_floor_held=True),
                                       G.unsized(capital_infeasible=True, one_share_capital_pct=None)])
def test_gate_any_day_level_part_sends(day_level):
    assert _gate(top=F.pick("AAA", F.CEILING), others=[F.other("CCC", day_level)])["skip"] is False


def test_gate_a_no_decision_part_sends():
    assert _gate(top=F.pick("AAA", F.CEILING), entries=[{"ticker": "XYZ"}])["skip"] is False       # no sizing
    assert _gate(top=F.pick("AAA", F.CEILING), entries=[F.entry("XYZ", {})])["skip"] is False       # {}
    assert _gate(top=F.pick("AAA", F.CEILING), others=[F.other("CCC", G.unsized(
        holding_unknown=True, ceiling_infeasible=True))])["skip"] is False


@pytest.mark.parametrize("where", ["top", "entry", "other"])
def test_gate_a_buy_anywhere_sends(where):
    firm = dict(top=F.pick("AAA", F.CEILING), entries=[F.entry("BBB", F.CAPITAL)],
                others=[F.other("CCC", F.ROOM_AT_CAP)])
    assert _gate(**firm)["skip"] is True
    if where == "top":
        firm["top"] = F.pick("AAA")
    elif where == "entry":
        firm["entries"] = [F.entry("BBB")]
    else:
        firm["others"] = [F.other("CCC", F.BUY_SZ)]
    assert _gate(**firm)["skip"] is False


def test_gate_an_exit_item_an_unchecked_exit_or_an_unchecked_watchlist_always_sends():
    firm = dict(top=F.pick("AAA", F.CEILING))
    assert _gate(**firm)["skip"] is True
    assert _gate(**firm, exit_items=[{"ticker": "ZZZ", "signal_type": "EXIT"}])["skip"] is False
    assert _gate(**firm, exit_items=[{"ticker": "ZZZ", "signal_type": "STOP — WATCH CLOSE"}])["skip"] is False
    assert _gate(**firm, exit_check_unavailable=True)["skip"] is False
    assert _gate(**firm, watchlist_ok=False)["skip"] is False


def test_gate_with_no_counted_part_there_is_nothing_to_skip():
    assert _gate()["skip"] is False and _gate()["held"] == []


def test_gate_a_budget_that_is_called_does_not_make_a_firm_cap_day_level():
    """A firm marker passes the allocator through unchanged even on a called day; it stays firm, but a
    leverage-held sibling on the same called day is day-level and sends."""
    firm_only = _gate(top=F.pick("AAA", F.CEILING), budget=F.BUDGET_CALLED_LEV)
    assert firm_only["skip"] is True
    assert _gate(top=F.pick("AAA", F.CEILING), others=[F.other("CCC", F.LEVERAGE_HELD)],
                 budget=F.BUDGET_CALLED_LEV)["skip"] is False


def test_gate_does_not_mutate_its_inputs():
    top, ent, oth = F.pick("AAA", F.CEILING), [F.entry("B", F.CAPITAL)], [F.other("C", F.ROOM_AT_CAP)]
    before = copy.deepcopy((top, ent, oth))
    _gate(top=top, entries=ent, others=oth)
    assert (top, ent, oth) == before


def test_the_module_is_pure_data_in_data_out():
    for n in ("day_call", "pick_call", "other_groups", "still_ready_tail", "subject_kinds",
              "subject_buy_names", "needs_pointer", "header_label", "firm_cap", "send_gate"):
        assert callable(getattr(E, n)), n

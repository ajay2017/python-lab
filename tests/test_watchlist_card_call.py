"""EmailUnsizedReadyOpenNow chunk 1: `watchlist_card_call.decide`, the one decision a Watchlist
CARD (the morning email's and 🏠 Home's 📋 lane card) states: a buy only with an order line,
otherwise "not a buy today" or "no decision", worded exactly as 🏠 Home's lane card words it.

Pins:
  * T1: a buy IFF `pick_order.order_line(sizing, MORNING)` is not None (exhaustive grid).
  * T2: the price-in-band edge, tested at half the rounding slack either side (no float literal).
  * T3 / F2: the line equals Home's `no_size_reason` captured at HEAD BEFORE `_card_view` moved onto
    `decide` (`_card_call_goldens.HOME_GOLDEN`), so the two can never drift together unseen.
  * T4: the kind / tone agrees with the 📋 Watchlist page's own vocabulary.
  * T5: the badge strings equal `watchlist_mirror.BADGE_*`.
  * T6: pure and clock-free; garbage in is "no decision", never a raise, never a buy.
  * Home's lane output stays byte-identical (F2) and gains only the additive `kind` / `badge` keys.
"""
import ast
import copy
import itertools
from datetime import date
from pathlib import Path

import pytest

from stock_analyzer import daily_budget, pick_order, watchlist_card_call as C
from stock_analyzer import watchlist_lane_view as V
from stock_analyzer import watchlist_mirror as WM
from stock_analyzer.buy_size import f255_cause
from tests import _card_call_grid as G
from tests._card_call_goldens import HOME_GOLDEN
from tests.test_watchlist_lane_view import _grow, _lane

pytestmark = pytest.mark.fast

_GRID = {cid: (c, called) for cid, c, called in G.GRID + G.HOSTILE_CASES}


# ── T1: a buy IFF there is an order line ──────────────────────────────────────

_FLAGS = (None, "budget_exhausted", "budget_unknown", "budget_released", "budget_leverage_held",
          "budget_room_held", "budget_floor_held", "holding_unknown", "room_infeasible",
          "ceiling_infeasible", "capital_infeasible", "stop_infeasible", "portfolio_unknown")
_SHARES = ("absent", 0, 0.99, 1, 6)
_BANDS = {"ok": (10.0, 10.5), "missing": (None, None), "inverted": (11.0, 10.0)}
_COSTS = {"ok": 63.0, "absent": None}


def _grid_sizing(flag, shares, band, cost):
    s = {"stop": 9.2, "port_pct": 1.2, "entry_lo": _BANDS[band][0], "entry_hi": _BANDS[band][1],
         "total_cost": _COSTS[cost]}
    if shares != "absent":
        s["shares"] = shares
    if flag:
        s[flag] = True
    return s


@pytest.mark.parametrize("called", [False, True])
def test_t1_buy_iff_an_order_line_over_the_whole_flag_grid(called):
    n_buy = n_non = 0
    for flag, shares, band, cost in itertools.product(_FLAGS, _SHARES, _BANDS, _COSTS):
        sz = _grid_sizing(flag, shares, band, cost)
        d = C.decide({"ticker": "LIN", "sizing": sz}, called=called)
        line = pick_order.order_line(sz, mode=pick_order.MORNING)
        ctx = (flag, shares, band, cost, called)
        assert (d["kind"] == C.KIND_BUY) == (line is not None), ctx
        if line is not None:
            n_buy += 1
            assert d["order"] == line and d["line"] is None and d["tone"] == "green", ctx
            assert d["badge"] == C.BADGE_BUY, ctx
        else:
            n_non += 1
            assert d["order"] is None, ctx
            assert isinstance(d["line"], str) and d["line"].strip(), ctx
            assert d["kind"] in (C.KIND_NOT_TODAY, C.KIND_NO_DECISION), ctx
    assert n_buy and n_non       # the grid exercises both sides


def test_t1_sizing_failed_or_a_missing_or_non_dict_sizing_is_never_a_buy():
    good = G.sz()
    for card in ({"sizing": good, "sizing_failed": True}, {}, {"sizing": None}, {"sizing": "x"},
                 {"sizing": [good]}):
        d = C.decide(card)
        assert d["kind"] == C.KIND_NO_DECISION and d["line"] == C.NOT_SIZED_FAILED, card
    # only the literal True fails closed (HEAD's `_card_view` rule, carried over verbatim)
    assert C.decide({"sizing": good, "sizing_failed": 1})["kind"] == C.KIND_BUY


# ── T2: the price-in-band edge (half the rounding slack either side of the slack edge) ────

def _priced(price, shares=6):
    s = G.sz(shares=shares)
    s["total_cost"] = price * shares
    return {"ticker": "LIN", "sizing": s}


def test_t2_high_edge():
    hi, slack = G.BASE_SZ["entry_hi"], pick_order._PRICE_SLACK
    assert C.decide(_priced(hi + slack / 2))["kind"] == C.KIND_BUY
    over = C.decide(_priced(hi + slack * 1.5))
    assert over["kind"] == C.KIND_NO_DECISION and over["line"] == C.NOT_SIZED_NO_PRICE


def test_t2_low_edge():
    lo, slack = G.BASE_SZ["entry_lo"], pick_order._PRICE_SLACK
    assert C.decide(_priced(lo - slack / 2))["kind"] == C.KIND_BUY
    under = C.decide(_priced(lo - slack * 1.5))
    assert under["kind"] == C.KIND_NO_DECISION and under["line"] == C.NOT_SIZED_NO_PRICE


def test_t2_a_fractional_share_count_is_no_decision():
    d = C.decide({"ticker": "LIN", "sizing": G.unsized(shares=0.99, total_cost=10.0)})
    assert d["kind"] == C.KIND_NO_DECISION


# ── T3 / F2: the line equals Home's, captured at HEAD ────────────────────────

@pytest.mark.parametrize("cid", sorted(HOME_GOLDEN))
def test_t3_decide_line_is_the_head_home_line(cid):
    card, called = _GRID[cid]
    d = C.decide(card, called=called)
    gold = HOME_GOLDEN[cid]
    if gold["size_text"] is not None:
        assert d["kind"] == C.KIND_BUY and d["line"] is None
    else:
        assert d["kind"] != C.KIND_BUY
        assert d["line"] == gold["no_size_reason"]


def test_f2_the_grid_goldens_cover_every_case():
    assert set(HOME_GOLDEN) == set(_GRID)


@pytest.mark.parametrize("cid", sorted(HOME_GOLDEN))
def test_f2_home_lane_card_is_byte_identical_to_head(cid):
    card, called = _GRID[cid]
    v = V.view(_grow(_lane([copy.deepcopy(card)])), called=called, day=date(2026, 12, 28))
    got = v["cards"][0]
    gold = HOME_GOLDEN[cid]
    for k, want in gold.items():
        if k == "_lines":
            assert v["lines"] == want, cid
        else:
            assert got[k] == want, (cid, k)
    # the only additions are the card-call keys, and they are the decision's own
    assert set(got) - set(k for k in gold if k != "_lines") == {"kind", "badge"}
    d = C.decide(card, called=called)
    assert (got["kind"], got["badge"]) == (d["kind"], d["badge"])


def test_f2_the_not_sized_constants_are_re_exported_unchanged():
    assert V.NOT_SIZED_FAILED == C.NOT_SIZED_FAILED == "Not sized: sizing couldn't run."
    assert V.NOT_SIZED_NO_PRICE == C.NOT_SIZED_NO_PRICE == "Not sized: no usable price or stop."
    assert V.NOT_SIZED_GENERIC == C.NOT_SIZED_GENERIC == "Not sized today."


# ── T4: agrees with the 📋 Watchlist page's own vocabulary ────────────────────

_BUDGET_FLAG_CASES = {
    "leverage_held_limit": daily_budget.BUDGET_EXHAUSTED,
    "leverage_held_room": daily_budget.BUDGET_EXHAUSTED,
    "leverage_held_floor": daily_budget.BUDGET_EXHAUSTED,
    "released": daily_budget.BUDGET_EXHAUSTED,
    "room_held_sector": daily_budget.BUDGET_EXHAUSTED,
    "room_held_group_floor": daily_budget.BUDGET_EXHAUSTED,
    "floor_held": daily_budget.BUDGET_EXHAUSTED,
    "exhausted": daily_budget.BUDGET_EXHAUSTED,
    "exhausted_called": daily_budget.BUDGET_EXHAUSTED,
    "budget_unknown": daily_budget.BUDGET_UNKNOWN,
    "budget_unknown_no_reason": daily_budget.BUDGET_UNKNOWN,
}


@pytest.mark.parametrize("cid", sorted(_BUDGET_FLAG_CASES))
def test_t4_budget_states_have_the_pages_kind(cid):
    card, called = _GRID[cid]
    d = C.decide(card, called=called)
    page = WM.card_view({"status": _BUDGET_FLAG_CASES[cid], "note": d["line"]})
    assert d["kind"] == page["kind"], cid


_F255_CASES = {"ceiling_infeasible": "ceiling", "capital_infeasible": "capital",
               "stop_infeasible": "stop", "portfolio_unknown": "portfolio"}


@pytest.mark.parametrize("cid", sorted(_F255_CASES))
def test_t4_f255_states_have_the_pages_tone(cid):
    card, called = _GRID[cid]
    d = C.decide(card, called=called)
    tone = f255_cause(_F255_CASES[cid], "LIN", price=10.4, portfolio_value=10000.0,
                      net_capital=10000.0)["tone"]
    assert d["tone"] == tone, cid
    assert d["kind"] == (C.KIND_NOT_TODAY if tone == "amber" else C.KIND_NO_DECISION)


def test_t4_the_two_states_the_page_has_no_row_for():
    assert C.decide(_GRID["holding_unknown"][0])["kind"] == C.KIND_NO_DECISION
    assert C.decide(_GRID["room_infeasible"][0])["kind"] == C.KIND_NOT_TODAY


@pytest.mark.parametrize("cid", ["sizing_empty", "sizing_absent", "sizing_none", "sizing_not_dict",
                                 "sizing_failed", "nothing_flagged", "shares_half", "shares_nan",
                                 "reserved_only_no_shares", "capped_note_no_shares"])
def test_t4_a_missing_or_odd_sizing_fails_closed_to_no_decision(cid):
    card, called = _GRID[cid]
    d = C.decide(card, called=called)
    assert d["kind"] == C.KIND_NO_DECISION and d["tone"] == "grey" and d["badge"] == C.BADGE_NO_DECISION


def test_t4_tone_and_badge_follow_the_kind():
    for cid, (card, called) in _GRID.items():
        d = C.decide(card, called=called)
        want = {C.KIND_BUY: ("green", C.BADGE_BUY), C.KIND_NOT_TODAY: ("amber", C.BADGE_NOT_TODAY),
                C.KIND_NO_DECISION: ("grey", C.BADGE_NO_DECISION)}[d["kind"]]
        assert (d["tone"], d["badge"]) == want, cid


# ── T5: badge strings ─────────────────────────────────────────────────────────

def test_t5_badges_equal_the_pages():
    assert C.BADGE_BUY == WM.BADGE_BUY
    assert C.BADGE_NOT_TODAY == WM.BADGE_NOT_TODAY
    assert C.BADGE_NO_DECISION == WM.BADGE_NO_DECISION
    assert (C.KIND_BUY, C.KIND_NOT_TODAY, C.KIND_NO_DECISION) == (
        WM.KIND_BUY, WM.KIND_NOT_TODAY, WM.KIND_NO_DECISION)


# ── T6: pure and clock-free ───────────────────────────────────────────────────

def test_t6_the_module_reads_no_clock_and_imports_only_the_allowed_modules():
    src = Path(C.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods.update(a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            mods.add(n.module or "")
            mods.update(f"{n.module}.{a.name}" for a in n.names)
    for banned in ("market_time", "session_phase", "datetime", "time", "streamlit",
                   "watchlist_mirror", "page_sizing", "buy_size", "entry_rr_hold"):
        assert not any(banned in m.split(".") for m in mods), banned
    assert "now(" not in src and "today(" not in src and "utcnow" not in src
    stock = {m.split(".")[-1] for m in mods if m.startswith("stock_analyzer")}
    # D1 C5: the held branch reads the lane's classifier and the check names (all pure, no clock)
    assert stock <= {"stock_analyzer", "budget_view", "hold_reasons", "pick_order",
                     "group_cap", "own_chart_hold", "watchlist_lane"}, stock


def test_t6_built_at_and_session_never_change_the_decision():
    card, called = _GRID["leverage_held_limit"]
    base = C.decide(card, called=called)
    for stamp in ("2026-12-28 09:45:00", "2026-11-27 12:45:00", "2026-12-26 10:00:00",
                  "2027-03-15 10:45:00", "2026-12-28 17:00:00", None, "garbage"):
        assert C.decide(dict(card, built_at=stamp), called=called) == base


def test_t6_inputs_are_never_mutated():
    for cid, (card, called) in _GRID.items():
        before = copy.deepcopy(card)
        C.decide(card, called=called)
        assert card == before, cid


class _Boom(dict):
    def get(self, *a, **k):
        raise RuntimeError("boom")

    def __contains__(self, k):
        raise RuntimeError("boom")


@pytest.mark.parametrize("bad", [None, "x", 5, [], (), {}, {"sizing": object()}, _Boom(),
                                 {"sizing": _Boom()}, {"sizing": {"shares": _Boom()}}])
def test_t6_garbage_is_no_decision_and_never_raises_or_buys(bad):
    d = C.decide(bad)
    assert d["kind"] == C.KIND_NO_DECISION and d["order"] is None
    assert isinstance(d["line"], str) and d["line"]


# ── F6: a hostile reason passes through verbatim (the HTML sink escapes it) ────

@pytest.mark.parametrize("cid", ["hostile_leverage", "hostile_unknown", "hostile_room"])
def test_f6_a_hostile_budget_reason_is_plain_text_in_the_line(cid):
    card, called = _GRID[cid]
    d = C.decide(card, called=called)
    assert G.HOSTILE.split(" ")[0] in d["line"] or "<b>x</b>" in d["line"]
    assert d["line"] == HOME_GOLDEN[cid]["no_size_reason"]


# ── kinds / is_called (what the cron's subject split reads) ───────────────────

def test_is_called_is_the_budget_states_called():
    assert C.is_called({"state": "called"}) is True
    for b in (None, {}, {"state": "ok"}, "called", [], {"state": None}):
        assert C.is_called(b) is False


def test_kinds_maps_each_ticker_to_its_card_decision():
    entries = [
        {"ticker": "buy1", "sizing": G.sz()},
        dict(G.card(G.unsized(budget_exhausted=True, budget_leverage_held=True,
                              budget_leverage_by="limit", budget_leverage_max=2.25)), ticker="lin"),
        dict(G.card(G.unsized(budget_unknown=True)), ticker=" xyz "),
        {"sizing": G.sz()},                       # no ticker: skipped
        "garbage",                                # not a dict: skipped
    ]
    assert C.kinds(entries, None) == {"BUY1": C.KIND_BUY, "LIN": C.KIND_NOT_TODAY,
                                      "XYZ": C.KIND_NO_DECISION}


def test_kinds_reads_called_from_the_budget():
    e = dict(G.card(G.unsized(budget_exhausted=True)), ticker="AAA")
    assert C.kinds([e], {"state": "called"})["AAA"] == C.KIND_NOT_TODAY
    assert C.kinds(None, None) == {} and C.kinds("x", None) == {}

"""GrowCardNotABuy (owner 2026-12-29; the planner's plan, c:/tmp/gobadge_handoff/plan.md).

A 🏠 Grow Today card that is not a buy today (a hold, or a check that couldn't run) wore a green
"✅ Go" badge, a conviction badge, a "firm" chip and a band under "★ STRONG BUY", and was counted
as a buy in the line above the cards, beside a one-liner that said "not sized today".  The call is
`entry_day_view.pick_kind` (a pick is a buy only with an order line AND `watchlist_card_call.decide`
agreeing; an add is a buy when sized); `grow_pick_card` turns it into the badge, colours, band,
order and the tier summary; `held_card_view` carries no verdict or conviction badge.

Covers the 15 groups of the plan: the buy path, the GD leverage regression, the called state,
the no-decision causes, sized-with-no-order, a Verify pick, ETFs, held cards, garbage items, the
legacy `xref`, the Watchlist sizing-state grid invariants, the Strong Buy boundary, the add cards,
the module / app.py pins, and the existing pins' new forms.  No network, no DB."""
from __future__ import annotations

import ast
import copy
import json
import math
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import budget_view, entry_day_view as edv, grow_pick_card as gpc
from stock_analyzer import hold_reasons, pick_order, watchlist_card_call as wcc
from stock_analyzer import signal_reconciliation as sr
from stock_analyzer import trend_hold as th
from stock_analyzer.constants import COMPOSITE_STRONG_BUY, LEVERAGE_LIMIT_X
from tests import _card_call_grid as cg
from tests._ast_cache import shared_tree, source_segment

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
APP = (ROOT / "app.py").read_text(encoding="utf-8")
ET = ZoneInfo("America/New_York")

_GO_ONE = ("Breakout today · Score: Buy (80/100) — technical momentum and full-score "
           "analysis agree. " + sr.GO_TAIL)
_VERIFY_ONE = "Open Analysis to confirm before acting."
_DAY = {"called": False}
_CALLED = {"called": True}
_SB = float(COMPOSITE_STRONG_BUY) + 4.0
_AMBER, _GREY, _GREEN = "#fbbf24", "#94a3b8", "#22c55e"
_NT, _ND = "⏸ Not a buy today", "🔍 No decision"


def pick(sizing="__default__", tk="LIN", comp=_SB, one=_GO_ONE, label="✅ Go", color=_GREEN,
         etf=False, xref="__rec__", **kw):
    """A Grow Today pick: the Watchlist card grid's fields plus the reconciled xref the card prints."""
    p = cg.card(sizing, ticker=tk, composite_score=comp, sector="Industrials")
    if etf:
        p.update(asset_type="etf", score=None)
    if xref == "__rec__":
        p["xref"] = {"verdict_reconciled": {"label": label, "color": color, "one_liner": one}}
    elif xref is not None:
        p["xref"] = xref
    p.update(kw)
    return p


def add(sizing="__default__", tk="MSFT"):
    a = {"ticker": tk, "signal": "Strong Hold", "score": 70.0, "pnl_pct": 12.3}
    if sizing != "__absent__":
        a["sizing"] = ({"shares": 3, "total_cost": 1200.0, "stop": 300.0}
                       if sizing == "__default__" else sizing)
    return a


def _strings(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for v in o.values():
            yield from _strings(v)
    elif isinstance(o, (list, tuple)):
        for v in o:
            yield from _strings(v)


def _lev_room():
    return cg.unsized(budget_exhausted=True, budget_leverage_held=True,
                      budget_leverage_by="room", budget_leverage_max=LEVERAGE_LIMIT_X)


# ═══ 1. a sized pick with an order line is a buy ═════════════════════════════

@pytest.mark.parametrize("day", [_DAY, _CALLED])
def test_a_sized_pick_with_an_order_is_a_counted_buy_with_the_go_badge(day):
    p = pick()
    v = gpc.pick_card_view(p, day)
    assert v["kind"] == "buy" and edv.pick_kind(p, day) == "buy"
    assert v["badge_text"] == "✅ Go" and v["badge_color"] == _GREEN
    assert v["border_color"] == _GREEN and v["line_color"] == _GREEN
    assert v["line"] == _GO_ONE and not edv.card_line_is_unsized(p, day)
    assert v["show_conviction"] is True and v["show_firmness"] is True
    assert v["band"] == "strong_buy"
    assert gpc.tier_summary([p], day) == "★ 1 Strong Buy · sorted by composite ↓"


def test_the_real_day_state_dict_works_as_the_day():
    p = pick()
    d = edv.day_state({"new_picks": [p], "add_positions": [], "entry_hold": None,
                       "tone": "bull"}, tone="bull")
    assert gpc.pick_card_view(p, d)["kind"] == "buy"


# ═══ 2. the GD regression: the leverage limit holds the pick ═════════════════

def test_a_leverage_held_pick_states_the_hold_not_a_go():
    p = pick(_lev_room())
    v = gpc.pick_card_view(p, _DAY)
    assert v["kind"] == "not_today" and v["band"] == "not_today"
    assert v["badge_text"] == _NT and v["badge_color"] == _AMBER
    assert v["border_color"] == _AMBER and v["line_color"] == _AMBER
    assert v["show_conviction"] is False and v["show_firmness"] is False
    assert hold_reasons.leverage_unsized_why("room", LEVERAGE_LIMIT_X) in v["line"]
    summary = gpc.tier_summary([p], _DAY)
    assert summary == "1 not a buy today · sorted by composite ↓"
    for s in list(_strings(v)) + [summary]:
        assert "Go" not in s, s
    assert sr.GO_TAIL not in v["line"]


# ═══ 3. the called state ═════════════════════════════════════════════════════

def test_budget_exhausted_while_called_is_not_today_with_the_capital_reason():
    p = pick(cg.unsized(budget_exhausted=True))
    v = gpc.pick_card_view(p, _CALLED)
    assert v["kind"] == "not_today" and v["badge_text"] == _NT
    assert "net capital is at or below zero" in v["line"]
    assert "budget is used up" in gpc.pick_card_view(p, _DAY)["line"]


# ═══ 4. a check that couldn't run is "no decision" ═══════════════════════════

@pytest.mark.parametrize("p", [
    pick(cg.unsized(budget_unknown=True, budget_reason="trades unreadable")),
    pick(cg.unsized(portfolio_unknown=True)),
    pick(cg.unsized(holding_unknown=True)),
    pick("__absent__"),
    pick(None),
], ids=["budget_unknown", "portfolio_unknown", "holding_unknown", "no_sizing_key", "sizing_none"])
def test_a_check_that_could_not_run_is_no_decision_in_grey(p):
    v = gpc.pick_card_view(p, _DAY)
    assert v["kind"] == "no_decision" and v["band"] == "no_decision"
    assert v["badge_text"] == _ND and v["badge_color"] == _GREY
    assert v["border_color"] == _GREY and v["line_color"] == _GREY
    assert v["show_conviction"] is False and v["show_firmness"] is False
    assert gpc.tier_summary([p], _DAY) == "1 no decision · sorted by composite ↓"


# ═══ 5. sized, but no order line ═════════════════════════════════════════════

_LO, _HI = cg.BAND["entry_lo"], cg.BAND["entry_hi"]
_SLACK = pick_order._PRICE_SLACK


def _one_share(cost):
    return cg.sz(shares=1, total_cost=cost)


@pytest.mark.parametrize("sizing", [
    cg.sz(entry_lo=None, entry_hi=None),
    _one_share(_HI + _SLACK + 0.005),
    _one_share(_LO - _SLACK - 0.005),
    cg.unsized(shares=0.5),
], ids=["no_band", "price_above_slack", "price_below_slack", "half_a_share"])
def test_sized_with_no_order_line_is_no_decision(sizing):
    p = pick(sizing)
    assert not edv._has_order(p)
    v = gpc.pick_card_view(p, _DAY)
    assert v["kind"] == "no_decision" and v["badge_text"] == _ND
    assert gpc.tier_summary([p], _DAY) == "1 no decision · sorted by composite ↓"


@pytest.mark.parametrize("cost", [_HI + _SLACK, _LO - _SLACK], ids=["upper_edge", "lower_edge"])
def test_at_exactly_the_slack_edge_the_pick_is_a_buy(cost):
    p = pick(_one_share(cost))
    assert edv._has_order(p) and gpc.pick_card_view(p, _DAY)["kind"] == "buy"


# ═══ 6. a Verify pick ════════════════════════════════════════════════════════

def test_a_verify_pick_with_an_order_keeps_its_label_and_line_and_is_counted():
    p = pick(one=_VERIFY_ONE, label="🔍 Verify", color="#f59e0b", comp=COMPOSITE_STRONG_BUY - 5.0)
    v = gpc.pick_card_view(p, _DAY)
    assert v["kind"] == "buy" and v["badge_text"] == "🔍 Verify" and v["badge_color"] == "#f59e0b"
    assert v["line"] == _VERIFY_ONE and v["band"] == "buy"
    assert gpc.tier_summary([p], _DAY) == "1 Buy · sorted by composite ↓"


def test_an_unsized_verify_pick_reads_not_a_buy_and_its_line_says_not_sized():
    sizing = cg.unsized(budget_exhausted=True)
    p = pick(sizing, one=_VERIFY_ONE, label="🔍 Verify", color="#f59e0b")
    v = gpc.pick_card_view(p, _DAY)
    why = budget_view.unsized_reason(sizing, False)
    assert v["kind"] == "not_today" and v["badge_text"] == _NT
    assert v["line"] == f"{_VERIFY_ONE} Not sized today: {why}."
    assert edv.card_line_is_unsized(p, _DAY) is True
    assert gpc.tier_summary([p], _DAY) == "1 not a buy today · sorted by composite ↓"


# ═══ 7. ETF picks ════════════════════════════════════════════════════════════

def test_a_sized_etf_is_band_etf_and_last_among_the_buys():
    etf, stock = pick(tk="VOO", comp=91.0, etf=True), pick(tk="AAA", comp=COMPOSITE_STRONG_BUY)
    assert gpc.pick_card_view(etf, _DAY)["band"] == "etf"
    assert [p["ticker"] for p in gpc.order_picks([etf, stock], _DAY)] == ["AAA", "VOO"]


def test_an_unsized_etf_is_not_today_after_the_stock_non_buys():
    held = cg.unsized(budget_exhausted=True)
    etf_nt = pick(held, tk="VTI", comp=91.0, etf=True)
    stock_nt = pick(held, tk="BBB", comp=60.0)
    stock_buy, etf_buy = pick(tk="AAA"), pick(tk="VOO", comp=91.0, etf=True)
    v = gpc.pick_card_view(etf_nt, _DAY)
    assert v["kind"] == "not_today" and v["band"] == "not_today"
    out = gpc.order_picks([etf_nt, stock_nt, etf_buy, stock_buy], _DAY)
    assert [p["ticker"] for p in out] == ["AAA", "VOO", "BBB", "VTI"]


# ═══ 8. held cards carry no verdict or conviction badge ══════════════════════

def _hold_state():
    res = {"as_of": datetime(2026, 11, 30).date(),
           "indices": [{"symbol": "^GSPC", "label": "falling", "reason": "below both averages",
                        "confirm_k": 3}], "sectors": [], "not_checked": []}
    return th.state_from(res, datetime(2026, 12, 1, 10, 0, tzinfo=ET))


@pytest.mark.parametrize("item,kind", [
    (pick(conviction="high"), "pick"),
    (pick(one=_VERIFY_ONE, label="🔍 Verify", conviction="unverified"), "pick"),
    (pick(xref={"verdict_label": "Legacy Go", "verdict_one_liner": _GO_ONE}, conviction="high"), "pick"),
    (add(), "add"),
])
def test_held_card_view_has_no_verdict_label_or_conviction_text(item, kind):
    v = edv.held_card_view(item, kind, _hold_state())
    assert v["verdict_label"] is None and v["conviction_text"] is None
    assert "verdict_label" in v and "conviction_text" in v      # the keys stay for the renderer
    json.dumps(v)


# ═══ 9. garbage items ════════════════════════════════════════════════════════

def test_a_non_dict_is_no_decision_sorted_last_and_counted():
    buy, nd = pick(tk="AAA"), pick("__absent__", tk="BBB")
    assert gpc.pick_card_view(None, _DAY)["kind"] == "no_decision"
    assert edv.pick_kind("x", _DAY) == "no_decision"
    assert gpc.order_picks([None, nd, "x", buy], _DAY) == [buy, nd, None, "x"]
    assert gpc.tier_summary([buy, None], _DAY) == (
        "★ 1 Strong Buy · 1 no decision · buys first, then by composite ↓")
    assert gpc.order_picks("nope", _DAY) == [] and gpc.order_picks(None, _DAY) == []
    assert gpc.tier_summary(None, _DAY) is None and gpc.tier_summary([], _DAY) is None


_GARBAGE = [None, 5, "x", [], {}, {"sizing": 3}, {"sizing": {"shares": object()}},
            {"xref": 3, "sizing": cg.sz()}, {"composite_score": float("nan"), "sizing": cg.sz()},
            {"composite_score": float("inf"), "score": "abc", "sizing": cg.sz()},
            {"composite_score": True, "asset_type": ["etf"]}]


@pytest.mark.parametrize("day", [None, 3, {}, {"called": object()}, _DAY, _CALLED])
def test_nothing_raises_on_garbage(day):
    for it in _GARBAGE:
        v = gpc.pick_card_view(it, day)
        json.dumps(v)
        assert v["kind"] in ("buy", "not_today", "no_decision")
        json.dumps(gpc.add_card_view(it, day))
        edv.card_one_liner(it, day)
    assert len(gpc.order_picks(list(_GARBAGE), day)) == len(_GARBAGE)
    assert isinstance(gpc.tier_summary(list(_GARBAGE), day), str)


# ═══ 10. legacy xref ═════════════════════════════════════════════════════════

def test_with_no_xref_the_kind_comes_from_the_sizing_and_the_badge_falls_back():
    v = gpc.pick_card_view(pick(xref=None), _DAY)
    assert v["kind"] == "buy" and v["badge_text"] == "" and v["badge_color"] == _GREEN
    assert v["line"] == ""
    nt = gpc.pick_card_view(pick(_lev_room(), xref=None), _DAY)
    assert nt["kind"] == "not_today" and nt["badge_text"] == _NT and nt["line"] == ""


def test_the_legacy_verdict_fields_are_the_buy_badge_when_the_engine_did_not_run():
    legacy = {"verdict_label": "Legacy Go", "verdict_color": "#10b981", "verdict_one_liner": _GO_ONE}
    v = gpc.pick_card_view(pick(xref=legacy), _DAY)
    assert v["kind"] == "buy" and v["badge_text"] == "Legacy Go"
    assert v["badge_color"] == v["border_color"] == v["line_color"] == "#10b981"
    assert v["line"] == _GO_ONE
    nt = gpc.pick_card_view(pick(cg.unsized(budget_exhausted=True), xref=legacy), _DAY)
    assert nt["badge_text"] == _NT and "not sized today" in nt["line"]


# ═══ 11. the sizing-state grid invariants ════════════════════════════════════

def _grid_pick(card, **kw):
    p = copy.deepcopy(card)
    p.update(composite_score=_SB, xref={"verdict_reconciled": {
        "label": "✅ Go", "color": _GREEN, "one_liner": _GO_ONE}})
    p.update(kw)
    return p


@pytest.mark.parametrize("case_id,card,called", cg.GRID, ids=[c[0] for c in cg.GRID])
def test_grid_invariants(case_id, card, called):
    p = _grid_pick(card)
    before = copy.deepcopy(p)
    day = {"called": called}
    decided = wcc.decide(p, called=called)["kind"]
    kind = edv.pick_kind(p, day)
    # a buy needs an order line AND the shared decision to say buy; the decision never says
    # buy without an order line
    assert (kind == "buy") == (edv._has_order(p) and decided == "buy"), case_id
    if decided == "buy":
        assert edv._has_order(p), case_id
    if kind == "buy":
        assert gpc.pick_card_view(p, day)["badge_text"] == "✅ Go"
    else:
        assert gpc.pick_card_view(p, day)["badge_text"] in (_NT, _ND)
        assert sr.GO_TAIL not in gpc.pick_card_view(p, day)["line"]
    # the line is rewritten exactly for a non-buy with a non-empty base
    assert edv.card_line_is_unsized(p, day) == (kind != "buy"), case_id
    empty = _grid_pick(card, xref=None)
    assert edv.card_line_is_unsized(empty, day) is False
    # JSON-safe, no mutation
    json.dumps(gpc.pick_card_view(p, day))
    json.dumps(gpc.add_card_view(p, day))
    assert p == before


def test_a_failed_sizing_with_an_order_line_is_no_decision_not_a_buy():
    p = _grid_pick(cg.card(cg.sz(), sizing_failed=True))
    assert edv._has_order(p) and wcc.decide(p)["kind"] == "no_decision"
    assert edv.pick_kind(p, _DAY) == "no_decision"


def test_order_picks_puts_no_non_buy_above_a_buy_over_the_whole_grid():
    picks = [_grid_pick(card, ticker=f"T{i}", composite_score=_SB - (i % 7))
             for i, (_, card, _) in enumerate(cg.GRID)]
    before = copy.deepcopy(picks)
    out = gpc.order_picks(picks, _DAY)
    assert picks == before and out is not picks and len(out) == len(picks)
    rank = {"buy": 0, "not_today": 1, "no_decision": 2}
    ranks = [rank[edv.pick_kind(p, _DAY)] for p in out]
    assert ranks == sorted(ranks)
    json.dumps(out)
    summary = gpc.tier_summary(out, _DAY)
    assert "buys first, then by composite ↓" in summary
    json.dumps(summary)


# ═══ 12. the Strong Buy boundary ═════════════════════════════════════════════

def test_composite_strong_buy_boundary_and_an_unsized_95_is_not_counted():
    at, below = pick(comp=float(COMPOSITE_STRONG_BUY)), pick(comp=COMPOSITE_STRONG_BUY - 0.01)
    assert gpc.pick_card_view(at, _DAY)["band"] == "strong_buy"
    assert gpc.pick_card_view(below, _DAY)["band"] == "buy"
    assert gpc.tier_summary([at], _DAY) == "★ 1 Strong Buy · sorted by composite ↓"
    assert gpc.tier_summary([below], _DAY) == "1 Buy · sorted by composite ↓"
    held = pick(cg.unsized(budget_exhausted=True), comp=95.0)
    s = gpc.tier_summary([held], _DAY)
    assert s == "1 not a buy today · sorted by composite ↓" and "Strong Buy" not in s
    mixed = gpc.tier_summary([at, below, held], _DAY)
    assert mixed == "★ 1 Strong Buy · 1 Buy · 1 not a buy today · buys first, then by composite ↓"


def test_an_all_buy_summary_is_byte_identical_to_the_old_line():
    picks = [pick(tk=f"S{i}", comp=c) for i, c in enumerate(
        (90.0, float(COMPOSITE_STRONG_BUY), COMPOSITE_STRONG_BUY - 0.5, 66.0, 65.0))]
    picks.append(pick(tk="VOO", comp=91.0, etf=True))
    sb = sum(1 for p in picks if (p.get("composite_score") or 0) >= COMPOSITE_STRONG_BUY)
    old = f"★ {sb} Strong Buy · {len(picks) - sb} Buy · sorted by composite ↓"
    assert gpc.tier_summary(picks, _DAY) == old


def test_the_tier_parts_follow_the_plan_order_and_drop_zero_counts():
    held = cg.unsized(budget_exhausted=True)
    picks = [pick(tk="A"), pick(tk="B", comp=60.0), pick(held, tk="C"), pick(None, tk="D")]
    assert gpc.tier_summary(picks, _DAY) == (
        "★ 1 Strong Buy · 1 Buy · 1 not a buy today · 1 no decision · "
        "buys first, then by composite ↓")
    assert gpc.tier_summary([picks[2], picks[3]], _DAY) == (
        "1 not a buy today · 1 no decision · buys first, then by composite ↓")


# ═══ 13. add cards ═══════════════════════════════════════════════════════════

def test_a_sized_add_with_no_entry_band_is_a_buy_with_the_green_card():
    a = add()
    assert not edv._has_order(a)                    # no band, yet the add is a buy (it is sized)
    v = gpc.add_card_view(a, _DAY)
    assert v == {"kind": "buy", "badge_text": None, "badge_color": None,
                 "border_color": "#4ade80", "bg_color": "#052e16"}


def test_an_add_with_no_room_is_not_today_and_an_unreadable_holding_is_no_decision():
    room = gpc.add_card_view(add(cg.unsized(room_infeasible=True)), _DAY)
    assert room["kind"] == "not_today" and room["badge_text"] == _NT
    assert room["badge_color"] == room["border_color"] == _AMBER and room["bg_color"] == "#111827"
    unk = gpc.add_card_view(add(cg.unsized(holding_unknown=True)), _DAY)
    assert unk["kind"] == "no_decision" and unk["badge_text"] == _ND
    assert unk["badge_color"] == unk["border_color"] == _GREY
    assert gpc.add_card_view(add("__absent__"), _DAY)["kind"] == "no_decision"
    assert gpc.add_card_view(None, _DAY)["kind"] == "no_decision"


# ═══ 14. pins ════════════════════════════════════════════════════════════════

def _fn(name):
    tree = shared_tree(ROOT / "app.py")
    return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)


def test_grow_pick_card_is_pure_and_names_no_threshold_value():
    src = (ROOT / "stock_analyzer" / "grow_pick_card.py").read_text(encoding="utf-8")
    mods = set()
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.Import):
            mods.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            mods.add((n.module or "").split(".")[0])
    assert not mods & {"streamlit", "pandas", "datetime", "requests", "yfinance"}
    assert "from stock_analyzer.constants import COMPOSITE_STRONG_BUY" in src
    typed = [n.value for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Constant)
             and isinstance(n.value, (int, float)) and not isinstance(n.value, bool)]
    assert COMPOSITE_STRONG_BUY not in typed


def test_grow_pick_card_is_a_margin_test_gate_module():
    margin_src = (ROOT / "tests" / "test_margin.py").read_text(encoding="utf-8")
    assert '"stock_analyzer.grow_pick_card"' in margin_src


def test_grow_pick_card_is_a_gate_file():
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/grow_pick_card.py" in p._GATE_FILES


def test_the_pick_loop_reads_everything_from_grow_pick_card():
    seg = source_segment(APP, _fn("_render_grow_today"))
    for needle in ("order_picks(new_picks, day)", "tier_summary(new_picks, day)",
                   "pick_card_view(_gp, day)", "add_card_view(_ga, day)", "_safe_html(_vl)",
                   '_pv["show_conviction"]', '_pv["show_firmness"]', '_pv["band"]'):
        assert needle in seg, needle
    for gone in ("new_picks.sort(", "_sb_n", "COMPOSITE_STRONG_BUY", "_gx.get(", "_reconciled"):
        assert gone not in seg, gone


def test_the_two_hold_bands_have_their_own_headers():
    seg = source_segment(APP, _fn("_render_grow_today"))
    assert "⏸ NOT A BUY TODAY" in seg and "🔍 NO DECISION" in seg
    assert "no order today" in seg and "no order today: no size could be set" in seg
    assert 'elif _cur_tier == "etf":' in seg


def test_the_home_lane_card_prints_buy_only_for_a_buy_card():
    seg = source_segment(APP, _fn("_render_watchlist_lane"))
    assert '_wlb_c.get("kind") == watchlist_card_call.KIND_BUY' in seg
    assert '_wlb_esc(_wlb_c["badge"])' in seg
    assert "** · BUY" not in seg and "· BUY\"" not in seg


def test_the_user_guide_states_the_new_badges():
    assert "| ⚠️ Caution · 🔍 Verify · ⏸ Not a buy today · 🔍 No decision | ✅ Go — All Signals Agree |" in APP
    assert "a pick keeps its BUY call but reads" not in APP
    assert "a pick stays listed but reads *\"⏸ Not a buy today\"* with the reason" in APP
    assert "Since 2026-12-29, a 🏠 Grow Today card shows a signal badge only when it states an order today." in APP
    assert ("**🔍 No decision** (grey: no size could be set, e.g. a check behind it couldn't run "
            "or the price is at or below the stop)") in APP
    assert "(🔍 No decision when no size could be set)" in APP
    assert "turns amber (grey since 2026-12-29 when no size could be set) and says it isn't sized today" in APP
    assert "(since 2026-12-29 no verdict or conviction badge: the hold chip is the call)" in APP
    assert "buys first, then by composite ↓" in APP


def test_the_surfaces_name_the_badge_and_the_summary():
    assert edv.SURFACES[-2:] == ("pick_card_badge", "pick_tier_summary")


# ═══ 15. the badges are the shared card-call strings ═════════════════════════

def test_the_badge_texts_are_the_shared_card_call_badges():
    assert gpc.BADGE_NOT_TODAY == "⏸ " + wcc.BADGE_NOT_TODAY == _NT
    assert gpc.BADGE_NO_DECISION == "🔍 " + wcc.BADGE_NO_DECISION == _ND
    assert (edv.KIND_BUY, edv.KIND_NOT_TODAY, edv.KIND_NO_DECISION) == (
        wcc.KIND_BUY, wcc.KIND_NOT_TODAY, wcc.KIND_NO_DECISION)


def test_a_nan_composite_reads_as_zero_in_the_order_and_never_raises():
    nan = pick(tk="N", comp=float("nan"))
    ok = pick(tk="O", comp=60.0)
    assert math.isnan(nan["composite_score"])
    assert [p["ticker"] for p in gpc.order_picks([nan, ok], _DAY)] == ["O", "N"]

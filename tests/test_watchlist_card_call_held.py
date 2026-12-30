"""D1 C5 (docs/plans/falling-name-hold.md; spec c:/tmp/planner_1229/d1_c5_build_spec.md §3 / §12 items 1-7, 10):
`watchlist_card_call.decide` states a HELD Watchlist card (ENTRY_HELD, or a NEAR_ENTRY fit / group /
R:R downgrade) as "not a buy today" or "no decision", with the reason and, where the hold has one, the
lift. Every other card keeps its HEAD decision byte for byte.

Pins:
  * golden grid: `decide` over every non-held fixture card equals the HEAD snapshot
    (`fixtures/held_list/head_decide_grid.json`, captured at d27cc624 before the branch existed);
  * one classifier for both surfaces: `decide(held)["kind"] == no_decision` iff
    `watchlist_lane._is_abstention(card)`;
  * the lines come from the REAL builders (`watchlist_advisor`), never from literals.
"""
import copy
import json
from pathlib import Path

import pytest

from stock_analyzer import entry_eligibility as ee
from stock_analyzer import group_cap, own_chart_hold, watchlist_advisor as wa
from stock_analyzer import watchlist_card_call as C
from stock_analyzer import watchlist_lane
from tests._held_card_grid import decide_cases
from tests.test_d1_c2_wiring import _STACK_CLOSES, AS_OF, CLEAR_MAP, FLAT, GIDS, GOOD_NEWS
from tests.test_d1_c2_wiring import _bundle as _c2_bundle
from tests.test_d1_c2_wiring import _card as _c2_card
from tests.test_d1_c2_wiring import _ctx as _c2_ctx
from tests.test_d1_c2_wiring import _data as _c2_data
from tests.test_trend_hold_a1 import HOLD_S, UNKNOWN_S
from tests.test_watchlist_entry_held import BEAR, _UNREAD, _ctx, _data, _rec

pytestmark = pytest.mark.fast

_GOLD = json.loads((Path(__file__).parent / "fixtures" / "held_list" / "head_decide_grid.json")
                   .read_text(encoding="utf-8"))
_MM = {"sectors": {"Technology"}, "reasons": {"Technology": "CPI (2026-10-19) — 3d away"}}


def _lift_of(card) -> str:
    return card["clears_when"].split(" — ", 1)[0].strip().rstrip(".")


def _kinds_ok(d):
    assert d["order"] is None and d["kind"] in (C.KIND_NOT_TODAY, C.KIND_NO_DECISION)
    assert isinstance(d["line"], str) and d["line"].endswith(".")


# ═════════════ the real held cards (one per kind) ═════════════
def _g42():
    return _c2_card(_c2_data(price=85.0))


def _stretch():
    return _c2_card(_c2_data(price=110.0))


def _stretch_g42():
    return _c2_card(_c2_data(price=74.0, closes=_STACK_CLOSES))


def _trend_stretch_g42():
    return _c2_card(_c2_data(price=74.0, closes=_STACK_CLOSES), ctx=_c2_ctx(trend_state=HOLD_S))


FIRM = {
    "macro": lambda: _rec(ctx=_ctx(macro_map=_MM)),
    "tone_bear": lambda: _rec(ctx=_ctx(tone_state=BEAR)),
    "news": lambda: _rec(ctx=_ctx(news={"compound": -0.5, "n": 2, "headline": "bad"})),
    "trend": lambda: _rec(ctx=_ctx(trend_state=HOLD_S)),
    "stretch": _stretch,
    "price_dispute": lambda: _rec(ctx=_ctx(price_check={"state": "disputed", "leg": "prev",
                                                        "gap_pct": 9.0})),
    "fund_age": lambda: _rec(data=_data(fund_cache_age_days=400)),
}
def _chart_unread():
    """A real `deterioration_unread` card: the own-chart check couldn't read its price history."""
    b = _c2_bundle()
    b["df"] = None
    chk = ee.entry_check(bundle=b, as_of=AS_OF, tone_state=FLAT, macro_map=CLEAR_MAP, news=GOOD_NEWS,
                         gate_ids=GIDS, checks=[ee.check_deterioration])
    return wa._entry_held_card("XYZ", chk, 70.0, "Buy", 85.0, 80.0, 86.0, 75.0, 2.5, None, True)


ABSTAIN = {
    "deterioration_unread": _chart_unread,
    "tone_unread": lambda: _rec(ctx=_ctx(tone_state=_UNREAD)),
    "macro_unread": lambda: _rec(ctx=_ctx(macro_map=None)),
    "trades_unread": lambda: _rec(ctx=_ctx(trades_read=False)),
    "trend_unread": lambda: _rec(ctx=_ctx(trend_state=UNKNOWN_S)),
    "stale_as_of": lambda: _rec(data=_data(stale_as_of="2026-10-10")),
}


# ═════════════ 1. G-42: one hold, the reason already carries the lift ═════════════
def test_a_single_g42_hold_states_its_reason_and_the_clear_price_and_no_second_lift():
    card = _g42()
    assert card["action"] == "ENTRY_HELD" and card["hold_kind"] == own_chart_hold.CHECK_HOLD
    d = C.decide(card)
    assert d["kind"] == C.KIND_NOT_TODAY and d["badge"] == C.BADGE_NOT_TODAY and d["tone"] == "amber"
    assert d["line"] == "Held today: " + card["hold_reason"] + "."
    assert f"{card['chart_hold']['clear_price']:.2f}" in d["line"]
    assert "It lifts when" not in d["line"]
    assert d["order"] is None


# ═════════════ 2. the firm kinds: reason plus the lift cut at " — " ═════════════
@pytest.mark.parametrize("name", sorted(FIRM))
def test_a_firm_hold_states_its_reason_and_its_lift_without_the_page_tail(name):
    card = FIRM[name]()
    assert card["action"] == "ENTRY_HELD" and len(card["holds"]) == 1, name
    assert not watchlist_lane._is_abstention(card), name
    d = C.decide(card)
    _kinds_ok(d)
    assert d["kind"] == C.KIND_NOT_TODAY, name
    want_reason = card["hold_reason"].strip().rstrip(".")
    assert d["line"] == f"Held today: {want_reason}. It lifts when {_lift_of(card)}.", name
    low = d["line"].lower()
    assert "page" not in low and "reload" not in low and "re-checked" not in low, name


def test_the_stretch_line_keeps_its_level_clause():
    card = _stretch()
    d = C.decide(card)
    assert "It lifts when the price is at or below about" in d["line"]
    assert "the level moves with each session's close" in d["line"]


# ═════════════ 3. stacked holds: the count, no lift ═════════════
def test_a_stretch_over_a_g42_hold_counts_one_other_check_and_gives_no_lift():
    card = _stretch_g42()
    assert [h["check"] for h in card["holds"]] == ["stretch", "deterioration"]
    d = C.decide(card)
    assert d["kind"] == C.KIND_NOT_TODAY
    assert d["line"] == (f"Held today: {card['hold_reason'].strip().rstrip('.')}; "
                         "1 other check also holds it.")
    assert "lifts" not in d["line"]


def test_three_stacked_holds_count_two_other_checks():
    card = _trend_stretch_g42()
    assert len(card["holds"]) == 3
    d = C.decide(card)
    assert d["line"].endswith("2 other checks also hold it.")
    assert "lifts" not in d["line"]


def test_the_group_also_held_line_counts_as_one_more_check():
    card = _g42()
    card["group_also_held"] = "Correlated group at its cap"
    assert C.decide(card)["line"].endswith("1 other check also holds it.")
    card = _stretch_g42()
    card["group_also_held"] = "Correlated group at its cap"
    assert C.decide(card)["line"].endswith("2 other checks also hold it.")


# ═════════════ 4. no decision: the same classifier as Home ═════════════
@pytest.mark.parametrize("name", sorted(ABSTAIN))
def test_an_abstention_card_is_no_decision_with_its_reason(name):
    card = ABSTAIN[name]()
    assert watchlist_lane._is_abstention(card), name
    d = C.decide(card)
    assert d["kind"] == C.KIND_NO_DECISION and d["badge"] == C.BADGE_NO_DECISION and d["tone"] == "grey"
    assert d["line"] == f"No decision: {watchlist_lane._reason_of(card, card['action'])}."
    assert d["order"] is None


def _synthetic_held_grid():
    out = []
    kinds = (sorted(watchlist_lane._ABSTAIN_HOLD) + ["tone", "macro", "news", "trend", "stretch",
                                                    "deterioration", "price_dispute", "fund_bar",
                                                    "fund_up_day", "stale", "earnings", "weird"])
    for k in kinds:
        for gv in (None, 4):
            out.append((f"hold:{k}:{gv}", {"ticker": "X", "action": "ENTRY_HELD", "hold_kind": k,
                                           "gate_value": gv, "hold_reason": f"{k} reason",
                                           "clears_when": "it clears", "holds": [{"check": k}]}))
    for k in sorted(C.HELD_NEAR_KINDS):
        out.append((f"near:{k}", {"ticker": "X", "action": "NEAR_ENTRY", "suppression_kind": k,
                                  "conditions_missing": [f"{k} missing"]}))
    return out


@pytest.mark.parametrize("cid,card", _synthetic_held_grid(), ids=[c for c, _ in _synthetic_held_grid()])
def test_the_kind_is_no_decision_iff_home_calls_it_an_abstention(cid, card):
    assert C.is_held_card(card)
    d = C.decide(card)
    _kinds_ok(d)
    assert (d["kind"] == C.KIND_NO_DECISION) == watchlist_lane._is_abstention(card), cid
    assert d["line"].startswith("No decision: " if d["kind"] == C.KIND_NO_DECISION else "Held today: ")


def test_every_abstention_set_member_is_covered_by_the_grid():
    ids = {c for c, _ in _synthetic_held_grid()}
    for k in watchlist_lane._ABSTAIN_HOLD:
        assert f"hold:{k}:None" in ids
    for k in watchlist_lane._ABSTAIN_SUPPRESSION:
        assert f"near:{k}" in ids


def test_a_stale_hold_is_an_abstention_only_without_a_gate_value():
    assert C.decide(_rec(data=_data(stale_as_of="2026-10-10")))["kind"] == C.KIND_NO_DECISION
    assert C.decide(FIRM["fund_age"]())["kind"] == C.KIND_NOT_TODAY


# ═════════════ 5. NEAR_ENTRY fit / R:R / group downgrades ═════════════
_NEAR = {
    "G-05 sector": lambda: wa.build_watchlist_recommendation(
        "XYZ", _data(), portfolio_ctx={"sector_weight_pct": 40.0, "sector_of_ticker": "Technology"}),
    "G-06 beta": lambda: wa.build_watchlist_recommendation(
        "XYZ", _data(risk_metrics={"beta": 2.5}),
        portfolio_ctx={"portfolio_beta": 2.0, "sector_weight_pct": 1.0}),
    "G-13 rr low": lambda: wa.build_watchlist_recommendation("XYZ", _data(targets={"base": 101.0})),
}


@pytest.mark.parametrize("name", sorted(_NEAR))
def test_a_fit_or_rr_downgrade_is_not_a_buy_with_its_missing_condition_and_no_lift(name):
    card = _NEAR[name]()
    assert card["action"] == "NEAR_ENTRY" and card["suppression_kind"] in C.HELD_NEAR_KINDS, name
    d = C.decide(card)
    want = watchlist_lane._reason_of(card, "NEAR_ENTRY")
    assert want == card["conditions_missing"][0].strip().rstrip("."), name
    assert d["kind"] == C.KIND_NOT_TODAY and d["line"] == f"Held today: {want}.", name


def test_a_group_cap_downgrade_is_not_a_buy_and_the_unmeasured_kinds_are_no_decision():
    firm = {"ticker": "X", "action": "NEAR_ENTRY", "suppression_kind": group_cap.CHECK_GROUP,
            "conditions_missing": ["Correlated group at its cap: Semis is 41%."]}
    assert C.decide(firm)["line"] == "Held today: Correlated group at its cap: Semis is 41%."
    for kind in (group_cap.CHECK_GROUP_UNREAD, group_cap.CHECK_GROUP_UNMEASURED):
        d = C.decide(dict(firm, suppression_kind=kind))
        assert d["kind"] == C.KIND_NO_DECISION and d["line"].startswith("No decision: ")


def test_a_natural_near_entry_is_not_a_held_card_and_keeps_its_head_decision():
    card = {"ticker": "X", "action": "NEAR_ENTRY", "suppression_kind": None,
            "sizing": {"shares": 0, "entry_lo": 1.0, "entry_hi": 2.0, "stop": 0.5}}
    assert not C.is_held_card(card)


# ═════════════ 6. the golden grid: every non-held card is byte-identical to HEAD ═════════════
def test_decide_over_the_whole_non_held_grid_equals_the_head_snapshot():
    n = 0
    bad = []
    for key, (card, called) in decide_cases().items():
        for nk in ("lane", "pick"):
            n += 1
            got = json.loads(json.dumps(C.decide(card, called=called, note_kind=nk), sort_keys=True))
            if got != _GOLD[f"{key}:{nk}"]:
                bad.append(f"{key}:{nk}")
    assert n == len(_GOLD) > 1000
    assert not bad, bad[:10]


# ═════════════ 7. a malformed held card never raises and is never a buy ═════════════
@pytest.mark.parametrize("card", [
    {"action": "ENTRY_HELD"},
    {"action": "ENTRY_HELD", "holds": "x", "hold_reason": 5, "clears_when": 5},
    {"action": "ENTRY_HELD", "holds": [None, 3], "hold_reason": None, "clears_when": None,
     "hold_kind": "macro"},
    {"action": "ENTRY_HELD", "hold_kind": "macro", "hold_reason": "r", "clears_when": " — ",
     "group_also_held": ["a"]},
    {"action": "ENTRY_HELD", "hold_kind": "macro", "hold_reason": "r", "clears_when": 5},
    {"action": "ENTRY_HELD", "hold_kind": 7, "gate_value": object()},
    {"action": "NEAR_ENTRY", "suppression_kind": "sector", "conditions_missing": "x"},
    {"action": "NEAR_ENTRY", "suppression_kind": "sector", "conditions_missing": [None, 4]},
])
def test_a_malformed_held_card_is_never_a_buy_and_never_raises(card):
    d = C.decide(card)
    _kinds_ok(d)
    assert d["kind"] != C.KIND_BUY


def test_a_held_branch_that_itself_raises_reads_as_no_decision(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(watchlist_lane, "reason_of", boom)
    d = C.decide(_g42())
    assert d["kind"] == C.KIND_NO_DECISION and d["line"] == C.NOT_SIZED_FAILED


def test_the_held_decision_never_mutates_the_card():
    card = _stretch_g42()
    before = copy.deepcopy(card)
    C.decide(card)
    assert card == before


# ═════════════ 10. which cards are held cards ═════════════
def test_is_held_card_is_false_for_every_other_card():
    assert not C.is_held_card({"action": "ENTER_NOW", "sizing": {}})
    assert not C.is_held_card({"action": "NEAR_ENTRY", "suppression_kind": None})
    assert not C.is_held_card({"action": "NEAR_ENTRY"})
    assert not C.is_held_card({"action": "NEAR_ENTRY", "suppression_kind": "entry_stretch"})
    assert not C.is_held_card({"action": "WATCH"})
    assert not C.is_held_card({"action": "DATA_UNAVAILABLE"})
    assert not C.is_held_card({"ticker": "X", "sizing": {"shares": 3}})    # a Grow pick dict: no `action`
    for junk in (None, "x", 5, [], [{"action": "ENTRY_HELD"}]):
        assert C.is_held_card(junk) is False
    assert C.is_held_card({"action": "ENTRY_HELD"})
    for k in C.HELD_NEAR_KINDS:
        assert C.is_held_card({"action": "NEAR_ENTRY", "suppression_kind": k})


def test_the_held_near_kinds_are_the_fit_kinds_plus_the_lane_abstentions():
    assert C.HELD_NEAR_KINDS == (frozenset({"sector", "beta", "rr", group_cap.CHECK_GROUP})
                                 | watchlist_lane._ABSTAIN_SUPPRESSION)


def test_no_grow_pick_dict_carries_a_held_action():
    """A Grow pick has no `action` key (the held branch would read it as a held card): the builders
    that make pick dicts never set one of the two held actions."""
    import re
    root = Path(__file__).parent.parent / "stock_analyzer"
    for name in ("daily_briefing.py", "grow_pick_card.py"):
        src = (root / name).read_text(encoding="utf-8")
        assert not re.search(r"""["']action["']\s*:\s*["'](ENTRY_HELD|NEAR_ENTRY)["']""", src), name
        assert not re.search(r"""\[["']action["']\]\s*=\s*["'](ENTRY_HELD|NEAR_ENTRY)["']""", src), name

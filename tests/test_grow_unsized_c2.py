"""Round (b) C2 (docs/plans/grow-not-buying-day.md section 1.1 / 1.3 / 1.7; owner 2026-12-01):
say when a Grow Today pick has no size today.

2026-11-30 (owner screenshot, TER): the daily new-position budget was used, so TER carried no
share count, yet the header said "Cleared all 5 portfolio checks — vetted for entry", the
banner said "ready to enter within your sizing rules", the card said "Cleared to act within
position-sizing rules" and Today's Actions said "2 Grow Today".  `entry_day_view` is the one
statement layer over the post-budget `grow_today`: header, banner, card one-liner, Today's
Actions count and the Analysis scorecard "—" all read it.  Pure; decides no hold.

Covers: the sized rule (== `budget_view.risk_footer`'s), `day_state`, the header (moved here
from `tone_freshness.grow_header_view`), the picks banner, `card_one_liner` (incl. an unsized
ETF pick), `GO_TAIL`, the count text, `scorecard_no_size_text`, and the app.py wiring pins."""
from __future__ import annotations

import ast
import copy
import json
import math
import re
import sys
from pathlib import Path

import pytest

from stock_analyzer import budget_view, daily_budget, entry_day_view as edv
from stock_analyzer import signal_reconciliation as sr
from stock_analyzer import tone_freshness as tf
from tests._ast_cache import shared_tree, source_segment

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
APP = (ROOT / "app.py").read_text(encoding="utf-8")

_GO_ONE = ("Breakout today · Score: Buy (80/100) — technical momentum and full-score "
           "analysis agree. " + sr.GO_TAIL)
_OK_RR = {"rr": 2.5, "state": "ok", "why": "ok"}
_BAD_RR = {"rr": 0.6, "state": "ok", "why": "ok"}
_BASE = ("Composite score, sector diversity, concentration limits, macro event check, and "
         "act-today conflicts all cleared.")
_READY = " The app considers these ready to enter within your sizing rules."
_CLEARED = "Cleared all 5 portfolio checks — vetted for entry."
_RR_CLAUSE_GONE = "isn't one of these checks"   # batch 1e C1: no R:R clause on the header


def _sized(shares=10):
    # price 100 (total_cost / shares) sits inside the band: the card has an order line
    return {"shares": shares, "total_cost": shares * 100.0, "stop": 90.0,
            "entry_lo": 99.0, "entry_hi": 102.0}


def _exhausted():
    return {"shares": 0, "budget_exhausted": True}


def _pick(tk="TER", sizing=None, one=_GO_ONE, rr=_OK_RR, etf=False, legacy=False):
    it = {"ticker": tk, "sector": "Semiconductors", "composite_score": 79.0,
          "sizing": sizing, "entry_rr": rr}
    if etf:
        it["asset_type"] = "etf"
    it["xref"] = ({"verdict_one_liner": one} if legacy
                  else {"verdict_reconciled": {"one_liner": one}})
    return it


def _add(tk="MSFT", sizing=None):
    return {"ticker": tk, "score": 70.0, "sizing": sizing, "entry_rr": _OK_RR}


def _grow(picks=(), adds=(), **kw):
    g = {"new_picks": list(picks), "add_positions": list(adds), "entry_hold": None,
         "message": None, "tone": "bull"}
    g.update(kw)
    return g


# ═══ the sized rule: the risk footer's, never a second definition ════════════

@pytest.mark.parametrize("shares,sized", [
    (10, True), (1, True), (2.5, True), (0, False), (-3, False), (None, False),
    (float("nan"), False), (float("inf"), False), ("abc", False), ("", False),
    # risk_footer's own rule (budget_view._num -> float()): a numeric string and a bool
    # coerce, so they are SIZED here too; the view must never disagree with the footer.
    ("3", True), (True, True), (False, False),
])
def test_sized_rule_matches_the_risk_footer(shares, sized):
    g = _grow([_pick(sizing={"shares": shares, "total_cost": 100.0, "stop": 9.0})])
    rf = budget_view.risk_footer(g)
    d = edv.day_state(g, tone="bull")
    assert d["n_sized"] == rf["n_sized"] == (1 if sized else 0)
    assert d["n_picks_sized"] == d["n_sized"]
    assert d["n"] == rf["n_setups"] == 1


def test_a_missing_or_non_dict_sizing_is_unsized():
    for sz in (None, "x", [], 5):
        g = _grow([_pick(sizing=sz)])
        assert edv.day_state(g, tone="bull")["n_sized"] == 0
        assert budget_view.risk_footer(g)["n_sized"] == 0


@pytest.mark.parametrize("picks,adds", [
    ([_sized()], []), ([_exhausted()], []), ([_sized(), _exhausted()], [_sized()]),
    ([_exhausted(), _exhausted()], [_exhausted()]), ([], [_sized(), _exhausted()]),
    ([{"shares": float("nan")}, {"shares": "3"}], [{"shares": None}, {"shares": True}]),
])
def test_n_sized_equals_the_risk_footers(picks, adds):
    g = _grow([_pick(f"P{i}", s) for i, s in enumerate(picks)],
              [_add(f"A{i}", s) for i, s in enumerate(adds)])
    rf = budget_view.risk_footer(g)
    d = edv.day_state(g, tone="bull")
    assert (d["n"], d["n_sized"]) == (rf["n_setups"], rf["n_sized"])
    assert d["n_picks"] == len(picks)
    assert d["n_picks_sized"] == sum(
        1 for s in picks if budget_view._num(s.get("shares")) is not None
        and budget_view._num(s.get("shares")) > 0)


# ═══ day_state ═══════════════════════════════════════════════════════════════

def test_offline_every_text_is_none():
    d = edv.day_state(None, tone="bull")
    assert d["state"] == "offline"
    for k in ("header", "count_text", "picks_banner", "unsized_reason", "hold_kind",
              "hold_reason", "hold_clears"):
        assert d[k] is None, k
    assert d["show_per_idea_caption"] is False and d["n"] == 0


def test_states_over_the_day_shapes():
    assert edv.day_state(_grow(), tone="bull")["state"] == "no_setups"
    assert edv.day_state({}, tone="flat")["state"] == "no_setups"
    assert edv.day_state(_grow([_pick(sizing=_sized())]), tone="bull")["state"] == "buying"
    assert edv.day_state(_grow([_pick(sizing=_exhausted())]),
                         tone="bull")["state"] == "buying_unsized"
    assert edv.day_state(_grow([_pick("A", _sized()), _pick("B", _exhausted())]),
                         tone="bull")["state"] == "buying_partial"
    held = _grow(entry_hold={"check": "tone_unread", "reason": "x", "clears_when": "y"})
    assert edv.day_state(held, tone="flat")["state"] == "held"
    assert edv.day_state(_grow(tone="bear", message="Defer"), tone="bear")["state"] == "protect"


@pytest.mark.parametrize("hold,kind", [
    ({"check": "tone_not_today", "phase": "pre_open"}, "pre_open"),
    ({"check": "tone_not_today", "phase": "after_close"}, "after_close"),
    ({"check": "tone_not_today", "phase": "closed_day"}, "closed_day"),
    ({"check": "tone_not_today", "phase": "earlier_day"}, "earlier_day"),
    ({"check": "tone_unread"}, "tone_unread"),
    ({"check": "macro_unread"}, "macro_unread"),
    ({"check": "trades_unread"}, "trades_unread"),
    ({"check": "trend"}, "trend"),
    ({"check": "trend_unread"}, "trend_unread"),
    ({"check": "tone_not_today"}, None),            # a legacy hold with no phase: unnamed
    ({"check": "something_new"}, None),
])
def test_hold_kind(hold, kind):
    hold = dict(hold, reason="why", clears_when="when")
    d = edv.day_state(_grow(entry_hold=hold), tone="flat")
    assert d["state"] == "held" and d["hold_kind"] == kind
    assert (d["hold_reason"], d["hold_clears"]) == ("why", "when")
    assert d["header"] is None and d["picks_banner"] is None


def test_also_trend_is_read_from_the_merged_hold_or_a_bear_trend_read():
    h = {"check": "tone_not_today", "phase": "pre_open", "also_check": "trend"}
    assert edv.day_state(_grow(entry_hold=h), tone="flat")["also_trend"] is True
    h2 = {"check": "tone_not_today", "phase": "pre_open"}
    assert edv.day_state(_grow(entry_hold=h2), tone="flat")["also_trend"] is False
    bear = _grow(tone="bear", message="Defer", trend_hold={"state": "hold"})
    assert edv.day_state(bear, tone="bear")["also_trend"] is True


def test_the_crash_path_is_unknown_never_ready(monkeypatch):
    class _Boom:
        def __str__(self):
            raise RuntimeError("boom")
    g = _grow([_pick(sizing=_sized())])
    g["new_picks"][0]["ticker"] = _Boom()
    assert budget_view.risk_footer(g)["state"] == "unknown"        # the footer's crash path
    assert budget_view.risk_footer(g)["n_setups"] == 0
    d = edv.day_state(g, tone="bull")
    assert d["state"] == "unknown"
    blob = json.dumps({k: v for k, v in d.items()}).lower()
    assert "ready" not in blob and "vetted" not in blob
    assert d["header"] is None and d["picks_banner"]["muted"] is True
    assert d["show_per_idea_caption"] is False
    assert d["count_text"] == "1 Grow Today"
    # the same through a footer that fails outright
    monkeypatch.setattr(budget_view, "risk_footer",
                        lambda *a, **k: {"state": "unknown", "n_setups": 0, "n_sized": 0,
                                         "unsized": []})
    assert edv.day_state(_grow([_pick(sizing=_sized())]), tone="bull")["state"] == "unknown"


def test_never_raises_and_never_mutates():
    for g in (None, 5, "x", [], {}, {"new_picks": "x"}, {"new_picks": [None, 3, "a"]},
              {"new_picks": [{"sizing": {"shares": object()}}]}, {"entry_hold": "x"}):
        for tone in ("bull", "flat", "bear", None, 3):
            d = edv.day_state(g, tone=tone)
            json.dumps(d)
    g = _grow([_pick(sizing=_exhausted())], [_add(sizing=_sized())])
    snap = copy.deepcopy(g)
    d = edv.day_state(g, tone="bull", called=True)
    assert g == snap
    json.dumps(d)


def test_day_state_carries_called():
    assert edv.day_state(_grow(), tone="bull", called=True)["called"] is True
    assert edv.day_state(_grow(), tone="bull")["called"] is False


# ═══ the header (moved from tone_freshness.grow_header_view) ══════════════════

def test_header_all_sized_is_the_old_line():
    g = _grow([_pick(sizing=_sized())], [_add(sizing=_sized())])
    assert edv.day_state(g, tone="bull")["header"] == _CLEARED


def test_header_none_sized_names_the_reason():
    g = _grow([_pick("A", _exhausted()), _pick("B", _exhausted())])
    h = edv.day_state(g, tone="bull")["header"]
    why = budget_view.unsized_reason(_exhausted())
    assert h == f"Cleared all 5 portfolio checks, but none has a size today ({why})."
    assert "vetted for entry" not in h


def test_header_partial_adds_the_count():
    g = _grow([_pick("A", _sized()), _pick("B", _exhausted()), _pick("C", _exhausted())])
    h = edv.day_state(g, tone="bull")["header"]
    assert h == _CLEARED + " 2 of 3 not sized today."


def test_header_counts_picks_and_adds_together():
    g = _grow([_pick("A", _sized())], [_add("M", _exhausted())])
    assert edv.day_state(g, tone="bull")["header"] == _CLEARED + " 1 of 2 not sized today."


def test_header_carries_no_rr_clause_in_every_state():
    bad = {"rr": 0.6, "state": "ok", "why": "ok"}
    why = budget_view.unsized_reason(_exhausted())
    cases = [
        (_grow([_pick("A", _sized(), rr=bad)]), _CLEARED),
        (_grow([_pick("A", _exhausted(), rr=bad)]),
         f"Cleared all 5 portfolio checks, but none has a size today ({why})."),
        (_grow([_pick("A", _sized(), rr=bad), _pick("B", _exhausted())]),
         _CLEARED + " 1 of 2 not sized today."),
        (_grow([_pick("A", _sized())], [dict(_add("M", _sized()), entry_rr=bad)]),
         _CLEARED),
    ]
    for g, want in cases:
        h = edv.day_state(g, tone="bull")["header"]
        assert h == want and _RR_CLAUSE_GONE not in h and "R:R" not in h


@pytest.mark.parametrize("bad", [{"rr": 0.6, "state": "ok"}, {"rr": -1, "state": "no_upside"},
                                 {"rr": None, "state": "unknown", "why": "missing_input"}])
def test_header_has_no_rr_clause_for_each_note_kind(bad):
    for g in (_grow([_pick("A", _sized()), _pick("B", _sized(), rr=bad)]),
              _grow([_pick("A", _sized())], [dict(_add("M", _sized()), entry_rr=bad)])):
        assert edv.day_state(g, tone="bull")["header"] == _CLEARED


def test_the_rr_clause_text_is_nowhere_in_the_app_or_the_modules():
    files = [ROOT / "app.py", *sorted((ROOT / "stock_analyzer").glob("*.py"))]
    for f in files:
        assert _RR_CLAUSE_GONE not in f.read_text(encoding="utf-8"), f.name


@pytest.mark.parametrize("g", [None, {}, _grow(), {"new_picks": [], "add_positions": []}])
def test_header_needs_a_setup_on_a_bull_day(g):                 # GrowClearedNoPicks
    assert edv.day_state(g, tone="bull")["header"] is None


@pytest.mark.parametrize("tone", ["flat", "bear", None])
def test_header_none_off_a_bull_day(tone):
    g = _grow([_pick(sizing=_sized())])
    assert edv.day_state(g, tone=tone)["header"] is None


def test_header_none_on_a_held_or_bear_day():
    held = _grow([_pick(sizing=_sized())], entry_hold={"check": "tone_unread", "reason": "x"})
    assert edv.day_state(held, tone="bull")["header"] is None
    bear = _grow([_pick(sizing=_sized())], tone="bear", message="Defer")
    assert edv.day_state(bear, tone="bull")["header"] is None


def test_non_dict_items_count_as_setups_but_never_as_sized():
    d = edv.day_state({"new_picks": [1], "add_positions": []}, tone="bull")
    assert (d["n"], d["n_sized"]) == (1, 0)
    assert d["count_text"] == "1 Grow Today (none sized)"


def test_generic_no_size_reason_is_left_out_of_the_header():
    g = _grow([_pick(sizing={"shares": 0})])
    assert budget_view.unsized_reason({"shares": 0}) == "no size"
    h = edv.day_state(g, tone="bull")["header"]
    assert h == "Cleared all 5 portfolio checks, but none has a size today."


def test_two_different_reasons_are_both_named():
    g = _grow([_pick("A", {"shares": 0, "budget_exhausted": True}),
               _pick("B", {"shares": 0, "ceiling_infeasible": True})])
    d = edv.day_state(g, tone="bull")
    a = budget_view.unsized_reason({"budget_exhausted": True})
    b = budget_view.unsized_reason({"ceiling_infeasible": True})
    assert d["unsized_reason"] == f"{a}; {b}"
    assert f"({a}; {b})" in d["header"]


def test_a_called_budget_names_net_capital():
    g = _grow([_pick(sizing=_exhausted())])
    d = edv.day_state(g, tone="bull", called=True)
    assert d["unsized_reason"] == "net capital is at or below zero"


# ═══ the picks banner and the per-idea caption ═══════════════════════════════

def test_banner_all_sized_is_the_old_text_not_muted():
    d = edv.day_state(_grow([_pick("A", _sized()), _pick("B", _sized())]), tone="bull")
    assert d["picks_banner"] == {"text": _BASE + _READY, "muted": False}
    assert d["show_per_idea_caption"] is True


def test_banner_partial_keeps_ready_and_adds_the_count():
    g = _grow([_pick("A", _sized()), _pick("B", _exhausted()), _pick("C", _exhausted())])
    d = edv.day_state(g, tone="bull")
    assert d["picks_banner"] == {
        "text": _BASE + _READY + " 2 of 3 have no size today; each card says why.",
        "muted": False}
    assert d["show_per_idea_caption"] is True


def test_banner_none_sized_is_muted_and_not_an_entry():
    g = _grow([_pick("A", _exhausted()), _pick("B", _exhausted())])
    d = edv.day_state(g, tone="bull")
    why = budget_view.unsized_reason(_exhausted())
    assert d["picks_banner"] == {
        "text": (_BASE + f" None has a size today ({why}); listed for reference, "
                 "not as an entry today."),
        "muted": True}
    assert "ready to enter" not in d["picks_banner"]["text"]
    assert d["show_per_idea_caption"] is False


def test_banner_is_picks_scope_only():
    g = _grow([_pick("A", _exhausted())], [_add("M", _sized())])
    d = edv.day_state(g, tone="bull")
    assert d["picks_banner"]["muted"] is True and d["show_per_idea_caption"] is False
    assert (d["n_picks"], d["n_picks_sized"], d["n"], d["n_sized"]) == (1, 0, 2, 1)
    g2 = _grow([_pick("A", _sized())], [_add("M", _exhausted())])
    d2 = edv.day_state(g2, tone="bull")
    assert d2["picks_banner"] == {"text": _BASE + _READY, "muted": False}


def test_banner_none_without_picks():
    assert edv.day_state(_grow(adds=[_add("M", _sized())]), tone="bull")["picks_banner"] is None
    assert edv.day_state(_grow(), tone="bull")["picks_banner"] is None


# ═══ count text (Today's Actions) ════════════════════════════════════════════

def test_count_text():
    assert edv.day_state(_grow([_pick("A", _exhausted()), _pick("B", _exhausted())]),
                         tone="bull")["count_text"] == "2 Grow Today (none sized)"
    assert edv.day_state(_grow([_pick("A", _exhausted())]),
                         tone="bull")["count_text"] == "1 Grow Today (none sized)"
    assert edv.day_state(_grow([_pick("A", _sized()), _pick("B", _exhausted())],
                               [_add("M", _sized())]),
                         tone="bull")["count_text"] == "3 Grow Today (2 sized)"
    assert edv.day_state(_grow([_pick("A", _sized())]),
                         tone="bull")["count_text"] == "1 Grow Today"
    assert edv.day_state(_grow(), tone="bull")["count_text"] == "0 Grow Today"
    held = _grow(entry_hold={"check": "tone_unread", "reason": "x"})
    assert edv.day_state(held, tone="flat")["count_text"] == "Grow Today held"


def test_count_text_extends_grow_count_text_on_every_other_day():
    for g in (_grow(), _grow([_pick(sizing=_sized())]),
              _grow(entry_hold={"check": "trend", "reason": "x"}),
              _grow(tone="bear", message="Defer")):
        d = edv.day_state(g, tone="bull")
        assert d["count_text"].startswith(tf.grow_count_text(g))


# ═══ card_one_liner ══════════════════════════════════════════════════════════

def test_sized_card_is_byte_identical():
    it = _pick(sizing=_sized())
    assert edv.card_one_liner(it, edv.day_state(_grow([it]), tone="bull")) == _GO_ONE


# PickZoneGuardEmailOnly C3: "sized" on the card means "the card can state an order line"
# (`pick_order.order_line(..., MORNING)`), so a pick with shares but no usable band is NOT
# "Cleared to act" (a buy call with no order).
_NO_ORDER_TEXT = _GO_ONE[:-len(sr.GO_TAIL)] + "Cleared every check, but not sized today."


def test_shares_with_a_band_holding_the_price_keep_the_go_line():
    it = _pick(sizing=_sized())
    assert edv.card_one_liner(it, None) == _GO_ONE
    assert edv.card_line_is_unsized(it, None) is False


@pytest.mark.parametrize("band", [{"entry_lo": None}, {"entry_hi": None},
                                  {"entry_lo": None, "entry_hi": None},
                                  {"entry_lo": "x", "entry_hi": 102.0}, {"entry_lo": 103.0}])
def test_shares_with_no_usable_band_read_not_sized_today(band):
    it = _pick(sizing=dict(_sized(), **band))
    assert edv._is_sized(it) is True                 # the risk footer's rule is unchanged
    assert edv.card_one_liner(it, None) == _NO_ORDER_TEXT
    assert edv.card_line_is_unsized(it, None) is True


def test_shares_with_the_price_outside_the_band_read_not_sized_today():
    for lo, hi in ((101.0, 105.0), (90.0, 98.0)):    # price = 1000 / 10 = 100
        it = _pick(sizing=dict(_sized(), entry_lo=lo, entry_hi=hi))
        assert edv.card_one_liner(it, None) == _NO_ORDER_TEXT
        assert edv.card_line_is_unsized(it, None) is True


def test_shares_with_no_cost_have_no_price_to_check_and_no_order():
    sz = _sized()
    del sz["total_cost"]
    it = _pick(sizing=sz)
    assert edv.card_one_liner(it, None) == _NO_ORDER_TEXT


def test_no_sizing_is_as_before():
    it = _pick(sizing=None)
    assert edv.card_one_liner(it, None) == _NO_ORDER_TEXT
    assert edv.card_line_is_unsized(it, None) is True


def test_order_text_with_the_card_markdown_args_never_carries_a_tilde():
    from datetime import date
    from stock_analyzer import pick_order
    line = pick_order.order_line(_sized(), mode=pick_order.MORNING)
    for money in (None, lambda d: "$•••", lambda d: f"${d:,.0f}"):
        t = pick_order.order_text(line, day=date(2026, 12, 28), money=money, approx="≈")
        assert "~" not in t and "≈" in t
        assert t.startswith("Buy today (Mon 12-28): ≈10 shares between $99.00 and $102.00")


def test_unsized_go_card_swaps_the_tail_for_the_reason():
    it = _pick(sizing=_exhausted())
    d = edv.day_state(_grow([it]), tone="bull")
    out = edv.card_one_liner(it, d)
    why = budget_view.unsized_reason(_exhausted())
    assert out == _GO_ONE[:-len(sr.GO_TAIL)] + f"Cleared every check, but not sized today: {why}."
    assert sr.GO_TAIL not in out and "position-sizing rules" not in out


def test_unsized_card_with_no_flag_says_not_sized_today_without_a_reason():
    it = _pick(sizing={"shares": 0})
    out = edv.card_one_liner(it, edv.day_state(_grow([it]), tone="bull"))
    assert out.endswith("Cleared every check, but not sized today.")
    assert "no size" not in out
    assert edv.card_one_liner(_pick(sizing=None), None).endswith(
        "Cleared every check, but not sized today.")


def test_called_and_exhausted_wording():
    it = _pick(sizing=_exhausted())
    exhausted = edv.card_one_liner(it, edv.day_state(_grow([it]), tone="bull"))
    called = edv.card_one_liner(it, edv.day_state(_grow([it]), tone="bull", called=True))
    assert "budget is used up" in exhausted
    assert called.endswith("not sized today: net capital is at or below zero.")


def test_unsized_etf_pick_is_swapped_too():                     # feedback_reused_gate_check_funds
    one = ("Score: Buy (74/100) — technical momentum and full-score analysis agree. "
           + sr.GO_TAIL)
    it = _pick("SMH", sizing={"shares": 0, "ceiling_infeasible": True}, one=one, etf=True)
    out = edv.card_one_liner(it, edv.day_state(_grow([it]), tone="bull"))
    assert out == (one[:-len(sr.GO_TAIL)] + "Cleared every check, but not sized today: "
                   + budget_view.unsized_reason({"ceiling_infeasible": True}) + ".")
    sized = _pick("SMH", sizing=_sized(), one=one, etf=True)
    assert edv.card_one_liner(sized, None) == one


def test_a_verify_one_liner_says_not_sized_when_unsized():
    # GrowCardNotABuy: a Verify pick with no order no longer reads unchanged beside a hold badge
    one = "Open Analysis to confirm before acting."
    it = _pick(sizing=_exhausted(), one=one)
    d = edv.day_state(_grow([it]), tone="bull")
    assert edv.card_one_liner(it, d) == f"{one} Not sized today: {budget_view.unsized_reason(_exhausted())}."
    flagless = _pick(sizing={"shares": 0}, one=one)
    assert edv.card_one_liner(flagless, None) == f"{one} Not sized today."
    # sized with an order line: unchanged
    assert edv.card_one_liner(_pick(sizing=_sized(), one=one), None) == one


def test_the_legacy_xref_field_and_empty_text():
    it = _pick(sizing=_exhausted(), legacy=True)
    assert "not sized today" in edv.card_one_liner(it, None)
    assert edv.card_one_liner(_pick(sizing=_exhausted(), one=""), None) == ""
    assert edv.card_one_liner({"ticker": "X", "sizing": _exhausted()}, None) == ""
    assert edv.card_one_liner({"ticker": "X", "xref": None}, None) == ""


def test_card_one_liner_never_raises():
    for it in (None, 5, "x", [], {}, {"xref": 3}, {"xref": {"verdict_reconciled": 3}},
               {"xref": {"verdict_reconciled": {"one_liner": 7}}}):
        for day in (None, 3, {}, {"called": object()}):
            edv.card_one_liner(it, day)


def test_go_tail_is_pinned_in_both_go_branches():
    assert sr.GO_TAIL == "Cleared to act within position-sizing rules."
    a = sr.reconcile_signals("X", 90, composite_score=80, composite_signal="Buy",
                             is_mover=True)
    b = sr.reconcile_signals("X", 90, composite_score=85, composite_signal="Strong Buy",
                             momentum_available=False, is_held=True)
    for r in (a, b):
        assert r["verdict"] == "go" and r["one_liner"].endswith(sr.GO_TAIL)
    assert a["one_liner"] == ("Breakout today · Score: Buy (80/100) — technical momentum and "
                              "full-score analysis agree. Cleared to act within position-sizing rules.")
    assert b["one_liner"] == ("Score: Strong Buy (85/100) — full multi-factor analysis confirms "
                              "this add; there is no separate scanner momentum reading for a "
                              "position you already hold. Cleared to act within position-sizing rules.")
    # no other branch carries the sentence
    c = sr.reconcile_signals("X", 90, composite_score=70, composite_signal="Hold")
    assert sr.GO_TAIL not in c["one_liner"]
    src = (ROOT / "stock_analyzer" / "signal_reconciliation.py").read_text(encoding="utf-8")
    assert src.count("Cleared to act within position-sizing rules.") == 1   # the constant only


# ═══ scorecard "—" ═══════════════════════════════════════════════════════════

def test_scorecard_no_size_text():
    f = edv.scorecard_no_size_text
    assert f(daily_budget.BUDGET_EXHAUSTED, False) == "— (no size today: budget used)"
    assert f(daily_budget.BUDGET_EXHAUSTED, True) == (
        f"— (no size today: {daily_budget.CALLED_REASON})")
    assert f(daily_budget.BUDGET_UNKNOWN, False) == "— (no size today: budget couldn't be checked)"
    for s in (None, "", "sized", daily_budget.SIZED, daily_budget.BUDGET_PARTIAL,
              daily_budget.PASSTHROUGH, "grow_today", "whatever", 3):
        assert f(s, False) == "—" and f(s, True) == "—"


def test_the_budget_view_statuses_the_scorecard_reads_exist():
    r = budget_view._ps_result(daily_budget.BUDGET_EXHAUSTED)
    assert r["status"] == daily_budget.BUDGET_EXHAUSTED
    assert edv.scorecard_no_size_text(r["status"], False).startswith("— (no size today")


# ═══ SURFACES and module shape ═══════════════════════════════════════════════

def test_surfaces():
    assert edv.SURFACES == (
        "grow_header", "picks_banner", "pick_card_one_liner", "held_cards",
        "todays_actions_count", "hero_line", "analysis_scorecard_shares",
        "pick_card_badge", "pick_tier_summary")


def test_entry_day_view_is_pure_and_a_gate_file():
    src = (ROOT / "stock_analyzer" / "entry_day_view.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            mods.add((n.module or "").split(".")[0])
    assert "streamlit" not in mods and "pandas" not in mods and "datetime" not in mods
    assert "margin" not in src.replace("margin_", "")
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/entry_day_view.py" in p._GATE_FILES
    margin_src = (ROOT / "tests" / "test_margin.py").read_text(encoding="utf-8")
    assert '"stock_analyzer.entry_day_view"' in margin_src


def test_no_threshold_literal_in_the_view():
    src = (ROOT / "stock_analyzer" / "entry_day_view.py").read_text(encoding="utf-8")
    assert "constants" not in src      # nothing is compared against a policy value here


# ═══ tone_freshness.grow_header_view no longer owns the cleared line ═════════

def test_grow_header_view_drops_the_cleared_keys():
    v = tf.grow_header_view({"new_picks": [_pick(sizing=_sized())]}, "bull")
    assert set(v) == {"held", "count", "subtitle"}
    assert v == {"held": False, "count": " (1 setup)", "subtitle": ""}
    assert not hasattr(tf, "CLEARED_TEXT")
    src = (ROOT / "stock_analyzer" / "tone_freshness.py").read_text(encoding="utf-8")
    assert "Cleared all 5" not in src and "grow_rr_note" not in src


# ═══ app.py wiring pins ══════════════════════════════════════════════════════

def _fn(name):
    tree = shared_tree(ROOT / "app.py")
    return next(n for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == name)


def _seg(node):
    return source_segment(APP, node)


def test_app_has_no_ready_to_enter_literal():
    assert "ready to enter within your sizing rules" not in APP
    assert "vetted for entry" not in APP
    assert "None has a size today" not in APP
    assert "Cleared every check, but not sized today" not in APP
    assert "Cleared all 5 portfolio checks, but none" not in APP


def test_the_header_reads_only_from_entry_day_view():
    src = _seg(_fn("_render_grow_today"))
    assert 'day["header"]' in src
    assert '_safe_html(_g_header)' in src
    assert 'cleared_text' not in APP and 'show_cleared' not in APP


def test_the_banner_and_caption_read_only_from_entry_day_view():
    src = _seg(_fn("_render_grow_today"))
    assert 'day["picks_banner"]' in src
    i = src.index('day["picks_banner"]')
    block = src[i:i + 1600]
    assert "_safe_html(_pb_text)" in block                  # the text is escaped at the sink
    assert '_pb["muted"]' in block                           # the muted palette is the view's call
    # the per-idea caption sits directly under the view's flag
    j = src.index("Each size is at most that idea's own maximum")
    assert 'if day["show_per_idea_caption"]:' in src[j - 200:j]


def test_the_card_one_liner_comes_from_card_one_liner():
    src = _seg(_fn("_render_grow_today"))
    # GrowCardNotABuy: the line comes from grow_pick_card.pick_card_view, which reads card_one_liner
    assert "grow_pick_card.pick_card_view(_gp, day)" in src
    assert re.search(r'_v_one\s*=\s*_pv\["line"\]', src)
    assert '_reconciled.get("one_liner")' not in src


def test_today_actions_count_comes_from_the_day_view():
    flat = " ".join(APP.split())
    # Batch 1b C1c: an offline Brief passes None (its stub grow_today is {}).
    assert ("_grow_day = entry_day_view.day_state( None if is_offline_brief(_daily_brief) "
            "else _db_grow, tone=_db_tone,") in flat
    assert '_grow_day["count_text"]' in APP
    assert "_render_grow_today(_db_grow, _db_tone, _grow_day)" in APP
    # computed once per render: a single day_state call site
    assert APP.count("entry_day_view.day_state(") == 1


def test_the_scorecard_dash_reads_the_plan_status():
    assert "entry_day_view.scorecard_no_size_text(" in APP
    i = APP.index("entry_day_view.scorecard_no_size_text(")
    blk = APP[i - 700:i + 400]
    assert '_an_bplan["results"]' in blk and '"status"' in blk


def test_no_new_session_state_cache_and_no_constants_compare():
    assert "_grow_day_cache" not in APP and "_day_state_cache" not in APP
    assert "entry_day_view" not in (ROOT / "stock_analyzer" / "coord_freshness.py").read_text(
        encoding="utf-8")


def test_the_new_html_interpolations_are_escaped():
    src = _seg(_fn("_render_grow_today"))
    for frag in ("_safe_html(_g_header)", "_safe_html(_pb_text)"):
        assert frag in src
    i = src.index('day["picks_banner"]')
    assert "**" not in src[i:i + 1800]


def test_the_view_changes_no_hold_input():
    """Display only: the Grow Today dict the view reads is the one the rec rows read."""
    g = _grow([_pick(sizing=_exhausted())], [_add(sizing=_sized())])
    snap = json.dumps(g, sort_keys=True, default=str)
    edv.day_state(g, tone="bull", called=True)
    edv.card_one_liner(g["new_picks"][0], edv.day_state(g, tone="bull"))
    assert json.dumps(g, sort_keys=True, default=str) == snap
    assert math.isfinite(1.0)


# ═══ C3b-7: sized Watchlist lane buys count on Today's Actions ═══════════════

def _lane(*cards):
    return {"state": "ok", "cards": list(cards)}


def _lcard(tk="NVDA", shares=10, action="ENTER_NOW"):
    # PickZoneGuardEmailOnly follow-on (owner Q6, 2026-12-28): a lane card shows a size only through
    # pick_order's buy line, so the sizing carries its band and a cost whose price (100) sits inside it
    return {"ticker": tk, "action": action, "score": 72.0, "rr": 2.4,
            "sizing": ({"shares": shares, "total_cost": 1000.0, "entry_lo": 99.0, "entry_hi": 101.0}
                       if shares is not None else None)}


def test_lane_sized_count_counts_only_sized_enter_now_cards():
    f = tf.lane_sized_count
    assert f({"watchlist_lane": _lane(_lcard("A"), _lcard("B"))}) == 2
    assert f({"watchlist_lane": _lane(_lcard("A"), _lcard("B", shares=0))}) == 1
    assert f({"watchlist_lane": _lane(_lcard("A", action="NEAR_ENTRY"))}) == 0
    assert f({"watchlist_lane": _lane(_lcard("A", shares=None))}) == 0
    assert f({"watchlist_lane": _lane(_lcard("A", shares=True))}) == 0
    assert f({"watchlist_lane": _lane(_lcard("A", shares=float("nan")))}) == 0
    # the count reads the block's own reader (watchlist_lane_view.shown_buys), so it never disagrees
    # with the block: since the follow-on (Q6) the block states a size only through pick_order's line,
    # which reads no numeric string as a share count, so the block shows no size and the count is 0
    assert f({"watchlist_lane": _lane(_lcard("A", shares="10"))}) == 0
    for bad in (None, "x", 7, [], {}, {"cards": None}, {"cards": "y"}, {"cards": [None, 3, "z"]}):
        assert f({"watchlist_lane": bad}) == 0
    assert f(None) == 0 and f({}) == 0 and f("g") == 0


def test_grow_count_text_adds_the_watchlist_count_only_when_positive():
    g = _grow([_pick("A", _sized())])
    assert tf.grow_count_text(g) == "1 Grow Today"
    g["watchlist_lane"] = _lane()
    assert tf.grow_count_text(g) == "1 Grow Today"
    g["watchlist_lane"] = _lane(_lcard("N", shares=0))
    assert tf.grow_count_text(g) == "1 Grow Today"
    g["watchlist_lane"] = _lane(_lcard("N"))
    assert tf.grow_count_text(g) == "1 Grow Today · 1 Watchlist"
    g["watchlist_lane"] = _lane(_lcard("N"), _lcard("M"))
    assert tf.grow_count_text(g) == "1 Grow Today · 2 Watchlist"
    g["watchlist_lane"] = "garbage"
    assert tf.grow_count_text(g) == "1 Grow Today"


def test_a_held_grow_stays_grow_today_held_with_a_lane():
    g = _grow(entry_hold={"check": "tone_unread", "reason": "x"})
    g["watchlist_lane"] = _lane(_lcard("N"))
    assert tf.grow_count_text(g) == "Grow Today held"
    assert edv.day_state(g, tone="flat")["count_text"] == "Grow Today held"


def test_day_state_count_text_carries_the_watchlist_count_on_buying_states():
    g = _grow([_pick("A", _exhausted())])
    g["watchlist_lane"] = _lane(_lcard("N"))
    assert edv.day_state(g, tone="bull")["count_text"] == "1 Grow Today (none sized) · 1 Watchlist"
    g = _grow([_pick("A", _sized()), _pick("B", _exhausted())])
    g["watchlist_lane"] = _lane(_lcard("N"), _lcard("M"))
    assert edv.day_state(g, tone="bull")["count_text"] == "2 Grow Today (1 sized) · 2 Watchlist"
    g["watchlist_lane"] = _lane(_lcard("N", shares=0))
    assert edv.day_state(g, tone="bull")["count_text"] == "2 Grow Today (1 sized)"
    # fully sized day: the plain count, plus the lane's
    g = _grow([_pick("A", _sized())])
    g["watchlist_lane"] = _lane(_lcard("N"))
    assert edv.day_state(g, tone="bull")["count_text"] == "1 Grow Today · 1 Watchlist"


def test_count_text_without_a_lane_is_byte_identical():
    g = _grow([_pick("A", _sized()), _pick("B", _exhausted())])
    base = edv.day_state(copy.deepcopy(g), tone="bull")["count_text"]
    for lane in (None, "x", {}, {"cards": None}, {"cards": []}):
        w = copy.deepcopy(g)
        w["watchlist_lane"] = lane
        assert edv.day_state(w, tone="bull")["count_text"] == base == "2 Grow Today (1 sized)"

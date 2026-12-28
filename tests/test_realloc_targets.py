"""ReallocateUnsized + GrowRrUndisclosed option (c) (docs/plans/2026-11-30-fix-specs.md §3
and §8; docs/bug-register.md).

2026-11-30 (owner, 🏠 Home): CRWD's weak-large trim card read "Reallocate to: CSGP
(composite 65)." while Grow Today on the same screen said CSGP was "not sized: today's
new-position budget … is already used", and 📈 Analysis read CSGP's entry R:R as 0.6:1.
The pointer (`app.py` `_alt_targets`) listed every Grow Today pick / add with a score,
with no size check and no R:R check, and printed the score with `:.0f`.

`realloc_targets.targets` now names only a pick / add that Grow Today SIZED today (shares
> 0 on the post-budget sizing) AND whose bundle-basis entry R:R (`entry_rr`, the G-32
shadow field) reads ok at or above RR_ENTRY_MIN (owner option (c), 2026-11-30: no_upside
and unknown are skipped too). Every name it leaves out is listed with the reason. Grow
Today's own picks, sizes and the G-32 shadow population are unchanged (pointer only).
"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from stock_analyzer import constants as C
from stock_analyzer import g32_shadow
from stock_analyzer import realloc_targets as rt

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
APP = (ROOT / "app.py").read_text(encoding="utf-8")

OK_RR = {"rr": 2.6, "state": "ok", "why": "ok"}


def _sz(shares=10, **extra):
    d = {"shares": shares, "total_cost": 1000.0, "stop": 90.0} if shares is not None else {}
    d.update(extra)
    return d


def _pick(t, score, sizing=None, rr=OK_RR):
    it = {"ticker": t, "composite_score": score,
          "sizing": _sz() if sizing is None else sizing}
    if rr is not None:
        it["entry_rr"] = rr
    return it


def _add(t, score, sizing=None, rr=OK_RR):
    it = {"ticker": t, "score": score, "sizing": _sz() if sizing is None else sizing}
    if rr is not None:
        it["entry_rr"] = rr
    return it


def _grow(picks=(), adds=()):
    return {"new_picks": list(picks), "add_positions": list(adds)}


def _plain(text):
    assert "$" not in text and "**" not in text and "<" not in text and ">" not in text


_NO_CANDIDATE = {"names": [], "skipped": [], "text": (
    "No reallocation target today: 🏠 Grow Today and its 📋 Watchlist lane have no sized buy. "
    "Hold the cash.")}


# ═══ the owner's case ═══════════════════════════════════════════════════════

def test_csgp_unsized_by_the_budget_is_not_a_target():
    g = _grow([_pick("CSGP", 65.0, sizing={"budget_exhausted": True,
                                            "sizing_version": 6})])
    out = rt.targets(g, "CRWD")
    assert out["names"] == []
    assert out["skipped"] == [{"ticker": "CSGP", "kind": "size",
                               "why": "today's new-position budget is used up"}]
    assert out["text"] == ("No reallocation target today: CSGP — today's new-position "
                           "budget is used up. Hold the cash.")
    _plain(out["text"])


def test_csgp_sized_but_below_the_2_to_1_bar_is_not_a_target():
    g = _grow([_pick("CSGP", 66.3, rr={"rr": 0.6, "state": "ok", "why": "ok"})])
    out = rt.targets(g, "CRWD")
    assert out["names"] == []
    assert out["skipped"] == [{"ticker": "CSGP", "kind": "rr",
                               "why": "entry R:R 0.6:1, below the 2:1 entry bar"}]
    # C3b-7: the lane is read directly, so the old "or see 📋 Watchlist" either/or is retired
    assert out["text"] == ("No reallocation target today: CSGP — entry R:R 0.6:1, below "
                           "the 2:1 entry bar. Hold the cash.")


# ═══ what counts as sized ════════════════════════════════════════════════════

@pytest.mark.parametrize("sizing, why", [
    ({"budget_exhausted": True}, "today's new-position budget is used up"),
    ({"budget_unknown": True, "budget_reason": "x"}, "the budget couldn't be checked"),
    ({"room_infeasible": True}, "no room left under the position cap"),
    ({"stop_infeasible": True}, "price is at or below the stop"),
    ({}, "no size"),
    ({"shares": 0}, "no size"),
    ({"shares": float("nan")}, "no size"),
    ({"shares": -3}, "no size"),
    ({"shares": True}, "no size"),
    ({"shares": "10"}, "no size"),
    (None, "no size"),
    ("garbage", "no size"),
])
def test_an_item_without_a_positive_size_is_skipped_with_the_reason(sizing, why):
    it = _pick("CSGP", 70.0)
    it["sizing"] = sizing
    out = rt.targets(_grow([it]), None)
    assert out["names"] == [] and out["skipped"] == [
        {"ticker": "CSGP", "kind": "size", "why": why}]


def test_a_margin_called_budget_reads_net_capital_at_or_below_zero():
    g = _grow([_pick("CSGP", 70.0, sizing={"budget_exhausted": True})])
    out = rt.targets(g, None, budget_cache={"state": "called"})
    assert out["skipped"][0]["why"] == "net capital is at or below zero"
    for cache in (None, {"state": "ok"}, "x"):
        assert rt.targets(g, None, budget_cache=cache)["skipped"][0]["why"] == (
            "today's new-position budget is used up")


def test_an_add_without_a_size_is_skipped_too():
    g = _grow(adds=[_add("MSFT", 72.0, sizing={"budget_exhausted": True})])
    out = rt.targets(g, None)
    assert out["names"] == [] and out["skipped"][0]["ticker"] == "MSFT"


# ═══ the R:R leg (owner option (c)) ══════════════════════════════════════════

@pytest.mark.parametrize("rr, why", [
    ({"rr": 1.95, "state": "ok", "why": "ok"}, "entry R:R 1.9:1, below the 2:1 entry bar"),
    ({"rr": 1.999, "state": "ok", "why": "ok"}, "entry R:R 1.99:1, below the 2:1 entry bar"),
    ({"rr": -0.4, "state": "no_upside", "why": "no_upside"},
     "no upside to its base target at today's price"),
    ({"rr": None, "state": "unknown", "why": "missing_input"},
     "entry R:R couldn't be measured"),
    (None, "entry R:R couldn't be measured"),           # no entry_rr field at all
    ("garbage", "entry R:R couldn't be measured"),
    ({"rr": float("nan"), "state": "ok"}, "entry R:R couldn't be measured"),
    ({"rr": "2.5", "state": "ok"}, "entry R:R couldn't be measured"),
])
def test_a_sized_item_whose_rr_isnt_ok_at_the_bar_is_skipped(rr, why):
    it = _pick("CSGP", 70.0)
    if rr is None:
        it.pop("entry_rr")
    else:
        it["entry_rr"] = rr
    out = rt.targets(_grow([it]), None)
    assert out["names"] == [] and out["skipped"] == [
        {"ticker": "CSGP", "kind": "rr", "why": why}]


def test_exactly_the_bar_passes():
    rr = {"rr": C.RR_ENTRY_MIN, "state": "ok", "why": "ok"}
    out = rt.targets(_grow([_pick("CSGP", 70.0, rr=rr)]), None)
    assert out["names"] == ["CSGP (composite 70)"] and out["skipped"] == []


def test_the_size_reason_wins_over_the_rr_reason():
    it = _pick("CSGP", 70.0, sizing={"budget_exhausted": True},
               rr={"rr": 0.6, "state": "ok", "why": "ok"})
    assert rt.targets(_grow([it]), None)["skipped"][0]["why"] == (
        "today's new-position budget is used up")


# ═══ ordering, limit, skip, score text ═══════════════════════════════════════

def test_sized_targets_are_listed_and_the_rest_named():
    g = _grow([_pick("AAA", 71.2), _pick("CSGP", 65.0, sizing={"budget_exhausted": True}),
               _pick("BBB", 80.4)],
              [_add("MSFT", 68.0)])
    out = rt.targets(g, "CRWD")
    assert out["names"] == ["BBB (composite 80)", "AAA (composite 71)",
                            "MSFT (composite 68)"]
    assert out["text"] == ("Reallocate to: BBB (composite 80), AAA (composite 71), "
                           "MSFT (composite 68). Not listed: CSGP — today's new-position "
                           "budget is used up.")


def test_adds_only_fill_up_to_the_limit_and_the_limit_holds():
    picks = [_pick(t, 70.0 + i) for i, t in enumerate(("A", "B", "C", "D"))]
    out = rt.targets(_grow(picks, [_add("Z", 99.0)]), None)
    assert [n.split(" ")[0] for n in out["names"]] == ["D", "C", "B"]
    assert all(s["ticker"] != "Z" for s in out["skipped"])   # never considered
    out = rt.targets(_grow(picks[:1], [_add("Z", 99.0), _add("Y", 60.0)]), None)
    assert [n.split(" ")[0] for n in out["names"]] == ["Z", "A", "Y"]


def test_the_trimmed_name_and_duplicates_are_excluded():
    g = _grow([_pick("CRWD", 90.0), _pick("aaa", 70.0), _pick("AAA", 75.0)],
              [_add("crwd", 88.0)])
    out = rt.targets(g, "crwd")
    assert out["names"] == ["AAA (composite 70)"] and out["skipped"] == []


def test_an_item_without_a_score_or_ticker_is_not_a_candidate():
    g = _grow([_pick("AAA", None), _pick("", 80.0), {"x": 1}, "junk"],
              [_add("BBB", None), _add("CCC", float("nan"))])
    assert rt.targets(g, None) == _NO_CANDIDATE   # C3b-7: a dict grow says so, never None


def test_a_score_just_below_the_buy_line_never_prints_the_line():
    # 64.6 rounds to "65" (= COMPOSITE_BUY); the ScoreRound formatter keeps it below.
    out = rt.targets(_grow(adds=[_add("MSFT", 64.6)]), None)
    assert out["names"] == ["MSFT (composite 64.6)"]


@pytest.mark.parametrize("grow", [None, "x", 7, ["a"]])
def test_a_non_dict_grow_returns_none(grow):
    assert rt.targets(grow, "CRWD") is None


@pytest.mark.parametrize("grow", [{}, {"new_picks": None, "add_positions": "y"}, _grow()])
def test_no_candidates_in_a_dict_grow_states_the_decision(grow):
    out = rt.targets(grow, "CRWD")
    assert out == _NO_CANDIDATE
    _plain(out["text"])


def test_texts_are_plain_and_inputs_untouched():
    g = _grow([_pick("AAA", 70.0), _pick("CSGP", 65.0, rr={"rr": 0.6, "state": "ok"})])
    snap = copy.deepcopy(g)
    out = rt.targets(g, None)
    _plain(out["text"])
    assert g == snap


def test_never_raises_on_hostile_items():
    class Boom(dict):
        def get(self, *a, **k):
            raise RuntimeError("boom")
    assert rt.targets({"new_picks": [Boom()], "add_positions": []}, None) is None


# ═══ display only: the G-32 shadow population is unchanged ═══════════════════

def test_the_shadow_rows_are_identical_after_a_targets_call():
    g = _grow([_pick("AAA", 70.0), _pick("CSGP", 65.0, rr={"rr": 0.6, "state": "ok"})],
              [_add("MSFT", 68.0, sizing={"budget_exhausted": True})])
    before = g32_shadow.build_shadow_rows(copy.deepcopy(g), "2026-11-30", "app")
    rt.targets(g, "CRWD")
    assert g32_shadow.build_shadow_rows(g, "2026-11-30", "app") == before


# ═══ app.py wiring ═══════════════════════════════════════════════════════════

def test_the_home_pointer_calls_the_decision_and_escapes_it():
    i = APP.index('            if (_action.get("type") == "TRIM_TO_TARGET"\n'
                  '                    and _action.get("reason_key") == "weak_large"):')
    blk = APP[i:i + 1500]
    assert "realloc_targets.targets(" in blk
    assert "_db_grow" in blk and "_db_ticker" in blk
    assert 'st.session_state.get("_new_position_budget_cache")' in blk
    # C3b-7: None now means only an unreadable Grow dict or an error, and says so (no hedge)
    assert "No reallocation decision: today's 🏠 Grow Today couldn't be read." in blk
    assert "consider Watchlist or hold cash" not in APP
    assert "No composite-verified deployment options" not in APP
    assert "def _alt_targets(" not in APP                       # the old helper is gone
    # Reviewer FIX-FIRST (2026-11-30): `_act_text` also feeds the 📒 Log this trim form
    # (signal_context / notes -> the journal's signal_seen), so the pointer is appended
    # as PLAIN text and escaped once, where the card renders.
    assert '_act_text += " " + _rt["text"]' in blk
    assert "_safe_html(_rt[" not in blk
    assert "<span style='color:#f1f5f9'>{_safe_html(_act_text)}</span>" in APP
    assert "<span style='color:#f1f5f9'>{_act_text}</span>" not in APP


def test_realloc_targets_is_a_gate_file():
    import sys
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/realloc_targets.py" in p._GATE_FILES



# ═══ review round ═══════════════════════════════════════════════════════════

def test_the_pointer_text_is_never_html_escaped():
    g = _grow([_pick("CSGP", 65.0, sizing={"budget_exhausted": True}),
               _pick("NOUP", 70.0, rr={"rr": -1.0, "state": "no_upside"})])
    t = rt.targets(g, None)["text"]
    assert "today's" in t and "&#" not in t and "&amp;" not in t


def test_reasons_are_grouped_one_clause_each():
    g = _grow([_pick("A", 70.0, sizing={"budget_exhausted": True}),
               _pick("B", 71.0, rr={"rr": 0.6, "state": "ok"}),
               _pick("C", 72.0, sizing={"budget_exhausted": True})])
    out = rt.targets(g, None)
    assert out["text"] == ("No reallocation target today: A, C — today's new-position "
                           "budget is used up; B — entry R:R 0.6:1, below the 2:1 entry "
                           "bar. Hold the cash.")
    assert [s["ticker"] for s in out["skipped"]] == ["A", "B", "C"]


def test_every_no_target_text_ends_hold_the_cash_never_the_watchlist_either_or():
    g = _grow([_pick("A", 70.0, sizing={"budget_exhausted": True})])
    assert rt.targets(g, None)["text"].endswith(". Hold the cash.")
    g = _grow([_pick("B", 71.0, rr={"rr": 0.6, "state": "ok"})])
    t = rt.targets(g, None)["text"]
    assert t.endswith(". Hold the cash.") and "see 📋 Watchlist" not in t


@pytest.mark.parametrize("extra", [{"budget_capped": True, "budget_uncapped_shares": 20},
                                   {"budget_reserved": True}])
def test_a_partial_or_reserved_size_still_counts_as_sized(extra):
    out = rt.targets(_grow([_pick("AAA", 70.0, sizing=_sz(4, **extra))]), None)
    assert out["names"] == ["AAA (composite 70)"] and out["skipped"] == []


def test_the_pass_rule_is_the_shared_g32_predicate():
    from stock_analyzer import entry_rr
    for rr in (1.0, 1.99, 2.0, 2.01, 5.0):
        m = {"rr": rr, "state": "ok", "why": "ok"}
        named = bool(rt.targets(_grow([_pick("AAA", 70.0, rr=m)]), None)["names"])
        assert named is entry_rr.clears(m)


# ═══ C3b-7: the Watchlist lane's sized buys are targets too ══════════════════

def _lane_card(t, score=70.0, rr=2.4, shares=10, action="ENTER_NOW", sizing=None):
    c = {"ticker": t, "action": action, "score": score, "rr": rr, "emailed": False,
         # a real lane sizing carries its band (the lane card's one buy line needs it)
         "sizing": _sz(shares, entry_lo=99.0, entry_hi=101.0) if sizing is None else sizing}
    return c


def _with_lane(g, *cards):
    out = dict(g)
    out["watchlist_lane"] = {"state": "ok", "cards": list(cards)}
    return out


def test_a_sized_lane_card_is_a_target_named_with_its_label():
    g = _with_lane(_grow(), _lane_card("NVDA", 72.0, rr=2.4))
    out = rt.targets(g, "CRWD")
    assert out["names"] == ["NVDA (composite 72, 📋 Watchlist)"] and out["skipped"] == []
    assert out["text"] == "Reallocate to: NVDA (composite 72, 📋 Watchlist)."
    _plain(out["text"])


def test_grow_names_keep_their_plain_label_beside_a_lane_name():
    g = _with_lane(_grow([_pick("AAA", 80.0)]), _lane_card("NVDA", 72.0))
    out = rt.targets(g, None)
    assert out["names"] == ["AAA (composite 80)", "NVDA (composite 72, 📋 Watchlist)"]


def test_an_unsized_lane_card_is_skipped_with_the_budget_reason():
    g = _with_lane(_grow(), _lane_card("NVDA", sizing={"budget_exhausted": True}))
    out = rt.targets(g, None)
    assert out["names"] == [] and out["skipped"] == [
        {"ticker": "NVDA", "kind": "size", "why": "today's new-position budget is used up"}]
    assert out["text"] == ("No reallocation target today: NVDA — today's new-position budget "
                           "is used up. Hold the cash.")
    assert rt.targets(g, None, budget_cache={"state": "called"})["skipped"][0]["why"] == (
        "net capital is at or below zero")


@pytest.mark.parametrize("rr, why", [
    (None, "entry R:R couldn't be measured"),
    ("2.5", "entry R:R couldn't be measured"),
    (float("nan"), "entry R:R couldn't be measured"),
    (1.5, "entry R:R 1.5:1, below the 2:1 entry bar"),
])
def test_a_lane_card_whose_rr_is_missing_or_below_the_bar_is_skipped(rr, why):
    card = _lane_card("NVDA", rr=rr)
    if rr is None:
        card.pop("rr")
    out = rt.targets(_with_lane(_grow(), card), None)
    assert out["names"] == [] and out["skipped"] == [{"ticker": "NVDA", "kind": "rr", "why": why}]


def test_a_lane_card_at_exactly_the_bar_passes():
    out = rt.targets(_with_lane(_grow(), _lane_card("NVDA", rr=C.RR_ENTRY_MIN)), None)
    assert out["names"] == ["NVDA (composite 70, 📋 Watchlist)"]


def test_a_lane_ticker_equal_to_a_grow_pick_is_listed_once():
    g = _with_lane(_grow([_pick("NVDA", 80.0)]), _lane_card("NVDA", 72.0))
    out = rt.targets(g, None)
    assert out["names"] == ["NVDA (composite 80)"] and out["skipped"] == []
    g = _with_lane(_grow([_pick("NVDA", 80.0, sizing={"budget_exhausted": True})]),
                   _lane_card("NVDA", 72.0))
    out = rt.targets(g, None)
    assert [s["ticker"] for s in out["skipped"]] == ["NVDA"] and out["names"] == []


def test_skip_ticker_is_honoured_for_a_lane_card():
    out = rt.targets(_with_lane(_grow(), _lane_card("crwd")), "CRWD")
    assert out == _NO_CANDIDATE


def test_a_non_enter_now_lane_card_is_ignored():
    g = _with_lane(_grow(), _lane_card("A", action="NEAR_ENTRY"), _lane_card("B", action=None),
                   _lane_card("C", action="ENTRY_HELD"))
    assert rt.targets(g, None) == _NO_CANDIDATE


def test_lane_cards_are_capped_at_the_limit_with_the_grow_names():
    g = _with_lane(_grow([_pick("A", 70.0), _pick("B", 71.0)]),
                   _lane_card("L1", 90.0), _lane_card("L2", 95.0))
    out = rt.targets(g, None)
    assert [n.split(" ")[0] for n in out["names"]] == ["L1", "B", "A"]
    assert all(s["ticker"] != "L2" for s in out["skipped"])   # never considered past the limit


def test_lane_cards_never_mutate_the_input():
    g = _with_lane(_grow([_pick("AAA", 70.0)]), _lane_card("NVDA"))
    snap = copy.deepcopy(g)
    rt.targets(g, None)
    assert g == snap


@pytest.mark.parametrize("lane", [
    None, "x", 7, [], {}, {"cards": None}, {"cards": "y"}, {"cards": {"NVDA": 1}},
    {"cards": [None, "junk", 3, {"ticker": "", "action": "ENTER_NOW", "score": 70.0}]},
    {"state": "held", "cards": []},
])
def test_a_missing_or_malformed_lane_leaves_grow_only_output_byte_identical(lane):
    base = _grow([_pick("AAA", 71.2), _pick("CSGP", 65.0, sizing={"budget_exhausted": True})],
                 [_add("MSFT", 68.0)])
    with_lane = dict(base)
    with_lane["watchlist_lane"] = lane
    assert rt.targets(with_lane, "CRWD") == rt.targets(base, "CRWD")
    only_skips = _grow([_pick("CSGP", 65.0, sizing={"budget_exhausted": True})])
    w = dict(only_skips)
    w["watchlist_lane"] = lane
    assert rt.targets(w, None) == rt.targets(only_skips, None)


def test_a_hostile_lane_card_never_raises():
    class Boom(dict):
        def get(self, *a, **k):
            raise RuntimeError("boom")
    g = _grow([_pick("AAA", 70.0)])
    g["watchlist_lane"] = {"cards": [Boom()]}
    assert rt.targets(g, None) is None      # the exception path: no decision, never a raise


# ── C3b-7 Opus review: one lane reader (watchlist_lane_view.shown_buys) ─────────────────────────
from stock_analyzer import tone_freshness as _tf
from stock_analyzer import watchlist_lane_view as _wlv


def test_a_card_the_block_hides_is_never_named_or_counted():
    # a held lane, a closed lane and an unknown state show no card in the block
    for state in ("held", "closed", "bogus"):
        g = _grow()
        g["watchlist_lane"] = {"state": state, "cards": [_lane_card("NVDA", 72.0)]}
        assert _wlv.shown_buys(g) == {}
        out = rt.targets(g, "CRWD")
        assert all("NVDA" not in n for n in (out or {}).get("names", []))
        assert all(s["ticker"] != "NVDA" for s in (out or {}).get("skipped", []))
        assert _tf.lane_sized_count(g) == 0


def test_a_duplicate_ticker_lane_reads_unread_so_nothing_is_named():
    g = _with_lane(_grow(), _lane_card("NVDA", 72.0), _lane_card("NVDA", 71.0))
    assert _wlv.shown_buys(g) == {}
    out = rt.targets(g, "CRWD")
    assert all("NVDA" not in n for n in (out or {}).get("names", []))
    assert _tf.lane_sized_count(g) == 0


def test_shown_buys_matches_the_block_cards():
    g = _with_lane(_grow(), _lane_card("NVDA", 72.0, shares=10), _lane_card("AMD", 70.0, shares=0))
    shown = _wlv.shown_buys(g)
    assert set(shown) == {"NVDA", "AMD"}
    assert shown["NVDA"] == 10 and shown["AMD"] is None
    assert _tf.lane_sized_count(g) == 1


def test_shown_buys_never_raises():
    assert _wlv.shown_buys(None) == {}
    assert _wlv.shown_buys({"watchlist_lane": 7}) == {}
    assert _wlv.shown_buys({}) == {}


def test_the_trim_card_passes_none_for_an_offline_brief():
    import ast, pathlib
    src = pathlib.Path(__file__).resolve().parents[1].joinpath("app.py").read_text(encoding="utf-8")
    i = src.index("realloc_targets.targets(")
    assert "None if is_offline_brief(_daily_brief) else _db_grow" in src[i:i + 300]

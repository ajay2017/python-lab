"""A6 C1c (c:/tmp/a6_handoff/a6_planner_spec.md "C1c"; owner OQ2 2026-12-23): the producer
flags `stale_withhold` reads. A card that points at another card says so at build:

- `action["under_reduce"] = True` on every stop-only card whose text says "Today's Brief
  already says to reduce T" (the in-section `_under_reduce_tighten` source, and the four
  rebuild sites in brief_trim_merge / act_trim_fold that reuse its wording), so a changed
  book withholds it unless a full exit on its name still stands (C1b pass 2).
- `covers_book = True` on a card whose sale also settles a book-rule trim (weak_large /
  earnings / concentration / macro), so a changed book can't leave it standing as if the
  book rule were still covered (C1b `call_scope`).

Lead-written before the build (TDD)."""
import ast
from pathlib import Path

import pytest

import stock_analyzer.daily_briefing as db
from stock_analyzer import act_trim_fold as fold_mod
from stock_analyzer import brief_trim_merge as btm
from stock_analyzer import stale_withhold as sw
from stock_analyzer.constants import STOP_PROFIT_LOCK_TRIM_PCT, WEAK_LARGE_TRIM_TO_PCT

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
_UR_WHY = ("Gap 2.0% above stop; P&L +30.0%. Today's Brief already says to reduce AAA, so "
           "this only tightens the stop on the shares you keep.")


# ------------------------------------------------------------------ fixtures (merge side)

def _m_lock(n=25, stop=48.5):
    return {"priority": "medium", "icon": "📍", "ticker": "AAA", "headline": "gap 2.0% above stop",
            "action": {"type": "TRIM_AND_TIGHTEN", "trim_shares": n, "trim_dollars": n * 50.0,
                       "trim_pct": STOP_PROFIT_LOCK_TRIM_PCT, "new_stop": stop},
            "why": "Gap critical and P&L +30.0% above 25% — lock part of the gain.",
            "trigger": "Stop break = full exit next open.", "weight": 12.0,
            "lifecycle": "established",
            "_u6_tighten": {"new_stop": stop, "why": _UR_WHY}}


def _m_tighten(stop=48.5):
    return {"priority": "low", "icon": "📍", "ticker": "AAA", "headline": "gap 5.0% above stop",
            "action": {"type": "TIGHTEN_ONLY", "new_stop": stop},
            "why": "Gap 5.0% above stop; P&L +9.0%. Tighten stop to protect downside.",
            "trigger": "Stop break = full exit next open.", "weight": 12.0,
            "lifecycle": "established",
            "_u6_tighten": {"new_stop": stop, "why": _UR_WHY}}


def _m_weak(n=30, w=17.4, score=50.0):
    return {"priority": "medium", "icon": "🔍", "ticker": "AAA",
            "headline": f"large weak holding — {w:.1f}% weight, score {score:.0f}/100",
            "action": {"type": "TRIM_TO_TARGET", "trim_shares": n, "trim_dollars": n * 50.0,
                       "from_weight": w, "target_weight": WEAK_LARGE_TRIM_TO_PCT,
                       "reason_key": "weak_large"},
            "why": "Weight ... a large position with weak conviction.",
            "trigger": "Already flagged — act before close, don't wait.", "weight": w,
            "_u6_kind": "weak_large", "_u6_score": score}


def _m_earn_watch(w=9.0):
    t = "Beat → re-enter post-print if composite holds; Miss → the stop is fine."
    return {"priority": "medium", "icon": "📅", "ticker": "AAA",
            "headline": f"earnings in 3d, weight {w:.1f}%", "action": {"type": "WATCH"},
            "why": "Weight is at or under the line.", "trigger": "no pre-event action needed",
            "weight": w, "_u6_kind": "earnings", "_u6_trigger_trimmed": t,
            "_u6_trigger_trimmed_no_reentry": "Miss → the stop is fine."}


def _icon(out, icon):
    return next(i for i in out if i["icon"] == icon)


# ------------------------------------------------------------------ fixtures (fold side)

def _f_stop(lock, shares=25, new_stop=95.0):
    action = ({"type": "TRIM_AND_TIGHTEN", "trim_shares": shares,
               "trim_dollars": shares * 100.0, "trim_pct": STOP_PROFIT_LOCK_TRIM_PCT,
               "new_stop": new_stop}
              if lock else {"type": "TIGHTEN_ONLY", "new_stop": new_stop})
    return {"priority": "medium", "icon": "📍", "ticker": "AAA", "headline": "gap 2.0%",
            "action": action, "why": "original stop why", "trigger": "t", "weight": 14.0,
            "lifecycle": "winning", "_u6_tighten": {"new_stop": new_stop, "why": _UR_WHY},
            fold_mod.FOLD_KEY: "AAA", "_fold_gap": 2.0, "_fold_pnl": 30.0}


def _f_earn(shares, w=14.0, target=10.0):
    return {"priority": "medium", "icon": "📅", "ticker": "AAA", "headline": "earnings in 3d",
            "action": {"type": "TRIM_TO_TARGET", "trim_shares": shares,
                       "trim_dollars": shares * 100.0, "from_weight": w,
                       "target_weight": target, "reason_key": "earnings"},
            "why": "earnings why", "trigger": "t", "weight": w, "_u6_kind": "earnings",
            fold_mod.FOLD_KEY: "AAA", "_fold_label": "in 3d"}


def _f_weak(shares, w=14.0):
    return {"priority": "medium", "icon": "🔍", "ticker": "AAA", "headline": "large weak",
            "action": {"type": "TRIM_TO_TARGET", "trim_shares": shares,
                       "trim_dollars": shares * 100.0, "from_weight": w,
                       "target_weight": WEAK_LARGE_TRIM_TO_PCT, "reason_key": "weak_large"},
            "why": "weak why", "trigger": "t", "weight": w, "_u6_kind": "weak_large",
            "_u6_score": 40.0, fold_mod.FOLD_KEY: "AAA"}


def _f_floor(n=25):
    return {"reason_key": "deterioration_floor", "trim_shares": n, "trim_dollars": n * 100.0,
            "from_weight": 14.0, "target_weight": None, "_fold_dd": 12.0}


def _f_act(kind, n=None):
    d = {"ticker": "AAA", "kind": kind, "priority": "high", "directive": "D.", "why": "W.",
         "reason": "D. W."}
    if n is not None:
        d["trim_shares"] = n
    return d


# ------------------------------------------------------------------ 1. under_reduce source

def test_the_under_reduce_source_flags_its_action():
    action, why = db._under_reduce_tighten("AAA", 2.0, 30.0, 95.0)
    assert action == {"type": "TIGHTEN_ONLY", "new_stop": 95.0, "under_reduce": True}
    assert "already says to reduce AAA" in why


# ------------------------------------------------------------------ 2. brief_trim_merge

def test_merge_lock_loser_demoted_to_a_stop_only_card_is_flagged_under_reduce():
    out = btm.one_trim_per_name([_m_weak(n=40), _m_lock(n=25, stop=48.5)])
    lk = _icon(out, "📍")
    assert lk["action"] == {"type": "TIGHTEN_ONLY", "new_stop": 48.5, "under_reduce": True}
    assert lk["why"] == _UR_WHY


def test_merge_tighten_beside_a_winner_is_flagged_and_keeps_its_action_keys():
    t = _m_tighten()
    t["action"]["extra"] = "kept"
    out = btm.one_trim_per_name([_m_weak(n=30), t])
    got = _icon(out, "📍")
    assert got["action"] == {"type": "TIGHTEN_ONLY", "new_stop": 48.5, "extra": "kept",
                             "under_reduce": True}
    assert got["why"] == _UR_WHY
    assert "under_reduce" not in t["action"]                  # input never mutated


def test_merge_lock_winner_over_a_book_rule_loser_is_marked_covers_book():
    out = btm.one_trim_per_name([_m_weak(n=20), _m_lock(n=25)])
    win = _icon(out, "📍")
    assert win["action"]["type"] == "TRIM_AND_TIGHTEN"
    assert "This sale also covers" in win["why"]
    assert win.get("covers_book") is True
    assert sw.call_scope(win, "review") == sw.BOOK


def test_merge_book_winner_over_a_lock_loser_is_marked_covers_book():
    out = btm.one_trim_per_name([_m_weak(n=40), _m_lock(n=25)])
    win = _icon(out, "🔍")
    assert win.get("covers_book") is True


def test_merge_winner_with_no_sized_loser_gets_no_covers_book():
    # An unsized earnings WATCH beside the lock is reworded to covered_by (already BOOK in
    # C1a); the winner states no "also covers" sentence, so it claims no book trim.
    out = btm.one_trim_per_name([_m_lock(n=25), _m_earn_watch()])
    win = _icon(out, "📍")
    assert "also covers" not in win["why"]
    assert "covers_book" not in win
    assert sw.call_scope(win, "review") == sw.NAME


def test_merge_a_single_trim_is_left_untouched():
    lk = _m_lock()
    out = btm.one_trim_per_name([lk])
    assert "covers_book" not in out[0]
    assert out[0]["action"] == lk["action"]


# ------------------------------------------------------------------ 3. act_trim_fold

def test_fold_with_riders_keeps_its_three_part_return():
    res = fold_mod.fold_with_riders([_f_stop(True), _f_earn(30)], [_f_act("deterioration_trim")])
    assert isinstance(res, tuple) and len(res) == 3


def test_fold_full_is_fold_with_riders_plus_the_covers_set():
    items, act = [_f_stop(True), _f_earn(30)], [_f_act("deterioration_trim")]
    out, payloads, riders, covers = fold_mod.fold_full(items, act)
    assert (out, payloads, riders) == fold_mod.fold_with_riders(items, act)
    assert isinstance(covers, frozenset)


def test_fold_payload_case_with_a_book_rule_candidate_covers_book():
    _, payloads, _, covers = fold_mod.fold_full(
        [_f_stop(True, shares=25), _f_weak(40)], [_f_act("deterioration_trim")])
    assert "AAA" in payloads
    assert covers == frozenset({"AAA"})


def test_fold_payload_case_with_a_name_level_winner_still_covers_a_book_loser():
    # The profit-lock (name-level) sells the most; its why_tail says it also covers the
    # earnings trim, a book rule: the Act card claims a book trim.
    _, payloads, _, covers = fold_mod.fold_full(
        [_f_stop(True, shares=40), _f_earn(20)], [_f_act("deterioration_trim")])
    assert payloads["AAA"]["reason_key"] == "lock"
    assert "AAA" in covers


def test_fold_payload_none_case_act_card_beats_a_book_candidate_covers_book():
    # The Act card already sells at least the largest candidate: no payload, the earnings
    # card is dropped, and the Act card now stands for it.
    _, payloads, _, covers = fold_mod.fold_full(
        [_f_stop(False), _f_earn(20)], [_f_act("deterioration_trim", 30)])
    assert payloads == {}
    assert covers == frozenset({"AAA"})


@pytest.mark.parametrize("n_act", [None, 30])
def test_fold_name_level_candidates_only_never_cover_book(n_act):
    _, _, _, covers = fold_mod.fold_full(
        [_f_stop(True, shares=25)], [_f_act("deterioration_trim", n_act)],
        extra_candidates={"AAA": [_f_floor(25)]})
    assert covers == frozenset()


def test_fold_no_candidate_covers_nothing():
    _, payloads, _, covers = fold_mod.fold_full([_f_stop(False)], [_f_act("sell_signal")])
    assert payloads == {} and covers == frozenset()


def test_fold_a_fail_safe_subject_covers_nothing():
    # A stop card with no carrier leaves the subject as built (no fold), so nothing is covered.
    bad = _f_stop(True)
    del bad["_u6_tighten"]
    out, payloads, _, covers = fold_mod.fold_full([bad, _f_earn(30)], [_f_act("deterioration_trim")])
    assert payloads == {} and covers == frozenset()


def test_fold_no_act_card_covers_nothing():
    _, _, _, covers = fold_mod.fold_full([_f_stop(True), _f_earn(30)], [])
    assert covers == frozenset()


def test_fold_demoted_lock_card_is_flagged_under_reduce():
    out, _, _, _ = fold_mod.fold_full([_f_stop(True), _f_earn(30)], [_f_act("deterioration_trim")])
    st = _icon(out, "📍")
    assert st["action"] == {"type": "TIGHTEN_ONLY", "new_stop": 95.0, "under_reduce": True}
    assert st["why"] == _UR_WHY


def test_fold_tighten_only_card_is_flagged_and_input_not_mutated():
    src = _f_stop(False)
    out, _, _, _ = fold_mod.fold_full([src], [_f_act("sell_signal")])
    assert out[0]["action"] == {"type": "TIGHTEN_ONLY", "new_stop": 95.0, "under_reduce": True}
    assert src["action"] == {"type": "TIGHTEN_ONLY", "new_stop": 95.0}


def test_producer_and_consumer_agree_on_the_name_sized_reasons():
    # Review C1c NB1: fold_full's covers and call_scope's min_trim leg must mean the same
    # "book rule"; two copies that drift would make the producer and consumer disagree.
    assert set(fold_mod._NAME_SIZED_REASONS) == set(sw._NAME_SIZED_REASONS)


def test_apply_covers_book():
    card = _f_act("deterioration_trim", 30)
    assert fold_mod.apply_covers_book(card) is True
    assert card["covers_book"] is True
    assert sw.call_scope(card, "act") == sw.BOOK
    for bad in (None, "x", 3, []):
        assert fold_mod.apply_covers_book(bad) is False


# ------------------------------------------------------------------ 4. daily_briefing wiring

def _fn(tree, name):
    return next(n for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == name)


def test_daily_briefing_settles_the_fold_with_fold_full_and_applies_covers_book():
    tree = ast.parse((ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8"))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute)
             and isinstance(n.func.value, ast.Name) and n.func.value.id == "act_trim_fold"]
    names = [c.func.attr for c in calls]
    assert "fold_full" in names
    assert "fold_with_riders" not in names          # one settle call, the covers-aware one
    assert "apply_covers_book" in names
    # The covers are applied to the Act card found by act_item_for, like the payloads.
    cov = next(c for c in calls if c.func.attr == "apply_covers_book")
    inner = cov.args[0]
    assert (isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute)
            and inner.func.attr == "act_item_for")


def test_daily_briefing_fold_failure_covers_nothing():
    # On a fold exception every Review trim is kept as built; no Act card may claim cover.
    src = (ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    i = src.index("brief act-trim fold failed")
    window = src[i:i + 600]
    assert "_fold_covers = frozenset()" in window

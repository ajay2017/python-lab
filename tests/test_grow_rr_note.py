"""GrowRrUndisclosed option (b) + GrowClearedNoPicks (docs/plans/2026-11-30-fix-specs.md §8;
docs/bug-register.md). Batch 1e C1 (GrowRrNoteDisclaimer, owner Q7 2026-12-20): the card now
states the measured R:R as a number only (a caption, no comparison words, no disclaimer tail).

2026-11-30 (owner, CSGP): 🏠 Grow Today showed "Cleared all 5 portfolio checks — vetted
for entry" and "Go — All Signals Agree" on a pick 📈 Analysis rated R:R 0.6:1 ✗. G-32
(Grow Today R:R ≥ 2:1) is still in shadow, so Grow Today doesn't hold the pick; until it
does, each card says when its bundle-basis entry R:R (`entry_rr`, the G-32 shadow field)
is below the bar, has no upside, or couldn't be measured, and the header says R:R isn't
one of the five checks. Display only: nothing routes, sizes or records on it.

GrowClearedNoPicks (owner 2026-11-27): the "Cleared all 5 portfolio checks" line printed
on a bull day with no picks and no adds; it now needs at least one setup.
"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from stock_analyzer import constants as C
from stock_analyzer import g32_shadow
from stock_analyzer import entry_day_view as edv
from stock_analyzer import grow_rr_note as grn
from stock_analyzer import tone_freshness as tf

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
APP = (ROOT / "app.py").read_text(encoding="utf-8")

def _plain(text):
    assert "$" not in text and "**" not in text and "<" not in text and ">" not in text


# ═══ card_note ═══════════════════════════════════════════════════════════════

def test_csgp_0_6_is_a_caption_stating_the_ratio():
    n = grn.card_note({"rr": 0.6, "state": "ok", "why": "ok"})
    assert n == {"kind": "caption", "text": "Entry R:R 0.6:1."}
    _plain(n["text"])


def test_just_below_the_bar_never_prints_the_bar():
    n = grn.card_note({"rr": 1.999, "state": "ok", "why": "ok"})
    assert n["text"] == "Entry R:R 1.99:1." and "2.0:1" not in n["text"]


def test_a_card_note_carries_no_disclaimer_or_comparison_words():
    for m in ({"rr": 0.6, "state": "ok"}, {"rr": -1, "state": "no_upside"},
              {"rr": None, "state": "unknown", "why": "missing_input"}, None):
        text = grn.card_note(m)["text"]
        for gone in ("enforce", "still being measured", "bar", "Watchlist", "Analysis", "⚠️"):
            assert gone not in text, (m, gone)


@pytest.mark.parametrize("rr", [C.RR_ENTRY_MIN, 2.0001, 3.4, 10.0])
def test_at_or_above_the_bar_says_nothing(rr):
    assert grn.card_note({"rr": rr, "state": "ok", "why": "ok"}) is None


def test_no_upside_is_a_caption():
    n = grn.card_note({"rr": -0.3, "state": "no_upside", "why": "no_upside"})
    assert n == {"kind": "caption",
                 "text": "Entry R:R: no upside to the base target at today's price."}
    _plain(n["text"])


@pytest.mark.parametrize("m, why", [
    # Opus review: missing_input also covers a missing / non-positive price.
    ({"rr": None, "state": "unknown", "why": "missing_input"}, "a price, target or stop was missing"),
    ({"rr": None, "state": "unknown", "why": "stop_not_below_entry"},
     "the stop isn't below today's price"),
    ({"rr": None, "state": "unknown", "why": "no_bundle"}, "no price data for it"),
    ({"rr": None, "state": "unknown", "why": "something_new"}, "an input was missing"),
    ({"rr": None, "state": "unknown"}, "an input was missing"),
    ({"rr": float("nan"), "state": "ok", "why": "ok"}, "an input was missing"),
    ({"rr": "0.6", "state": "ok", "why": "ok"}, "an input was missing"),
    ({"rr": True, "state": "ok", "why": "ok"}, "an input was missing"),
    (None, "it wasn't measured for this card"),
    ("garbage", "it wasn't measured for this card"),
])
def test_unmeasured_is_a_caption_with_the_reason(m, why):
    n = grn.card_note(m)
    assert n == {"kind": "caption", "text": f"Entry R:R couldn't be measured ({why})."}
    _plain(n["text"])


def test_card_note_never_mutates_its_input():
    m = {"rr": 0.6, "state": "ok", "why": "ok"}
    snap = dict(m)
    grn.card_note(m)
    assert m == snap


# ═══ the header (round (b) C2: moved from tone_freshness.grow_header_view to
#     entry_day_view.day_state(...)["header"]; the items here carry a size, so the line is the
#     "vetted" one: the none-sized / partial wordings are tests/test_grow_unsized_c2.py) ═══

_CLEARED = "Cleared all 5 portfolio checks — vetted for entry."
_GONE_CLAUSE = "isn't one of these checks"   # batch 1e C1: the header carries no R:R clause


def _item(rr):
    return {"ticker": "X", "entry_rr": rr, "sizing": {"shares": 5}}


def _header(g, tone):
    return edv.day_state(g, tone=tone)["header"]


def test_cleared_line_needs_a_setup_on_a_bull_day():          # GrowClearedNoPicks
    for g in (None, {}, {"new_picks": [], "add_positions": []}):
        assert _header(g, "bull") is None


def test_cleared_line_with_clean_setups_has_no_suffix():
    ok = {"rr": 2.5, "state": "ok", "why": "ok"}
    assert _header({"new_picks": [_item(ok)], "add_positions": [_item(ok)]}, "bull") == _CLEARED


@pytest.mark.parametrize("bad", [{"rr": 0.6, "state": "ok"}, {"rr": -1, "state": "no_upside"},
                                 {"rr": None, "state": "unknown", "why": "missing_input"}])
def test_cleared_line_has_no_rr_clause_when_a_card_has_a_note(bad):
    ok = {"rr": 2.5, "state": "ok", "why": "ok"}
    for g in ({"new_picks": [_item(ok), _item(bad)]},
              {"new_picks": [_item(ok)], "add_positions": [_item(bad)]}):
        assert _header(g, "bull") == _CLEARED


@pytest.mark.parametrize("tone", ["flat", "bear", None])
def test_no_cleared_line_off_a_bull_day(tone):
    assert _header({"new_picks": [_item({"rr": 0.6, "state": "ok"})]}, tone) is None


def test_no_cleared_line_on_a_held_day():
    g = {"entry_hold": {"reason": "x"}, "new_picks": [_item({"rr": 0.6, "state": "ok"})]}
    assert _header(g, "bull") is None
    assert tf.grow_header_view(g, "bull")["held"] is True


def test_non_dict_items_count_but_carry_no_note():
    # a non-dict item is a setup (it counts) but carries no R:R note and no size
    h = _header({"new_picks": [1], "add_positions": []}, "bull")
    assert h == "Cleared all 5 portfolio checks, but none has a size today."
    assert _GONE_CLAUSE not in h and "R:R" not in h


# ═══ display only: the G-32 shadow population is unchanged ═══════════════════

def test_the_shadow_rows_are_identical_after_the_header_and_notes():
    g = {"new_picks": [{"ticker": "CSGP", "composite_score": 66.3,
                        "entry_rr": {"rr": 0.6, "state": "ok", "why": "ok"}}],
         "add_positions": [{"ticker": "MSFT", "score": 70.0,
                            "entry_rr": {"rr": None, "state": "unknown", "why": "no_bundle"}}]}
    before = g32_shadow.build_shadow_rows(copy.deepcopy(g), "2026-11-30", "app")
    tf.grow_header_view(g, "bull")
    edv.day_state(g, tone="bull")
    for it in g["new_picks"] + g["add_positions"]:
        grn.card_note(it["entry_rr"])
    assert g32_shadow.build_shadow_rows(g, "2026-11-30", "app") == before


# ═══ app.py wiring ═══════════════════════════════════════════════════════════

def _after(marker, n=900):
    i = APP.index(marker)
    return APP[i:i + n]


def test_the_pick_card_renders_the_note():
    blk = _after('_bud_note = _budget_view.card_note(_sz, "pick", called=_bud_called)')
    assert 'grow_rr_note.card_note(_gp.get("entry_rr"))' in blk
    assert "st.caption(" in blk


def test_the_add_card_renders_the_note():
    blk = _after('_bud_note = _budget_view.card_note(_sz, "add", called=_bud_called)')
    assert 'grow_rr_note.card_note(_ga.get("entry_rr"))' in blk
    assert "st.caption(" in blk


def test_the_header_renders_the_cleared_text_escaped():
    blk = _after("_g_view  = tone_freshness.grow_header_view(grow, tone)", 2500)
    assert '_safe_html(_g_header)' in blk and '_g_header = day["header"]' in blk
    assert 'if _g_header' in blk
    assert "Cleared all 5 portfolio checks — vetted for entry.</div>" not in blk


def test_grow_rr_note_is_a_gate_file():
    import sys
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/grow_rr_note.py" in p._GATE_FILES


def test_the_pass_rule_is_the_shared_g32_predicate():
    from stock_analyzer import entry_rr
    for rr in (0.6, 1.99, 2.0, 2.01, 7.0):
        m = {"rr": rr, "state": "ok", "why": "ok"}
        assert (grn.card_note(m) is None) is entry_rr.clears(m)

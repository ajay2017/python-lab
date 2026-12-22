"""Sell-check batch 3C, chunk C2b: the Home wiring of the concentration-only list
(docs/plans/sell-check-unread-3c.md, "C2b").

app.py is never imported: the wiring is pinned by AST / source, both ends of each hop
(producer publish on the memo-hit and miss paths, the memo bundle that carries it, the
Brief calls that consume it, the Tune-up caption, the Hard Cap card's unscored line).
The pure decision (`concentration_recs.tuneup_count_text`) and the coord_freshness
registration are tested for real. No network, no DB.
"""
from __future__ import annotations

import ast
import pathlib

import pytest

from stock_analyzer import concentration_recs as cr
from stock_analyzer import coord_freshness as cf
from tests._ast_cache import shared_tree, source_segment

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = (ROOT / "app.py").read_text(encoding="utf-8")
_KEY = "_concentration_recs_cache"


def _tree():
    return shared_tree(ROOT / "app.py")


def _calls(tree, callee):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and getattr(n.func, "id", getattr(n.func, "attr", None)) == callee]


def _kw(call):
    return {k.arg: k.value for k in call.keywords}


def _is_key_assign(node, key):
    return (isinstance(node, ast.Assign) and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Subscript)
            and isinstance(node.targets[0].slice, ast.Constant)
            and node.targets[0].slice.value == key)


# ═════════════════════ publish: both paths, from the right source ═══════════════════
def test_cache_is_published_on_both_the_hit_and_the_miss_path():
    pubs = [n for n in ast.walk(_tree()) if _is_key_assign(n, _KEY)]
    assert len(pubs) == 2, "one publish on the memo-hit path and one on the miss path"
    srcs = sorted(ast.unparse(p.value) for p in pubs)
    # both publish the local that was read from the bundle / the risk build, never a literal
    assert srcs == ["_concentration_recs", "_concentration_recs"]


def test_hit_path_restores_from_the_bundle_with_get_and_miss_reads_the_risk_build():
    assert '_concentration_recs = _b.get("_concentration_recs")' in _APP
    assert '_concentration_recs = _rb["concentration_recs"]' in _APP


def test_memo_bundle_carries_the_concentration_recs():
    hits = []
    for n in ast.walk(_tree()):
        if isinstance(n, ast.Dict):
            for k, v in zip(n.keys, n.values):
                if isinstance(k, ast.Constant) and k.value == "_concentration_recs":
                    hits.append(ast.unparse(v))
    assert hits == ["_concentration_recs"]
    # and it sits in the same bundle dict as the full list
    assert '"_risk_advisor_recs": _risk_advisor_recs,' in _APP


def test_hit_path_never_collapses_none_to_a_list():
    i = _APP.index('_concentration_recs = _b.get("_concentration_recs")')
    window = _APP[i:i + 400]
    assert " or []" not in window.split("\n")[0]


# ═════════════════════ both Brief calls pass the list; risk_recs is untouched ═══════
def test_both_brief_calls_pass_concentration_recs_and_keep_risk_recs():
    calls = _calls(_tree(), "build_daily_briefing")
    assert len(calls) == 2, "the stale-composite rebuild (hit) and the miss build"
    for c in calls:
        kw = _kw(c)
        assert "concentration_recs" in kw
        assert ast.unparse(kw["concentration_recs"]) == "_concentration_recs"
        assert ast.unparse(kw["risk_recs"]) == "_risk_advisor_recs"


# ═════════════════════ coord_freshness registration ═════════════════════════════════
def test_key_is_registered_home_decision_with_a_label():
    meta = cf.PORTFOLIO_DEPENDENT_KEYS[_KEY]
    assert meta["producer"] == "home"
    assert meta["tier"] == cf.TIER_DECISION
    assert meta["why"]
    assert cf._DIMENSION_LABELS[_KEY] == "concentration checks"


def test_key_reaches_signals_and_risk_analysis_banners():
    assert _KEY in cf.SURFACE_KEYS["aa"]
    assert _KEY in cf.SURFACE_KEYS["ra"]
    # Home's own stamp covers it (producer scoping), and nobody else claims it
    assert _KEY in cf.keys_for_producer("home")


def test_key_is_a_documented_sentinel_key():
    import importlib.util as ilu
    spec = ilu.spec_from_file_location("cap", ROOT / "scripts" / "check_antipatterns.py")
    mod = ilu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert _KEY in mod._SENTINEL_KEYS


# ═════════════════════ the Tune-up caption: shown whether or not there are cards ════
def _tuneup_if():
    for n in ast.walk(_tree()):
        if (isinstance(n, ast.If) and isinstance(n.test, ast.Name)
                and n.test.id == "_db_tuneup"):
            if "Portfolio Tune-up (" in ast.unparse(n):
                return n
    raise AssertionError("Portfolio Tune-up block not found")


def test_brief_note_is_read_once_with_get_so_an_old_memoized_brief_reads_none():
    assert '_db_tuneup_note = _daily_brief.get("tuneup_unchecked_note")' in _APP


def test_tuneup_caption_renders_the_note_outside_the_if_cards_block():
    tree = _tree()
    block = _tuneup_if()
    inside = {id(n) for n in ast.walk(block)}
    caps = [c for c in _calls(tree, "caption")
            if "_db_tuneup_note" in ast.unparse(c)]
    assert len(caps) == 1, "one caption renders the note"
    assert id(caps[0]) not in inside, (
        "the note must not sit inside `if _db_tuneup:`: it shows with zero Tune-up cards")
    # it follows the cards block, in the same not-offline branch
    assert caps[0].lineno > block.end_lineno


def test_note_caption_is_guarded_on_the_note_being_a_string():
    i = _APP.index("_db_tuneup_note")
    j = _APP.index("st.caption(", _APP.index("if isinstance(_db_tuneup_note, str)"))
    assert "_db_tuneup_note" in _APP[j:j + 200]


def test_zero_card_path_renders_the_tuneup_heading_above_the_note_caption():
    """TuneupNoteOrphaned: with no cards the note caption has no heading of its own and
    would read as part of the monitoring card above it."""
    tree = _tree()
    block = _tuneup_if()
    heads = [n for n in ast.walk(tree) if isinstance(n, ast.If)
             and "not _db_tuneup" in ast.unparse(n.test)
             and "🔧 Portfolio Tune-up (0)" in ast.unparse(n)]
    assert len(heads) == 1
    head = heads[0]
    test = ast.unparse(head.test)
    # guarded on there being no cards AND a non-empty string note
    assert "not _db_tuneup" in test and "isinstance(_db_tuneup_note, str)" in test
    assert test.endswith("_db_tuneup_note")
    # it sits after the cards block and BEFORE the note caption
    cap = [c for c in _calls(tree, "caption") if "_db_tuneup_note" in ast.unparse(c)][0]
    assert block.end_lineno < head.lineno <= head.end_lineno < cap.lineno
    # the heading markup is the cards path's (same container and title styling), static text
    cards_src = ast.unparse(block)
    for frag in ("background:#1e293b;border-left:4px solid #64748b;",
                 "🔧 Portfolio Tune-up ("):
        assert frag in cards_src and frag in ast.unparse(head)
    # A4 C1: the "standing quality - not time-sensitive" subtitle is gone from both headings
    for gone in ("standing quality", "not time-sensitive"):
        assert gone not in cards_src and gone not in ast.unparse(head)
    assert not any(isinstance(n, ast.JoinedStr) for n in ast.walk(head)), (
        "a static heading: nothing is interpolated into the HTML sink")


def test_no_heading_is_rendered_without_a_note_or_with_cards():
    src = _APP
    i = src.index("not _db_tuneup and isinstance(_db_tuneup_note, str) and _db_tuneup_note:")
    # exactly one zero-card heading site, and the cards path's own heading is unchanged
    assert src.count("🔧 Portfolio Tune-up (0)") == 1
    assert src.count('f"🔧 Portfolio Tune-up ({len(_db_tuneup)})</span>"') == 1
    assert i < src.index("if isinstance(_db_tuneup_note, str) and _db_tuneup_note:")


def test_empty_tuneup_with_a_note_renders_no_all_clear_line():
    """Today's empty Tune-up state renders nothing at all. The only count that could read
    as a clear is the Today's Actions chip ("0 Portfolio Tune-up"); with the note set it
    must say checks are off (pure decision in concentration_recs.tuneup_count_text)."""
    seg = source_segment(_APP, _tuneup_if())
    for bad in ("nothing to tune", "No Tune-up", "all clear", "All clear"):
        assert bad not in seg
    # Opus C2b review note 1: pin the chip-to-note wiring itself, so a chip that drops the
    # note (e.g. `tuneup_count_text(_tuneup_n, None)`) fails here.
    chip_calls = [c for c in ast.walk(_tree())
                  if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
                  and c.func.attr == "tuneup_count_text"]
    assert len(chip_calls) == 1
    assert [ast.unparse(a) for a in chip_calls[0].args] == ["_tuneup_n", "_db_tuneup_note"]


# ═════════════════════ the Hard Cap card's unscored line goes through escaping ══════
def _act_card_fn():
    return next(n for n in ast.walk(_tree())
                if isinstance(n, ast.FunctionDef) and n.name == "_render_act_card")


def test_hard_cap_card_renders_trim_unscored_note_through_safe_html():
    fn = _act_card_fn()
    seg = source_segment(_APP, fn)
    # read from the sector flag the card already resolves, not from a new lookup
    assert '_tu_note = _rebal_flag.get("trim_unscored_note")' in seg
    hits = [c for c in _calls(fn, "_safe_html") if ast.unparse(c) == "_safe_html(_tu_note)"]
    assert len(hits) == 1


def test_the_unscored_note_is_never_interpolated_unescaped():
    fn = _act_card_fn()
    seen = 0
    for c in ast.walk(fn):
        if isinstance(c, ast.FormattedValue):
            s = ast.unparse(c.value)
            if "_tu_note" in s or "trim_unscored_note" in s:
                seen += 1
                assert s == "_safe_html(_tu_note)", s
    assert seen == 1


# ═════════════════════ schema bump ══════════════════════════════════════════════════
def test_synth_schema_keeps_the_concentration_clause_under_was_51():
    # 57 -> 58 by R4 C8 (56 -> 57 by R4 C7 (55 -> 56 by R4 C3 (54 -> 55 by (1b) SellInputsNotice C3 (53 -> 54 by sell-check 3C C8 (52 -> 53 by sell-check 3C C5 (51 -> 52 by sell-check 3C C4b: the C2b clause now sits in the "was 51:" part.
    i = _APP.index("_SYNTH_SCHEMA_VER = ")
    line = _APP[i:_APP.index("\n", i)]
    assert line.startswith("_SYNTH_SCHEMA_VER = 73  # bumped: ")
    assert "concentration" in line.split("; was 50:")[0]
    assert "; was 51: the memo bundle carries _concentration_recs" in line
    assert "; was 50: Grow Today carries trend_held_pick_cards" in line


# ═════════════════════ the pure chip decision ═══════════════════════════════════════
def test_chip_text_unchanged_when_there_is_no_note():
    assert cr.tuneup_count_text(0, None) == "0 Portfolio Tune-up"
    assert cr.tuneup_count_text(3, None) == "3 Portfolio Tune-up"
    assert cr.tuneup_count_text(3, "") == "3 Portfolio Tune-up"   # empty note is no note


def test_chip_text_says_checks_are_off_when_a_note_is_set():
    for n in (0, 1, 4):
        t = cr.tuneup_count_text(n, "🔧 The beta ... are off")
        assert t == f"{n} Portfolio Tune-up (some checks off)"


def test_chip_text_ignores_a_non_string_note():
    assert cr.tuneup_count_text(0, 5) == "0 Portfolio Tune-up"
    assert cr.tuneup_count_text(2, None) == "2 Portfolio Tune-up"

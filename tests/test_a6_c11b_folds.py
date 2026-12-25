"""A6 C11b (lead, failing first; spec c:/tmp/a6_handoff/a6_c11_spec.md section 4 "Folds" and section 6 tests
25-30, with the ADVERSARIAL PASS N9 count): three small decisions that ride with the page-top banner.

  25 `stale_withhold.judge_overall(line, book, opinions_freshness)`: the Judge's overall line after a trade
  26 the 🧑‍⚖️ The Judge page states that line through the module (no raw `overall_line` in the posture box)
  27 "Refresh Signals to retry" is gone from app.py (it named a button Home draws, on a page that is not Home)
  28 `HOME_OFFLINE_TEXT` exact text; app.py builds `_OFFLINE_ACT_MSG` from it; five render sites (N9); the
     Summary strip's offline literal is deleted
  29 `stale_withhold.risk_sector_title(sector)`
  30 the 🔗 Risk Analysis sector Hard Cap card is withheld whole: `risk_sector_card` is read before the
     expander, the withheld label is "⚪ <title>", and The Problem / Root Cause sit under a `_ra_sec` test

Every test that needs the new functions fails (red) with a message while they do not exist; the app.py
wiring tests read source only and never import app.py. Tests marked "control" pass today."""
from __future__ import annotations

import ast
import re
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path

import pytest

from stock_analyzer import coord_freshness as cf
from stock_analyzer import stale_withhold as sw
from tests._ast_cache import shared_tree

_ROOT = Path(__file__).resolve().parent.parent
_APP = _ROOT / "app.py"

# the Judge's real overall lines (judgment_synthesis._build_overall_line)
_ALL_CLEAR = "No contradictions or protective overrides detected among today's 3 wired dimension(s)."
_VETO = "1 ticker(s) under a protective override: AAA."
_CONTRA = "2 same-dimension contradiction(s) detected — see decomposition below."
_LINES = (_ALL_CLEAR, _VETO, _CONTRA)

_CHANGED_TXT = sw.text("changed", noun="coherence")
_UNREAD_TXT = sw.text("unread", noun="coherence")
_ABSENT_TXT = sw.text("unread", noun="coherence", surface=None)
_NO_LINE = "No coherence decision: the Judge's line couldn't be built."


def _bk(state, touched=None, sold=None):
    return {"state": state, "touched": touched, "sold": sold, "built_at": "10:05"}


CUR = _bk(sw.CURRENT, frozenset(), frozenset())
OFF = _bk(sw.OFFLINE)
UNR = _bk(sw.UNREAD)
CHG_BOOKS = [_bk(sw.CHANGED, frozenset({"PAY"}), frozenset()), _bk(sw.CHANGED, frozenset(), frozenset()),
             _bk(sw.CHANGED, None, None)]


class _BoomMap(Mapping):
    def __getitem__(self, k):
        raise RuntimeError("boom")

    def __iter__(self):
        raise RuntimeError("boom")

    def __len__(self):
        raise RuntimeError("boom")


def _need(name):
    obj = getattr(sw, name, None)
    if obj is None:
        pytest.fail(f"stale_withhold.{name} does not exist yet (A6 C11b not built)")
    return obj


def _jo(line, book, fresh):
    return _need("judge_overall")(line, book, fresh)


# ═══ 25 judge_overall matrix ═════════════════════════════════════════════════════════════════════════════
def test_25_control_the_three_texts_are_the_one_wording_source():
    assert _CHANGED_TXT == ("No coherence decision: your holdings or sectors changed after 🏠 Home's last check. "
                            "🔄 Refresh from Home.")
    assert _UNREAD_TXT == "No coherence decision: 🏠 Home hasn't checked today's holdings yet. 🔄 Refresh from Home."
    assert _ABSENT_TXT.endswith("Open 🏠 Home.")


@pytest.mark.parametrize("line", _LINES)
@pytest.mark.parametrize("book", CHG_BOOKS, ids=["named", "empty", "none"])
@pytest.mark.parametrize("fresh", [cf.FRESH, cf.STALE, cf.ABSENT])
def test_25_a_changed_book_withholds_the_line(line, book, fresh):
    out = _jo(line, book, fresh)
    assert out == {"text": _CHANGED_TXT, "withheld": True}
    assert "No contradictions" not in out["text"] and "protective override" not in out["text"]


@pytest.mark.parametrize("line", _LINES)
@pytest.mark.parametrize("fresh", [cf.FRESH, cf.STALE])
def test_25_an_unread_book_withholds_the_line(line, fresh):
    out = _jo(line, UNR, fresh)
    assert out == {"text": _UNREAD_TXT, "withheld": True}


@pytest.mark.parametrize("line", _LINES)
@pytest.mark.parametrize("book", [CUR, OFF, None, "junk", {}], ids=["cur", "off", "none", "junk", "empty"])
def test_25_a_stale_opinion_list_reads_as_changed_on_any_other_book(line, book):
    assert _jo(line, book, cf.STALE) == {"text": _CHANGED_TXT, "withheld": True}


@pytest.mark.parametrize("line", _LINES)
@pytest.mark.parametrize("book", [CUR, OFF], ids=["cur", "off"])
def test_25_an_absent_opinion_list_names_the_no_button_remedy(line, book):
    out = _jo(line, book, cf.ABSENT)
    assert out == {"text": _ABSENT_TXT, "withheld": True}
    assert "Open 🏠 Home." in out["text"] and "Refresh from Home" not in out["text"]


@pytest.mark.parametrize("line", _LINES)
@pytest.mark.parametrize("book", [CUR, OFF, None, "junk", {}], ids=["cur", "off", "none", "junk", "empty"])
def test_25_a_fresh_list_on_a_current_offline_or_unknown_book_lets_the_line_stand(line, book):
    assert _jo(line, book, cf.FRESH) == {"text": line, "withheld": False}


@pytest.mark.parametrize("bad", [None, "", "   ", 5, [], {"x": 1}])
def test_25_a_missing_line_states_that_it_could_not_be_built(bad):
    out = _jo(bad, CUR, cf.FRESH)
    assert out["text"] == _NO_LINE
    assert isinstance(out["withheld"], bool)


def test_25_the_all_clear_phrase_never_survives_a_withheld_state():
    for book in CHG_BOOKS + [UNR]:
        for fresh in (cf.FRESH, cf.STALE, cf.ABSENT):
            assert "No contradictions" not in _jo(_ALL_CLEAR, book, fresh)["text"]
    for book in (CUR, OFF, None):
        for fresh in (cf.STALE, cf.ABSENT):
            assert "No contradictions" not in _jo(_ALL_CLEAR, book, fresh)["text"]


@pytest.mark.parametrize("junk", [None, "x", 5, [], object(), _BoomMap()])
def test_25_never_raises(junk):
    for args in ((junk, CUR, cf.FRESH), (_ALL_CLEAR, junk, cf.FRESH), (_ALL_CLEAR, CUR, junk)):
        out = _jo(*args)
        assert set(out) == {"text", "withheld"}
        assert isinstance(out["text"], str) and out["text"]
        assert isinstance(out["withheld"], bool)


# ═══ shared app.py readers ═══════════════════════════════════════════════════════════════════════════════
@lru_cache(maxsize=1)
def _src():
    return _APP.read_text(encoding="utf-8")


def _tree():
    return shared_tree(_APP)


@lru_cache(maxsize=1)
def _parents():
    m = {}
    for n in ast.walk(_tree()):
        for c in ast.iter_child_nodes(n):
            m[c] = n
    return m


def _page_block(label_fragment):
    hits = [n for n in ast.walk(_tree())
            if isinstance(n, ast.If) and isinstance(n.test, ast.Compare)
            and ast.unparse(n.test).startswith("page == ") and label_fragment in ast.unparse(n.test)]
    assert len(hits) == 1, f"{label_fragment}: {len(hits)} page blocks"
    return hits[0]


def _calls(nodes, dotted):
    return [n for n in nodes if isinstance(n, ast.Call) and ast.unparse(n.func) == dotted]


def _page_nodes(label_fragment):
    return [x for s in _page_block(label_fragment).body for x in ast.walk(s)]


# ═══ 26 the Judge page states the line through the module ════════════════════════════════════════════════
def test_26_the_judge_page_calls_judge_overall_once_with_the_opinion_list_freshness():
    nodes = _page_nodes("The Judge")
    calls = _calls(nodes, "stale_withhold.judge_overall")
    assert len(calls) == 1
    call = calls[0]
    assert len(call.args) == 3 and not call.keywords
    assert "overall_line" in ast.unparse(call.args[0])
    consts = {n.value for n in ast.walk(call.args[2]) if isinstance(n, ast.Constant)}
    assert "_judgment_opinions_today" in consts
    assert any(ast.unparse(c.func).endswith("classify") for c in ast.walk(call.args[2])
               if isinstance(c, ast.Call))


def test_26_the_posture_box_prints_the_module_text_escaped_not_the_raw_line():
    seg = ast.unparse(_page_block("The Judge"))
    assert "_safe_html(_jr_ov['text'])" in seg
    assert "{_jr['overall_line']}" not in seg and "_jr['overall_line']}" not in seg


def test_26_the_posture_box_is_amber_only_when_not_withheld_and_a_veto_exists():
    nodes = _page_nodes("The Judge")
    assigns = [n for n in nodes if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "_posture_bg" for t in n.targets)]
    assert assigns
    assert any("_jr_ov['withheld']" in ast.unparse(a) for a in assigns)


# ═══ 27 "Refresh Signals to retry" is gone ═══════════════════════════════════════════════════════════════
def test_27_no_page_tells_the_owner_to_refresh_signals_to_retry():
    assert _src().count("Refresh Signals to retry") == 0


# ═══ 28 HOME_OFFLINE_TEXT ════════════════════════════════════════════════════════════════════════════════
def test_28_home_offline_text_exact():
    expect = f"No decision today: {sw._WHY_OFFLINE}. 🔄 Refresh Signals retries the build."
    assert _need("HOME_OFFLINE_TEXT") == expect
    assert expect == ("No decision today: 🏠 Act Today couldn't be built, so today's sales couldn't be checked. "
                      "🔄 Refresh Signals retries the build.")


def test_28_home_offline_text_has_no_markup_digits_or_hedges():
    t = _need("HOME_OFFLINE_TEXT")
    for bad in ("$", "**", "<", ">", "may", "might", "out of date", "Refresh Signals to retry"):
        assert bad not in t, bad
    assert not re.search(r"\d", t)


def _offline_msg_assign():
    assigns = [n for n in ast.walk(_tree()) if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "_OFFLINE_ACT_MSG" for t in n.targets)]
    assert len(assigns) == 1
    return assigns[0]


def test_28_home_builds_its_offline_message_from_the_constant():
    assert ast.unparse(_offline_msg_assign().value) == "'⚠️ ' + stale_withhold.HOME_OFFLINE_TEXT"


def test_28_n9_five_render_sites_read_the_message_all_on_home():
    loads = [n for n in ast.walk(_tree()) if isinstance(n, ast.Name) and n.id == "_OFFLINE_ACT_MSG"
             and isinstance(n.ctx, ast.Load)]
    assert len(loads) == 5, [n.lineno for n in loads]
    home = _page_block("🏠 Home")
    inside = {id(n) for s in home.body for n in ast.walk(s)}
    assert all(id(n) in inside for n in loads)


def test_28_the_summary_strip_has_no_offline_literal_of_its_own():
    ifs = [n for n in ast.walk(_tree()) if isinstance(n, ast.If) and ast.unparse(n.test) == "_sm_brief_offline"]
    assert ifs == []
    assert "Today's Brief couldn't be built this run" not in _src()


def test_28_the_summary_strip_states_the_read_line_or_the_offline_text():
    summary = ast.unparse(_page_block("🧾 Summary"))
    assert "st.warning(_sm_act['line'] or stale_withhold.text('offline'))" in summary


# ═══ 29 risk_sector_title ════════════════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("sector, title", [
    ("Technology", "Technology sector cap"),
    ("  Energy ", "Energy sector cap"),
    ("Health Care", "Health Care sector cap"),
    (None, "Sector cap"),
    ("", "Sector cap"),
    ("   ", "Sector cap"),
])
def test_29_risk_sector_title(sector, title):
    assert _need("risk_sector_title")(sector) == title


@pytest.mark.parametrize("junk", [5, [], object(), _BoomMap()])
def test_29_risk_sector_title_never_raises(junk):
    out = _need("risk_sector_title")(junk)
    assert isinstance(out, str) and out.endswith("ector cap")


def test_29_control_risk_sector_card_pins_are_untouched():
    # the C8b pins (tests/test_a6_c8b_edge_risk_summary.py) read this card's text; C11b must not move them
    out = sw.risk_sector_card({"view": None, "why": "stale", "book": _bk(sw.CHANGED, frozenset({"PAY"})),
                               "partial": None}, "Technology")
    assert out["withheld"] is True
    assert out["text"] == sw.text("changed", noun="Technology trim")


# ═══ 30 the Risk Analysis sector card is withheld whole ══════════════════════════════════════════════════
def _ra_loop():
    loops = [n for n in ast.walk(_tree()) if isinstance(n, ast.For) and ast.unparse(n.target) == "(_rec_i, _rec)"
             and ast.unparse(n.iter) == "enumerate(_sorted_recs)"]
    assert len(loops) == 1
    return loops[0]


def _action_expander(loop):
    hits = [n for n in loop.body if isinstance(n, ast.With)
            and any(isinstance(i.context_expr, ast.Call) and ast.unparse(i.context_expr.func) == "st.expander"
                    and "{_pri}" in ast.unparse(i.context_expr) for i in n.items)]
    assert len(hits) == 1
    return hits[0]


def test_30_risk_sector_card_is_read_before_the_action_card_expander():
    loop = _ra_loop()
    expander = _action_expander(loop)
    calls = _calls(list(ast.walk(loop)), "stale_withhold.risk_sector_card")
    assert len(calls) == 1
    assert calls[0].lineno < expander.lineno, "the card's decision is read after its expander already opened"


def test_30_a_withheld_sector_card_gets_the_title_helper_and_a_grey_label():
    loop = _ra_loop()
    expander = _action_expander(loop)
    label = ast.unparse(expander.items[0].context_expr)
    assert "⚪" in label and "risk_sector_title" in label
    assert _calls(list(ast.walk(loop)), "stale_withhold.risk_sector_title")


def _enclosing_ifs(node, loop):
    out, p = [], _parents().get(node)
    while p is not None and p is not loop:
        if isinstance(p, ast.If):
            out.append(ast.unparse(p.test))
        p = _parents().get(p)
    return out


def _markdown_with(loop, fragment):
    hits = [n for n in ast.walk(loop) if isinstance(n, ast.Call) and ast.unparse(n.func) == "st.markdown"
            and fragment in ast.unparse(n)]
    assert hits, fragment
    return hits


def test_30_the_problem_banner_is_skipped_under_a_test_reading_ra_sec():
    loop = _ra_loop()
    for call in _markdown_with(loop, "The Problem"):
        assert any("_ra_sec" in t for t in _enclosing_ifs(call, loop)), \
            "The Problem prints even when the sector card is withheld"


def test_30_root_cause_is_skipped_under_a_test_reading_ra_sec():
    loop = _ra_loop()
    for call in _markdown_with(loop, "**Root Cause**"):
        assert any("_ra_sec" in t for t in _enclosing_ifs(call, loop)), \
            "Root Cause prints even when the sector card is withheld"

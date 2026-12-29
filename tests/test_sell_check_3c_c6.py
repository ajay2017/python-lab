"""Sell-check batch 3C, chunk C6 (spec docs/plans/sell-check-unread-3c.md; owner U7).

SnapshotUnchecked: the AI snapshot (prompt, card, hash) lists the sell checks that
couldn't run today instead of reading "No trades today" as an all-clear.
SignalsClearOnUnchecked: the 📡 Signals green "well-balanced" headline steps down to
amber when the Brief lists such a check (only when the Brief is built).

app.py is never imported: its wiring is pinned by AST / source. No network, no DB.
"""
from __future__ import annotations

import ast
import pathlib

import pytest

from stock_analyzer import sell_check_notice as scn
from stock_analyzer import signals_headline as sh
from stock_analyzer import snapshot_context as sc
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = ROOT / "app.py"

_RO = {"text": "De-risk check couldn't run: VIX couldn't be read.",
       "short": "de-risk check couldn't run"}
_BRIEF_RO = {"risk_off_unchecked": _RO}
_BRIEF_DEPTH = {"deterioration_basis": "depth_only"}
_BRIEF_BOTH = {"risk_off_unchecked": _RO, "deterioration_basis": "depth_only"}


def _fmt(a):
    return ("c", "ACT", "Trim 5 shares")


def _view(active=(), aware=(), state=None):
    return {"state": state or ("act" if active else "clear"),
            "active": list(active), "aware": list(aware),
            "resolved": [], "n_active": len(active)}


def _unesc(html):
    return html.replace("&#x27;", "'").replace("&#39;", "'")


# ══════════════════════ snapshot: prompt / card / hash ═══════════════════════════════
def test_prompt_lists_the_items_under_the_spec_head():
    its = scn.items(_BRIEF_BOTH)
    lines = sc.brief_calls_lines(_view(), _BRIEF_BOTH, _fmt, unchecked=its)
    head = ("Sell checks that couldn't run today (say this in the narrative; "
            "today is not an all-clear):")
    assert head in lines
    i = lines.index(head)
    assert lines[i + 1] == "- " + its[0]["text"]
    assert lines[i + 2] == "- " + its[1]["text"]
    assert lines[i + 3] == "Monitoring / Awareness:"
    assert lines[:2] == [sc.HEADER, "Act Today:"]


def test_prompt_is_unchanged_without_items():
    base = sc.brief_calls_lines(_view(), {}, _fmt)
    assert sc.brief_calls_lines(_view(), {}, _fmt, unchecked=None) == base
    assert sc.brief_calls_lines(_view(), {}, _fmt, unchecked=[]) == base
    assert all("couldn't run" not in x for x in base)


def test_card_says_not_an_all_clear_and_lists_the_items_on_an_empty_act_day():
    its = scn.items(_BRIEF_RO)
    v = sc.brief_calls_view(_view(), {}, _fmt)
    html = _unesc(sc.section_html(v, unchecked=its))
    assert ("No trades today per the Brief, but this is not an all-clear: "
            "some sell checks couldn't run (listed below).") in html
    assert sc.NO_TRADES + "<" not in html          # the plain empty text is gone
    assert "<strong>Checks that couldn't run</strong>" in html
    assert "<li>" + _RO["text"] in html
    # the block follows Act Today and precedes Monitoring
    assert (html.index("Act Today") < html.index("Checks that couldn't run")
            < html.index("Monitoring / Awareness"))


def test_card_lists_the_items_even_when_act_has_a_call():
    v = sc.brief_calls_view(_view(active=[{"ticker": "A", "directive": "d"}]), {}, _fmt)
    html = _unesc(sc.section_html(v, unchecked=scn.items(_BRIEF_DEPTH)))
    assert "Checks that couldn't run" in html
    assert "not an all-clear" not in html          # Act Today has a real call
    assert "<strong>A</strong>" in html


def test_card_is_byte_identical_without_items():
    v = sc.brief_calls_view(_view(), {}, _fmt)
    base = sc.section_html(v)
    assert sc.section_html(v, unchecked=None) == base == sc.section_html(v, unchecked=[])
    assert sc.NO_TRADES in _unesc(base)


def test_card_escapes_item_text_at_the_sink():
    its = [{"kind": "x", "short": "s", "text": "<img src=x onerror=1> costs $5 [a](b)"}]
    html = sc.section_html(sc.brief_calls_view(_view(), {}, _fmt), unchecked=its)
    assert "<img" not in html and "$" not in html and "[a]" not in html
    assert "&lt;img" in html


def test_offline_view_never_shows_the_items_or_an_all_clear():
    v = sc.brief_calls_view(_view(state="offline"), {}, _fmt)
    its = scn.items(_BRIEF_RO)
    assert sc.section_html(v, unchecked=its) == sc.section_html(v)
    assert sc.calls_hash(v, unchecked=its) == sc.calls_hash(v)
    lines = sc.brief_calls_lines(_view(state="offline"), {}, _fmt, unchecked=its)
    assert lines == [sc.HEADER, "Today's Brief could not be built this run — "
                                "no app decisions are available."]


def test_hash_changes_with_the_items_and_is_unchanged_without():
    v = sc.brief_calls_view(_view(), {}, _fmt)
    plain = sc.calls_hash(v)
    assert sc.calls_hash(v, unchecked=None) == plain == sc.calls_hash(v, unchecked=[])
    ro = sc.calls_hash(v, unchecked=scn.items(_BRIEF_RO))
    depth = sc.calls_hash(v, unchecked=scn.items(_BRIEF_DEPTH))
    both = sc.calls_hash(v, unchecked=scn.items(_BRIEF_BOTH))
    assert len({plain, ro, depth, both}) == 4
    assert sc.calls_hash(v, unchecked=scn.items(_BRIEF_RO)) == ro     # stable


def test_a_none_items_input_is_no_items_never_a_crash_or_a_clear():
    # items(None) is None when there is no Brief; the consumers treat it as "nothing
    # extra" (the offline view, which an unreadable Brief produces, carries the wording).
    assert scn.items(None) is None
    v = sc.brief_calls_view(_view(), {}, _fmt)
    assert sc.section_html(v, unchecked=scn.items(None)) == sc.section_html(v)
    assert sc.calls_hash(v, unchecked=scn.items(None)) == sc.calls_hash(v)
    assert isinstance(sc.brief_calls_lines(_view(), {}, _fmt, unchecked=object()), list)


def test_old_signature_calls_still_work():
    v = sc.brief_calls_view(_view(), {}, _fmt)
    assert isinstance(sc.brief_calls_lines(_view(), {}, _fmt), list)
    assert isinstance(sc.calls_hash(v), str) and isinstance(sc.section_html(v), str)


# ══════════════════════ Signals headline ═════════════════════════════════════════════
def _clear_head():
    return sh.decide([], [], False, brief_state="ok")


def test_signals_green_clear_steps_down_only_when_ok_and_items():
    head = _clear_head()
    assert head["kind"] == "clear" and head["text"] == sh.CLEAR_TEXT
    one = scn.signals_head(head, scn.items(_BRIEF_RO), "ok")
    assert one["kind"] == "unchecked"
    assert one["text"] == ("⚠️ No signal-driven actions, but this is not an all-clear: "
                           "today's Brief says the de-risk check couldn't run (see 🏠 Home).")
    two = scn.signals_head(head, scn.items(_BRIEF_BOTH), "ok")
    assert two["text"] == ("⚠️ No signal-driven actions, but this is not an all-clear: "
                           "today's Brief says 2 sell checks couldn't fully run (see 🏠 Home).")
    # no items / None items / not-ok brief state -> the same head object
    assert scn.signals_head(head, [], "ok") is head
    assert scn.signals_head(head, scn.items(None), "ok") is head
    for st_ in ("offline", "not_built"):
        assert scn.signals_head(head, scn.items(_BRIEF_RO), st_) is head


def test_signals_warning_count_clear_also_steps_down():
    head = sh.decide([], [{"level": "warning"}], False, brief_state="ok")
    assert head["kind"] == "clear" and "warning" in head["text"]
    assert scn.signals_head(head, scn.items(_BRIEF_RO), "ok")["kind"] == "unchecked"


def test_signals_act_attention_offline_are_unchanged():
    its = scn.items(_BRIEF_BOTH)
    act = sh.decide([], [{"ticker": "AAA", "breached": True}], False, brief_state="ok",
                    active_breach={"AAA"})
    att = sh.decide([], [{"level": "danger"}], False, brief_state="ok")
    off = sh.decide([], [], True, brief_state="ok")
    for head, state in ((act, "ok"), (att, "ok"), (off, "offline"), (off, "ok")):
        assert scn.signals_head(head, its, state) is head
    assert act["kind"] == "act" and att["kind"] == "attention" and off["kind"] == "offline"


# ══════════════════════ app.py wiring (AST / source) ═════════════════════════════════
def _tree():
    return shared_tree(_APP)


def _calls(tree, dotted):
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and ast.unparse(n.func) == dotted:
            out.append(n)
    return out


def test_signals_page_wraps_the_head_with_signals_head_and_items():
    calls = _calls(_tree(), "sell_check_notice.signals_head")
    assert len(calls) == 1
    args = [ast.unparse(a) for a in calls[0].args]
    # the items are read once into `_sa_sc_items` (shared with the no-alerts line)
    assert args == ["_sa_head", "_sa_sc_items", "_sa_bstate"]
    assigns = [n for n in ast.walk(_tree()) if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "_sa_sc_items" for t in n.targets)
               and isinstance(n.value, ast.Call)]
    assert [ast.unparse(a.value) for a in assigns] == ["sell_check_notice.items(_sa_brief)"]
    src = _APP.read_text(encoding="utf-8")
    seg = src[src.index("    with _sa_tab1:"):src.index("    with _sa_tab2:")]
    # after the Act Today sell fold, before the render; the Brief read keeps the sentinel
    assert (seg.index('_sa_head = _sa_mention["head"]')
            < seg.index("sell_check_notice.signals_head(")
            < seg.index('if _sa_head["kind"] == "act":'))
    assert '_sa_brief  = _get_or_offline(_sa_bundle, "_daily_brief")' in seg


def test_signals_page_renders_unchecked_with_st_warning():
    hit = [n for n in ast.walk(_tree()) if isinstance(n, ast.If)
           and "'unchecked'" in ast.unparse(n.test) and "_sa_head" in ast.unparse(n.test)
           and ast.unparse(n.body[0]).startswith("st.warning(")]
    assert len(hit) == 1
    # kind "unchecked" is never rendered with st.success
    for n in ast.walk(_tree()):
        if (isinstance(n, ast.If) and "'clear'" in ast.unparse(n.test)
                and "_sa_head" in ast.unparse(n.test)):
            assert "unchecked" not in ast.unparse(n.test)


def test_snapshot_callers_pass_the_items():
    tree = _tree()
    for dotted in ("_snap_ctx.brief_calls_lines", "_snap_ctx.calls_hash",
                   "_snap_ctx.section_html"):
        calls = _calls(tree, dotted)
        assert len(calls) == 1, dotted
        kw = {k.arg: ast.unparse(k.value) for k in calls[0].keywords}
        assert kw.get("unchecked") == "_snap_unchecked", dotted
    assigns = [n for n in ast.walk(tree) if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "_snap_unchecked"
                       for t in n.targets)]
    assert len(assigns) == 1
    _v = assigns[0].value
    assert ast.unparse(_v.func) == "sell_check_notice.items"
    assert [ast.unparse(a) for a in _v.args] == ["_daily_brief"]
    # S1 (WithheldCompositeSellUnchecked): the snapshot leaves out K7 names that own an Act call
    assert [k.arg for k in _v.keywords] == ["owned"]


def test_snapshot_context_module_stays_pure():
    src = (ROOT / "stock_analyzer" / "snapshot_context.py").read_text(encoding="utf-8")
    assert "import streamlit" not in src
    # R4 C3 added act_name_collapse to the same import line: pin the module, not the line.
    _imp = [ln for ln in src.splitlines() if ln.startswith("from stock_analyzer import ")]
    assert any("sell_check_notice" in [n.strip() for n in ln.split("import", 1)[1].split(",")]
               for ln in _imp)


# ══════════ Signals "no active alerts" line (sibling folded into C6) ═════════════════
_GREEN = ("success", "✅ No active alerts — portfolio is within normal parameters.")
_INFO = ("info", "ℹ️ No active alerts on this page — today's Act Today call still has a "
                 "sell (see 🏠 Home).")
_NEUTRAL = ("No active alerts from today's signals; see the amber line above for the "
            "sell checks that couldn't run.")


_SELF = ("No active alerts from today's signals, but this is not an all-clear: "
         "today's Brief says the de-risk check couldn't run (see 🏠 Home).")


def test_unchecked_head_keeps_the_pointer_to_the_amber_line():
    out = scn.no_alerts_note(_GREEN, scn.items(_BRIEF_RO), "unchecked")
    assert out == {"text": _NEUTRAL, "tone": "neutral"}
    assert "normal parameters" not in out["text"]
    assert scn.no_alerts_note(_GREEN, scn.items(_BRIEF_BOTH), "unchecked") ==         {"text": _NEUTRAL, "tone": "neutral"}


def test_other_head_kinds_get_a_self_contained_line_with_no_pointer():
    # decide() returns kind "none" on a no-alerts day with a sized add: nothing amber is
    # drawn above, so the note must say the checks itself.
    head = sh.decide([{"type": "add", "sized": True}], [], False, brief_state="ok")
    assert head["kind"] == "none"
    its = scn.items(_BRIEF_RO)
    for kind in (head["kind"], "clear", "offline", "", None, 5, ["unchecked"]):
        out = scn.no_alerts_note(_GREEN, its, kind)
        assert out == {"text": _SELF, "tone": "neutral"}, kind
        assert "above" not in out["text"] and "normal parameters" not in out["text"]
        assert its[0]["short"] in out["text"]
    depth = scn.no_alerts_note(_GREEN, scn.items(_BRIEF_DEPTH), "none")
    assert depth["text"].endswith(
        "today's Brief says the exit check couldn't fully run (see 🏠 Home).")


def test_two_items_use_the_n_form_the_headline_uses():
    its = scn.items(_BRIEF_BOTH)
    out = scn.no_alerts_note(_GREEN, its, "none")
    assert out == {"text": ("No active alerts from today's signals, but this is not an "
                            "all-clear: today's Brief says 2 sell checks couldn't fully "
                            "run (see 🏠 Home)."), "tone": "neutral"}
    # one wording source: the headline's tail is the same phrase
    tail = out["text"].split("today's Brief says ", 1)[1]
    assert scn.signals_head(_clear_head(), its, "ok")["text"].endswith(tail)
    one = scn.items(_BRIEF_RO)
    tail1 = scn.no_alerts_note(_GREEN, one, "none")["text"].split("today's Brief says ", 1)[1]
    assert scn.signals_head(_clear_head(), one, "ok")["text"].endswith(tail1)


def test_no_alerts_note_is_the_base_unchanged_without_usable_items():
    green = {"text": _GREEN[1], "tone": "success"}
    for kind in ("unchecked", "none", None):
        for its in (None, [], (), "junk", [{"text": 1}], [None], scn.items(None), 5):
            assert scn.no_alerts_note(_GREEN, its, kind) == green, (kind, its)
    # an Act Today sell line is already not green and names the sell: it stays as is
    info = {"text": _INFO[1], "tone": "info"}
    for kind in ("unchecked", "none", None):
        assert scn.no_alerts_note(_INFO, scn.items(_BRIEF_RO), kind) == info
        assert scn.no_alerts_note(_INFO, None, kind) == info


def test_no_alerts_note_never_raises_on_a_bad_base():
    assert scn.no_alerts_note("plain", None, None) == {"text": "plain", "tone": "success"}
    assert scn.no_alerts_note(None, scn.items(_BRIEF_RO), "none") == {
        "text": "", "tone": "success"}
    assert scn.no_alerts_note(("success",), None, None)["tone"] == "success"


def test_no_alerts_branch_goes_through_no_alerts_note_and_never_green_for_neutral():
    src = _APP.read_text(encoding="utf-8")
    seg = src[src.index("    with _sa_tab1:"):src.index("    with _sa_tab2:")]
    at = seg.index("elif not alert_list:")
    branch = seg[at:at + 900]
    tree = shared_tree(_APP)
    na = _calls(tree, "sell_check_notice.no_alerts_note")
    sh_calls = _calls(tree, "sell_check_notice.signals_head")
    assert len(na) == 1 and len(sh_calls) == 1
    assert [ast.unparse(a) for a in na[0].args] == [
        "(_sa_na_kind, _sa_na_text)", "_sa_sc_items", "_sa_head['kind']"]
    # the head kind is read AFTER signals_head has (possibly) stepped it down
    assert na[0].lineno > sh_calls[0].lineno
    assert '(st.success if _sa_na["tone"] == "success" else st.info)(_sa_na["text"])' in branch
    # the base kind is no longer rendered directly (that path ignored the items)
    assert '(st.info if _sa_na_kind == "info" else st.success)' not in seg
    # st.success is reachable here only under the "success" tone
    ifexps = [n for n in ast.walk(shared_tree(_APP))
              if isinstance(n, ast.IfExp) and "_sa_na" in ast.unparse(n)]
    assert len(ifexps) == 1
    n = ifexps[0]
    assert ast.unparse(n.test) == "_sa_na['tone'] == 'success'"
    assert ast.unparse(n.body) == "st.success"
    assert ast.unparse(n.orelse) == "st.info"


def test_headline_and_note_share_one_items_local():
    src = _APP.read_text(encoding="utf-8")
    seg = src[src.index("    with _sa_tab1:"):src.index("    with _sa_tab2:")]
    assert seg.count("sell_check_notice.items(_sa_brief)") == 1          # one read, two uses
    assert "_sa_sc_items = sell_check_notice.items(_sa_brief)" in seg
    assert "sell_check_notice.signals_head(_sa_head, _sa_sc_items, _sa_bstate)" in seg
    # the offline path keeps a None default (never a fabricated clear)
    assert seg.index("_sa_sc_items = None") < seg.index("if _sa_offline:")

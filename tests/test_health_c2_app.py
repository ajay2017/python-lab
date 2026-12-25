"""AST pins on app.py for HealthOtherDimensionCopy C2 (docs/plans/health-decision-lines.md): the
🏆 Health page states the app's decision on each improvement line instead of advice.

No test imports app.py, so every end of the wiring is pinned from the parsed tree
(`tests._ast_cache.shared_tree`, read-only):

* `health_decisions.build` and `_verified_act_today_read` are each called ONCE in the Health block, and
  `build` reads the SAME frame (`_ph_pdf`) `compute_health_score` gets;
* every name the C2 call uses is defined at module level BEFORE the Health block runs;
* the Home publish of `_corr_add_blocks_cache` carries `corr_coverage=_corr_cov`;
* the count-aware heading, the "No decision" box, the destination map, the decision-above-facts order,
  the one stale Refresh button, the dimension notes (constants, not literals);
* the User Guide moves Health to the decision list;
* no coaching phrase remains.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

APP_PY = Path(__file__).resolve().parent.parent / "app.py"

_HEADING_TWO = "#### The app's decisions on your two lowest-scoring dimensions"
_HEADING_ONE = "#### The app's decisions on your lowest-scoring dimension"
_NO_DECISION_BOX = "No decision: no dimension could be scored."


def _tree():
    return shared_tree(APP_PY)


def _is_health_page_test(test) -> bool:
    return (isinstance(test, ast.Compare) and isinstance(test.left, ast.Name)
            and test.left.id == "page" and len(test.ops) == 1 and isinstance(test.ops[0], ast.Eq)
            and isinstance(test.comparators[0], ast.Constant)
            and test.comparators[0].value == "🏆 Health")


def _health_block() -> ast.Module:
    """The BODY of `elif page == "🏆 Health":` only (the `orelse` of that If holds every later page,
    so walking the If itself would count other pages' calls). Returned as a throwaway Module whose
    `lineno` is the If's, so the shared tree is never touched."""
    hits = [n for n in ast.walk(_tree()) if isinstance(n, ast.If) and _is_health_page_test(n.test)]
    hits = [n for n in hits
            if any(isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
                   and c.func.id == "compute_health_score" for s in n.body for c in ast.walk(s))]
    assert len(hits) == 1, "expected exactly one `page == \"🏆 Health\"` block with the score call"
    mod = ast.Module(body=hits[0].body, type_ignores=[])
    mod.lineno = hits[0].lineno
    return mod


def _calls(root, *, name=None, attr=None, owner=None):
    out = []
    for n in ast.walk(root):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if name is not None and isinstance(f, ast.Name) and f.id == name:
            out.append(n)
        elif (attr is not None and isinstance(f, ast.Attribute) and f.attr == attr
              and (owner is None or (isinstance(f.value, ast.Name) and f.value.id == owner))):
            out.append(n)
    return out


def _strings(root) -> list[str]:
    """Every str constant under `root`, including the literal parts of f-strings."""
    return [n.value for n in ast.walk(root) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def _kw(call, name):
    for k in call.keywords:
        if k.arg == name:
            return k.value
    return None


# ── the call, once, over the same frame ──────────────────────────────────────────────────────

def test_build_and_verified_read_are_each_called_once_in_the_health_block():
    blk = _health_block()
    assert len(_calls(blk, attr="build", owner="health_decisions")) == 1
    assert len(_calls(blk, name="_verified_act_today_read")) == 1


def test_build_gets_the_frame_compute_health_score_gets():
    blk = _health_block()
    (build,) = _calls(blk, attr="build", owner="health_decisions")
    (score,) = _calls(blk, name="compute_health_score")
    for call, kwarg in ((build, "port_df"), (score, "port_df")):
        v = _kw(call, kwarg)
        assert isinstance(v, ast.Name) and v.id == "_ph_pdf", f"{kwarg}= must be the page's `_ph_pdf`"


def test_build_is_given_the_verified_read_and_the_raw_recs():
    blk = _health_block()
    (build,) = _calls(blk, attr="build", owner="health_decisions")
    assert {k.arg for k in build.keywords} == {
        "recs", "beta_decision", "group_read", "add_view", "budget", "today", "read", "port_df",
        "allocs"}   # C5c-3: the strict allocations, so the group room is guarded like the 🕸 tab's
    assert isinstance(_kw(build, "read"), ast.Name) and _kw(build, "read").id == "_ph_read"
    assert isinstance(_kw(build, "recs"), ast.Name) and _kw(build, "recs").id == "_ph_recs"
    # the recs are the raw, unstripped Home cache, read through get_or_offline (None = offline)
    assigns = [n for n in ast.walk(blk) if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "_ph_recs" for t in n.targets)]
    assert len(assigns) == 1
    call = assigns[0].value
    assert isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "_get_or_offline"
    assert [a.value for a in call.args[1:]] == ["_risk_advisor_recs_cache"]


def test_every_name_the_call_uses_is_defined_before_the_health_block_runs():
    tree = _tree()
    blk = _health_block()
    defs = {}                     # module-level function defs and imported names -> lineno
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defs.setdefault(n.name, n.lineno)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                defs.setdefault((a.asname or a.name).split(".")[0], n.lineno)
    for name in ("_ra_beta_decision", "_verified_act_today_read", "_render_stale_refresh",
                 "_coord_epoch", "_today_et", "_get_or_offline", "tuneup_decision",
                 "group_cap_surfaces", "cluster_watch", "_safe_html"):
        assert name in defs, f"{name} is not defined at module level in app.py"
        assert defs[name] < blk.lineno, f"{name} is defined after the Health block"
    # health_decisions is imported inside the block, before the build call
    imports = [n for n in ast.walk(blk) if isinstance(n, ast.ImportFrom)
               and n.module == "stock_analyzer" and any(a.name == "health_decisions" for a in n.names)]
    assert len(imports) == 1
    (build,) = _calls(blk, attr="build", owner="health_decisions")
    assert imports[0].lineno < build.lineno


def test_stale_refresh_is_drawn_for_a_withheld_improvement():
    blk = _health_block()
    refreshes = _calls(blk, name="_render_stale_refresh")
    assert len(refreshes) == 1
    assert [a.value for a in refreshes[0].args] == ["ph_imp"]
    # drawn only under a test on the improvements' `refresh` flag
    ifs = [n for n in ast.walk(blk) if isinstance(n, ast.If)
           and any(c is refreshes[0] for c in ast.walk(n))]
    assert any("refresh" in _strings(i.test) for i in ifs), "the Refresh call must be gated on `refresh`"


# ── the Home publish ─────────────────────────────────────────────────────────────────────────

def test_home_publish_of_the_add_blocks_carries_the_correlation_coverage():
    calls = _calls(_tree(), attr="add_blocks_cache_entry", owner="cluster_watch")
    assert len(calls) == 1, "exactly one publisher of _corr_add_blocks_cache"
    v = _kw(calls[0], "corr_coverage")
    assert isinstance(v, ast.Name) and v.id == "_corr_cov", (
        "the publish must pass corr_coverage=_corr_cov, the SAME object Grow Today gets")


# ── page items ───────────────────────────────────────────────────────────────────────────────

def test_heading_is_count_aware_and_the_old_one_is_gone():
    blk = _health_block()
    s = _strings(blk)
    assert _HEADING_TWO in s and _HEADING_ONE in s
    assert not any("Priority improvements" in x for x in _strings(_tree()))
    # the singular heading is chosen on len(improvements) == 1
    ifs = [n for n in ast.walk(blk) if isinstance(n, ast.If) and isinstance(n.test, ast.Compare)
           and isinstance(n.test.left, ast.Call) and isinstance(n.test.left.func, ast.Name)
           and n.test.left.func.id == "len" and isinstance(n.test.left.args[0], ast.Name)
           and n.test.left.args[0].id == "_ph_improv"
           and isinstance(n.test.comparators[0], ast.Constant) and n.test.comparators[0].value == 1]
    assert len(ifs) == 1
    assert [c.value.args[0].value for c in ifs[0].body if isinstance(c, ast.Expr)] == [_HEADING_ONE]
    assert [c.value.args[0].value for c in ifs[0].orelse if isinstance(c, ast.Expr)] == [_HEADING_TWO]


def test_the_unreachable_success_box_states_no_decision():
    blk = _health_block()
    boxes = [c for c in ast.walk(blk) if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
             and c.func.attr in ("success", "info", "warning", "error") and c.args
             and isinstance(c.args[0], ast.Constant) and c.args[0].value == _NO_DECISION_BOX]
    assert len(boxes) == 1
    assert boxes[0].func.attr != "success", "no decision never reads as a green success"
    assert not any("No major structural concerns" in x for x in _strings(blk))


def test_destination_map_points_at_the_page_that_owns_the_call():
    blk = _health_block()
    maps = [n.value for n in ast.walk(blk) if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "_ph_dest_page" for t in n.targets)]
    assert len(maps) == 1 and isinstance(maps[0], ast.Dict)
    got = {k.value: v.value for k, v in zip(maps[0].keys, maps[0].values)}
    assert got == {
        "concentration": "🥧 Portfolio Overview",
        "sector_balance": "📡 Signals & Advice",
        "diversification": "🔗 Risk Analysis",
        "factor_exposure": "🔗 Risk Analysis",
        "signal_integrity": "🏠 Home",
    }


def test_the_decision_line_sits_above_the_fact_box_and_is_escaped():
    blk = _health_block()
    cards = [c for c in _calls(blk, attr="markdown", owner="st")
             if c.args and isinstance(c.args[0], ast.JoinedStr)
             and any("_ph_specific_html" in ast.dump(v) for v in c.args[0].values
                     if isinstance(v, ast.FormattedValue))]
    assert len(cards) == 1
    vals = [v for v in cards[0].args[0].values if isinstance(v, ast.FormattedValue)]
    dumps = [ast.dump(v.value) for v in vals]
    i_action = next(i for i, d in enumerate(dumps) if "'action'" in d)
    i_fact = next(i for i, d in enumerate(dumps) if "_ph_specific_html" in d)
    assert i_action < i_fact, "the decision line must come before the fact box"
    call = vals[i_action].value
    assert isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "_safe_html", (
        "the action is escaped at the HTML sink with _safe_html")


def _dim_notes(blk) -> dict:
    d = [n.value for n in ast.walk(blk) if isinstance(n, ast.Assign)
         and any(isinstance(t, ast.Name) and t.id == "_ph_dim_notes" for t in n.targets)]
    assert len(d) == 1 and isinstance(d[0], ast.Dict)
    return {k.value: v for k, v in zip(d[0].keys, d[0].values)}


def _names(node) -> set:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def test_dimension_notes_take_their_numbers_from_constants():
    notes = _dim_notes(_health_block())
    fact = notes["factor_exposure"]
    assert {"PORTFOLIO_BETA_CEILING", "FRAGILITY_PULLBACK_PCT"} <= _names(fact)
    text = "".join(_strings(fact))
    assert "2-3x" not in text and "-10%" not in text
    assert "the app's only beta sale is 🏠 Act Today's risk-off trim" in text
    sig = notes["signal_integrity"]
    assert "COMPOSITE_BUY" in _names(sig)
    stext = "".join(_strings(sig))
    assert "65" not in stext and "erodes" not in stext
    conc = notes["concentration"]
    assert {"SECTOR_ELEVATED", "SINGLE_NAME_CEILING", "SECTOR_CEILING"} <= _names(conc)
    ctext = "".join(_strings(conc))
    assert not re.search(r"\b(10|15|25|35)%", ctext), "a concentration level is printed from its constant"


def test_gauge_note_a_does_not_coach():
    blk = _health_block()
    notes = [n.value for n in ast.walk(blk) if isinstance(n, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == "_ph_gauge_notes" for t in n.targets)]
    assert len(notes) == 1
    got = {k.value: v.value for k, v in zip(notes[0].keys, notes[0].values)}
    assert got["A"] == "Excellent construction. The grade itself sells or holds nothing."


# ── the User Guide ───────────────────────────────────────────────────────────────────────────

def test_guide_moves_health_to_the_decision_list():
    hits = [s for s in _strings(_tree()) if "A page that shows only figures (" in s]
    assert len(hits) == 1
    s = hits[0]
    figures = s.split("A page that shows only figures (", 1)[1].split(")", 1)[0]
    assert "🏆 Health" not in figures and "🧩 Intelligence" in figures
    decisions = s.split("Since 2026-12-25 each page that states a decision", 1)[1].split(") opens with", 1)[0]
    assert "🏆 Health" in decisions


def test_guide_health_entries_describe_the_decision_lines():
    s = _strings(_tree())
    bullets = [x for x in s if "- **🏆 Health** — construction health score" in x]
    assert len(bullets) == 1
    bullet = next(line for line in bullets[0].split("\n") if line.startswith("- **🏆 Health**"))
    assert "The app's decisions on your two lowest-scoring dimensions" in bullet
    assert "Awareness only" not in bullet
    exp = [x for x in s if "**Health gives you a single A–F construction grade**" in x]
    assert len(exp) == 1
    assert "**The app's decisions on your two lowest-scoring dimensions**" in exp[0]
    assert "composite ≥ 65" not in exp[0]
    assert "Awareness only" not in exp[0]


# ── no coaching left ─────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("phrase", [
    "maintain this discipline",
    "Priority improvements",
    "erodes long-run returns",
    "Keep monitoring as positions and regime evolve",
    "review the exit advisor",
])
def test_no_coaching_phrase_remains(phrase):
    assert not any(phrase in x for x in _strings(_tree())), phrase

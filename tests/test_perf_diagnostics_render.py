"""AST pins for the 📊 Diagnostics render (PerfWindowCollapse): bar colours come
from the Category compute_attribution assigned (no threshold comparison in
app.py), the call passes `left_out=`, and the vlines use the governed band."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

_TREE = shared_tree(Path(__file__).parent.parent / "app.py")


def _named_assign(name: str) -> list[ast.Assign]:
    return [n for n in ast.walk(_TREE) if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)]


def test_bar_colours_are_keyed_on_category_not_a_threshold():
    assigns = _named_assign("_bar_clrs")
    diag = [a for a in assigns if "_asc" in ast.unparse(a.value)]
    assert len(diag) == 1
    src = ast.unparse(diag[0].value)
    assert "Category" in src and "_CAT_CLRS" in src
    assert not any(isinstance(n, ast.Compare) for n in ast.walk(diag[0].value))
    cat = _named_assign("_CAT_CLRS")
    assert len(cat) == 1
    d = cat[0].value
    assert isinstance(d, ast.Dict)
    mapping = {k.value: v.value for k, v in zip(d.keys, d.values)}
    assert mapping == {
        "Alpha Generator": "#00C851", "Sector Rider": "#ffbb33",
        "Sector Not Compared": "#60a5fa",
        "Alpha Destroyer": "#ff4444", "In Line": "#888888",
    }


def test_no_v_comparison_against_the_band_remains():
    for n in ast.walk(_TREE):
        if isinstance(n, ast.Compare) and isinstance(n.left, ast.Name) and n.left.id == "v":
            assert "PERF_ALPHA_BAND_PCT" not in ast.unparse(n)


def test_compute_attribution_call_passes_left_out_list():
    calls = [n for n in ast.walk(_TREE) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Name) and n.func.id == "compute_attribution"]
    assert len(calls) == 1
    kw = {k.arg: ast.unparse(k.value) for k in calls[0].keywords}
    assert kw.get("left_out") == "_attr_left_out"


def test_vlines_use_the_governed_band():
    xs = []
    for n in ast.walk(_TREE):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr == "add_vline"
                and isinstance(n.func.value, ast.Name) and n.func.value.id == "_attr_fig"):
            for k in n.keywords:
                if k.arg == "x":
                    xs.append(ast.unparse(k.value))
    assert "PERF_ALPHA_BAND_PCT" in xs and "-PERF_ALPHA_BAND_PCT" in xs


def test_skill_ratio_count_is_not_rebuilt_from_the_truncated_percent():
    assigns = _named_assign("_n_beating")
    assert len(assigns) == 1
    assert "Alpha vs SPY (%)" in ast.unparse(assigns[0].value)
    src = ast.unparse(_TREE)
    assert "int(_skill_pct / 100 * _n_total)" not in src
    assert "{_n_beating}/{_n_total} positions beating SPY" in src


def test_left_out_tail_names_what_the_waterfall_covers():
    strings = {n.value for n in ast.walk(_TREE)
               if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    assert any("the P&L waterfall further down includes every position." in s
               for s in strings)


# ── PerfDiagSellZoneEitherOr C1: both ends of the decision wiring ───────────

def _calls_to(name: str, attr: bool = False) -> list[ast.Call]:
    out = []
    for n in ast.walk(_TREE):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if attr and isinstance(f, ast.Attribute) and f.attr == name:
            out.append(n)
        elif not attr and isinstance(f, ast.Name) and f.id == name:
            out.append(n)
    return out


def test_diagnostics_builds_the_decisions_map_from_the_verified_act_today_read():
    reads = [a for a in _named_assign("_pd_read")]
    assert len(reads) == 1
    assert ast.unparse(reads[0].value) == "_verified_act_today_read()"
    relay = [c for c in _calls_to("decide", attr=True)
             if isinstance(c.func.value, ast.Name) and c.func.value.id == "held_sell_relay"]
    assert len(relay) == 1
    c = relay[0]
    assert ast.unparse(c.args[0]) == "_pd_read"
    kw = {k.arg: ast.unparse(k.value) for k in c.keywords}
    assert kw == {"breached": "_pd_br", "breach_caption": "_pd_cap", "breach_timing": "_pd_bt"}


def test_build_perf_recommendations_receives_the_decisions_map():
    calls = _calls_to("build_perf_recommendations")
    assert len(calls) == 1
    kw = {k.arg: ast.unparse(k.value) for k in calls[0].keywords}
    assert kw.get("decisions") == "_pd_decisions"
    maps = [n for n in ast.walk(_TREE) if isinstance(n, ast.Subscript)
            and isinstance(n.value, ast.Name) and n.value.id == "_pd_decisions"
            and isinstance(n.ctx, ast.Store)]
    assert len(maps) == 1


def test_diagnostics_offers_the_refresh_only_when_a_card_asks_for_it():
    ifs = [n for n in ast.walk(_TREE) if isinstance(n, ast.If)
           and "_render_stale_refresh" in ast.unparse(n)
           and "pa_perfdiag" in ast.unparse(n)]
    assert ifs, "the pa_perfdiag refresh call is gone"
    assert any("refresh" in ast.unparse(i.test) and "_perf_recs" in ast.unparse(i.test)
               for i in ifs)


def test_diagnostics_card_labels_are_measurements_and_the_decision_comes_first():
    src = (Path(__file__).parent.parent / "app.py").read_text(encoding="utf-8")
    a = src.index("# ── Position Diagnostics cards")
    b = src.index("Performance Diagnostics unavailable", a)
    seg = src[a:b]
    for gone in ("The Problem", "Thesis Status", "Expected Outcome", "Why this matters",
                 "Opportunity Cost"):
        assert gone not in seg, gone
    assert seg.index("Today's decision") < seg.index("vs S&P 500, {_safe_html(_perf_period)}")
    assert "destroying alpha" not in src[src.index("### 📊 Performance Diagnostics"):a]


def test_breach_caption_and_timing_share_one_clock_and_the_timing_reaches_the_relay():
    relay = [c for c in _calls_to("decide", attr=True)
             if isinstance(c.func.value, ast.Name) and c.func.value.id == "held_sell_relay"]
    assert len(relay) == 1
    kw = {k.arg: ast.unparse(k.value) for k in relay[0].keywords}
    assert kw.get("breach_timing") == "_pd_bt"
    caps = [c for c in _calls_to("held_exit_stop_caption", attr=True)
            if any(isinstance(n, ast.Name) and n.id == "_pd_row" for n in ast.walk(c))]
    assert len(caps) == 1 and ast.unparse(caps[0].args[2]) == "_pd_clock"
    timings = [c for c in _calls_to("decide_for_row", attr=True)
               if any(isinstance(n, ast.Name) and n.id == "_pd_row" for n in ast.walk(c))]
    assert len(timings) == 1 and ast.unparse(timings[0].args[1]) == "_pd_clock"
    nows = _named_assign("_pd_clock")
    assert len(nows) == 1 and ast.unparse(nows[0].value) == "_now_et()"


def test_expander_title_uses_the_decision_label_and_expansion_comes_from_the_card():
    exps = [c for c in _calls_to("expander", attr=True)
            if c.args and "decision_label" in ast.unparse(c.args[0])]
    assert len(exps) == 1
    kw = {k.arg: ast.unparse(k.value) for k in exps[0].keywords}
    assert "expanded" in kw and "_prec.get('expanded')" in kw["expanded"]
    assert "'title'" in ast.unparse(exps[0].args[0])

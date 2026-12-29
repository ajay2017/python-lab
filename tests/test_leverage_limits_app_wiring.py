"""AST / source wiring tests on app.py for LeverageLimits B-core pass 2
(docs/plans/leverage-limits-b-core-spec.md section D).

No test imports app.py, so the render-side wiring of the leverage limit is pinned here by
reading its source: the Home caption masks its room figure, both `buy_decision.research_view`
calls pass today's ET date, the Risk Analysis banner takes its tone from
`leverage_decision_text.holds_buys` (and no longer carries the old "Margin amplifies" line),
and no token of the retired stopgap survives anywhere in app.py, comments included.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
APP_PY = ROOT / "app.py"


def _calls(attr_owner: str, attr: str):
    """Every `<attr_owner>.<attr>(...)` call in app.py."""
    out = []
    for node in ast.walk(shared_tree(APP_PY)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == attr
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == attr_owner):
            out.append(node)
    return out


def _kw(call: ast.Call, name: str):
    return next((k for k in call.keywords if k.arg == name), None)


def test_every_decision_text_call_passes_a_mask_keyword():
    calls = _calls("leverage_decision_text", "decision_text")
    # + 💰 Account by LeverageReadoutStaleCashMix (adversarial 6: one voice, the same relay)
    assert len(calls) == 4, "Home caption + Risk Analysis banner + Summary Book Safety (U2) + Account"
    for c in calls:
        assert _kw(c, "mask") is not None


def test_home_caption_mask_reads_the_privacy_toggle():
    # the same session key and default as every other masked figure ("Hide values")
    src = APP_PY.read_text(encoding="utf-8")
    assert 'mask=bool(st.session_state.get("_privacy", True))' in src


def test_both_research_view_calls_pass_today():
    # Batch 1b C3b: 🏠 Research reaches research_view through `_relay_buy_view` ->
    # `buy_call_relay.compose`; app.py keeps 📈 Analysis's direct call.
    calls = _calls("buy_decision", "research_view")
    assert len(calls) == 1, "📈 Analysis (🏠 Research goes through buy_call_relay.compose)"
    for c in calls:
        kw = _kw(c, "today")
        assert kw is not None
        assert isinstance(kw.value, ast.Call) and getattr(kw.value.func, "id", None) == "_today_et"
    # Research's `today`: the relay passes `_today_et()` to compose (and, C4c, its one `_rb_now` clock
    # as `now_et`), compose passes both on
    relay = next(n for n in ast.walk(shared_tree(APP_PY))
                 if isinstance(n, ast.FunctionDef) and n.name == "_relay_buy_view")
    comp = next(n for n in ast.walk(relay) if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute) and n.func.attr == "compose")
    kw = _kw(comp, "today")
    assert kw is not None and ast.unparse(kw.value) == "_today_et()"
    mod = (APP_PY.parent / "stock_analyzer" / "buy_call_relay.py").read_text(encoding="utf-8")
    i = mod.index("buy_decision.research_view(")
    assert "today=today, now_et=now_et)" in mod[i:mod.index("return {", i)]


def test_risk_analysis_banner_tone_comes_from_holds_buys():
    calls = _calls("leverage_decision_text", "holds_buys")
    assert len(calls) == 1
    src = APP_PY.read_text(encoding="utf-8")
    assert ("Margin amplifies a drawdown against the capital you "
            "actually own") not in src
    assert "Margin amplifies" not in src
    # LeverageReadoutStaleCashMix: the ratio prints through leverage_limits.shown_text (never :.2f,
    # which can print a figure on the wrong side of the limit)
    assert "× leverage**)" in src and "shown_text(_lv_ratio, _lev_c.get('leverage_max'))}× leverage**" in src
    assert ":.2f}× leverage**" not in src


def test_app_py_carries_no_stopgap_token_at_all():
    src = APP_PY.read_text(encoding="utf-8")
    for needle in ("leverage" + "_stopgap", "NEW_BUY_LEVERAGE" + "_STOPGAP_X"):
        assert needle not in src

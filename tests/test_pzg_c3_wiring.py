"""PickZoneGuardEmailOnly C3 (owner 2026-12-28, option E): 🏠 Grow Today's New Positions card
states the pick's ONE dated order line (`pick_order`, the same line the email prints) and the
Home Watchlist lane's size line is dated too.

app.py is never imported by tests, so this pins the wiring by AST / source grep:
* the card calls `pick_order.order_text(pick_order.order_line(<sizing>, mode=pick_order.MORNING),
  day=_today_et(), money=_m_dol, approx="≈")`: "≈" because two "~" pair as strikethrough in
  Streamlit markdown (docs/queue.md #31), `_m_dol` so Hide values masks the cost;
* the old "📐 Suggested: ... Entry zone ..." line (and its latent crash on a present-but-None
  `entry_lo`) is gone;
* the text reaches the HTML through `_safe_html`;
* `watchlist_lane_view.view(...)` is called with `day=`.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

_APP = Path(__file__).resolve().parents[1] / "app.py"


def _src() -> str:
    return _APP.read_text(encoding="utf-8")


def _dotted(node) -> str:
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    return node.id if isinstance(node, ast.Name) else ""


def _calls(name: str) -> list:
    return [n for n in ast.walk(shared_tree(_APP))
            if isinstance(n, ast.Call) and _dotted(n.func) == name]


def _kw(call, key):
    for k in call.keywords:
        if k.arg == key:
            return k.value
    return None


def test_grow_card_states_the_morning_order_text():
    calls = _calls("pick_order.order_text")
    assert len(calls) == 1, "the Grow Today card computes its order text once"
    c = calls[0]
    assert len(c.args) == 1 and isinstance(c.args[0], ast.Call)
    inner = c.args[0]
    assert _dotted(inner.func) == "pick_order.order_line"
    assert _dotted(_kw(inner, "mode")) == "pick_order.MORNING"
    day = _kw(c, "day")
    assert isinstance(day, ast.Call) and _dotted(day.func) == "_today_et"


def test_the_order_text_masks_money_and_uses_the_markdown_safe_sign():
    c = _calls("pick_order.order_text")[0]
    assert _dotted(_kw(c, "money")) == "_m_dol"
    approx = _kw(c, "approx")
    assert isinstance(approx, ast.Constant) and approx.value == "≈"


def test_the_old_suggested_line_is_gone():
    src = _src()
    assert "📐 Suggested:" not in src
    assert "Entry zone ${_sz.get(" not in src


def test_the_order_text_is_rendered_through_safe_html():
    src = _src()
    assert 'f"📐 {_safe_html(_ot)}</div>" if _ot else ""' in src
    # the card prints the line only when one exists: no `_sz.get('shares')` gate of its own
    assert "if _sz.get('shares') else \"\")" not in src.split("📐 {_safe_html(_ot)}")[1][:200]


def test_the_home_watchlist_lane_is_dated():
    calls = _calls("watchlist_lane_view.view")
    assert len(calls) == 1
    day = _kw(calls[0], "day")
    assert isinstance(day, ast.Call) and _dotted(day.func) == "_today_et"


def test_pick_order_is_imported_in_app():
    assert "from stock_analyzer import pick_order" in _src()

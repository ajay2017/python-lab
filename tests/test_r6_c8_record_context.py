"""R6 C8: app record context.

  1. `util.todays_macro_regime` (StaleRegimePersisted, macro leg): only TODAY's
     `_macro_regime_<ET date>_<bool>` key, never an earlier day's.
  2. TjCategoryCarry: `_reset_tj_decision_context` stages the situational category
     back to "— (skip)" through its `_pending` key, and the Trade Journal consumer
     applies it before the widget renders.
  3. app.py wiring (no test imports app.py: AST / source pins, BOTH ends): both
     first-match `_macro_regime_` loops are gone and call the helper, and the
     three writers still build the key the helper reads.
"""
import ast
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from stock_analyzer import market_time
from stock_analyzer.util import todays_macro_regime
from tests._ast_cache import parse_file_cached

pytestmark = pytest.mark.fast

_APP = Path(__file__).resolve().parent.parent / "app.py"
_SRC = _APP.read_text(encoding="utf-8")
_TREE = parse_file_cached(_APP)

TODAY = date(2026, 12, 11)
YESTERDAY = TODAY - timedelta(days=1)
_T = {"label": "Falling Rates", "confidence": 71}
_F = {"label": "Data-Dependent", "confidence": 0}
_OLD = {"label": "Rising Rates", "confidence": 88}


# ── 1. todays_macro_regime ───────────────────────────────────────────────────

def test_today_true_key_wins_over_today_false_key():
    items = {f"_macro_regime_{TODAY}_False": _F, f"_macro_regime_{TODAY}_True": _T}
    assert todays_macro_regime(items, TODAY) is _T


def test_today_false_key_is_used_when_there_is_no_true_key():
    assert todays_macro_regime({f"_macro_regime_{TODAY}_False": _F}, TODAY) is _F


def test_only_yesterdays_keys_is_none_not_yesterdays_regime():
    items = {f"_macro_regime_{YESTERDAY}_True": _OLD,
             f"_macro_regime_{YESTERDAY}_False": _OLD}
    assert todays_macro_regime(items, TODAY) is None


def test_an_older_day_listed_first_never_shadows_today():
    """The first-match loop returned whichever key session_state iterated first."""
    items = {f"_macro_regime_{YESTERDAY}_True": _OLD,
             f"_macro_regime_{TODAY}_False": _F}
    assert todays_macro_regime(items, TODAY) is _F


def test_a_non_dict_or_empty_today_true_falls_through_to_false():
    for bad in (None, {}, "risk_on", 3, []):
        items = {f"_macro_regime_{TODAY}_True": bad, f"_macro_regime_{TODAY}_False": _F}
        assert todays_macro_regime(items, TODAY) is _F, bad


def test_garbage_input_is_none():
    for items in (None, [], 7, "x", object()):
        assert todays_macro_regime(items, TODAY) is None
    assert todays_macro_regime({}, TODAY) is None
    assert todays_macro_regime({"_macro_regime_": _T, "other": _T}, TODAY) is None
    assert todays_macro_regime({f"_macro_regime_{TODAY}_True": _T}, None) is None


def test_a_mapping_whose_get_raises_is_none():
    class _Boom:
        def get(self, _k):
            raise RuntimeError("closed")
    assert todays_macro_regime(_Boom(), TODAY) is None


def test_key_uses_the_iso_date_the_writers_use():
    """The writers build `f"_macro_regime_{_today_et()}_{bool(fred_key)}"` with a
    date; a date's text is ISO `YYYY-MM-DD`. A string date reads the same key."""
    today = market_time.today_et()
    items = {f"_macro_regime_{today.isoformat()}_True": _T}
    assert todays_macro_regime(items, today) is _T
    assert todays_macro_regime(items, today.isoformat()) is _T
    assert todays_macro_regime(items, today + timedelta(days=1)) is None


# ── 2. TjCategoryCarry ───────────────────────────────────────────────────────

def _func(name):
    for n in ast.walk(_TREE):
        if isinstance(n, ast.FunctionDef) and n.name == name:
            return n
    raise AssertionError(name)


def _state_assigns(node):
    out = {}
    for n in ast.walk(node):
        if isinstance(n, ast.Assign):
            for t in n.targets:
                if (isinstance(t, ast.Subscript) and isinstance(t.value, ast.Attribute)
                        and t.value.attr == "session_state"
                        and isinstance(t.slice, ast.Constant)):
                    out[t.slice.value] = n.value
    return out


def test_reset_stages_the_situational_category_through_its_pending_key():
    keys = _state_assigns(_func("_reset_tj_decision_context"))
    assert "_tj_situational_category_pending" in keys
    assert keys["_tj_situational_category_pending"].value == "— (skip)"
    # a widget key is never assigned directly after it has rendered
    assert "_tj_situational_category" not in keys


def test_the_selectbox_skip_option_is_the_value_the_reset_stages():
    i = _SRC.index('key="_tj_situational_category"')
    box = _SRC[_SRC.rindex("st.selectbox(", 0, i): i]
    assert '["— (skip)"] + _SITUATIONAL_CATS' in box


def test_the_consumer_applies_the_pending_value_before_the_widget_renders():
    loop = next(n for n in ast.walk(_TREE) if isinstance(n, ast.For)
                and isinstance(n.target, ast.Name) and n.target.id == "_tj_dc_key")
    assert isinstance(loop.iter, ast.Tuple)
    assert "_tj_situational_category" in [e.value for e in loop.iter.elts]
    body = ast.unparse(loop)
    assert "_pending" in body and "session_state.pop" in body
    consume = _SRC.index('for _tj_dc_key in ("_tj_lesson_category"')
    widget = _SRC.index('key="_tj_situational_category"')
    assert consume < widget


def test_both_confirm_handlers_still_reach_the_reset():
    """Producer end: the reset only matters if a save (or the already-logged close,
    which calls it from its helper) reaches it."""
    calls = [n for n in ast.walk(_TREE) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Name) and n.func.id == "_reset_tj_decision_context"]
    assert len(calls) == 3                                      # SELL, BUY, already-logged helper


def test_the_category_is_still_read_from_the_widget_key_into_the_record():
    assert _SRC.count('st.session_state.get("_tj_situational_category")') == 2


# ── 3. app.py wiring ─────────────────────────────────────────────────────────

def test_no_first_match_macro_regime_loop_remains():
    assert 'startswith("_macro_regime_")' not in _SRC
    for n in ast.walk(_TREE):
        if isinstance(n, ast.For) and "_macro_regime_" in ast.unparse(n):
            raise AssertionError(ast.unparse(n)[:120])


def _helper_calls():
    return [n for n in ast.walk(_TREE) if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name) and n.func.id == "_todays_macro_regime"]


def test_both_consumers_call_the_helper_with_todays_et_date():
    calls = _helper_calls()
    assert len(calls) == 2
    for c in calls:
        assert ast.unparse(c.args[0]) == "st.session_state"
        assert ast.unparse(c.args[1]) == "_today_et()"
    assert ("from stock_analyzer.util import todays_macro_regime as _todays_macro_regime"
            in _SRC)


def test_the_writers_still_build_the_key_the_helper_reads():
    """Producer end: three writers, each `f"_macro_regime_{_today_et()}_{bool(<key>)}"`."""
    writers = re.findall(r'f"_macro_regime_\{_today_et\(\)\}_\{bool\([^)]*\)\}"', _SRC)
    assert len(writers) == 3
    assert _SRC.count('"_macro_regime_') == 3                   # no other reader or writer
    # `_today_et()` in app.py is the ET date (module top)
    fn = _func("_today_et")
    assert "_ET_TZ" in ast.unparse(fn)


def test_the_premortem_shape_is_kept():
    i = _SRC.index("_todays_macro_regime(st.session_state, _today_et())")
    seg = _SRC[i: i + 400]
    assert '"label"' in seg and '"confidence"' in seg

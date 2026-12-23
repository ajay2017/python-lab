"""A4 C3a-i: app.py wiring of `stock_analyzer/single_name_decision.py`.

No test imports app.py, so the wiring is pinned from its AST / source: Home restores the Brief's
deferred single-name cards and blanks their sale text before any decision or settler runs; Home and
🔗 Risk Analysis state each single-name card's decision (`decide_card`); the old Act Today
cross-check (`reconcile_tuneup`, `risk_analysis_single_name_line`, the deferred-text caption loop)
is gone from app.py; the single-name branches render no `recommendation` / `expected_outcome`.
The decisions themselves are tested in tests/test_single_name_decision.py and
tests/test_single_name_decision_card.py."""
import ast
from pathlib import Path

import pytest

from stock_analyzer import single_name_decision as snd
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

_APP_PATH = Path(__file__).resolve().parent.parent / "app.py"
_APP = _APP_PATH.read_text(encoding="utf-8")
_RA_START = _APP.index('elif page == "\U0001f517 Risk Analysis":')
_RA = _APP[_RA_START:_APP.index('\nelif page == "', _RA_START + 10)]


def _calls(attr, owner="single_name_decision"):
    tree = shared_tree(_APP_PATH)
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute) and n.func.attr == attr
            and isinstance(n.func.value, ast.Name) and n.func.value.id == owner]


# -- the removed Act Today cross-check ---------------------------------------------------------

def test_app_no_longer_calls_the_old_single_name_settlers():
    assert _calls("reconcile_tuneup", "held_trim_owner") == []
    assert _calls("risk_analysis_single_name_line", "held_trim_owner") == []
    assert "_db_tuneup_deferred_texts" not in _APP and "_db_tuneup_rec" not in _APP
    assert "for _tud_t in" not in _APP


# -- Home: restore, blank, then decide --------------------------------------------------------

def test_home_restores_then_strips_before_the_decisions_and_the_settlers():
    assert len(_calls("restore_deferred")) == 1 and len(_calls("strip_sale")) == 1
    r = _APP.index("_db_tuneup = single_name_decision.restore_deferred(_db_tuneup, _db_tuneup_deferred)")
    s = _APP.index("_db_tuneup = single_name_decision.strip_sale(_db_tuneup)")
    d = _APP.index("_db_card_dec = risk_card_decision.decide_cards(")
    sn = _APP.index("single_name_decision.decide_card(", s)
    # after the beta sale is stripped, before the metric decisions and every settler
    assert _APP.index("_db_tuneup = tuneup_decision.strip_beta_sale(_db_tuneup)") < r < s < d
    assert s < sn < _APP.index("tuneup_cover.reconcile_trim_drivers(_db_tuneup", sn)
    assert sn < _APP.index("standing_trim_settle.settle_same_name(_db_tuneup)", sn)


def test_home_decides_each_single_name_card_from_the_view_cover_book_and_earnings_days():
    s = _APP.index("single_name_decision.strip_sale(_db_tuneup)")
    sn = _APP.index("single_name_decision.decide_card(", s)
    seg = _APP[s:sn + 400]
    assert "_trim_sizing.earnings_days_by_ticker(" in seg and "held_data" in seg
    assert "_db_view_cover, port_df, _db_sn_ed" in seg
    assert "conditional=act_sell_cover.conditional_trim_tickers(_act_view)" in seg
    assert "except Exception:" in seg                       # a failed read is None, never a crash
    # Home's own view is current: no `unread=` argument on Home's call
    calls = [c for c in _calls("decide_card") if ast.unparse(c).startswith(
        "single_name_decision.decide_card(_db_sn_c")]
    assert len(calls) == 1 and "unread" not in {k.arg for k in calls[0].keywords}


def test_home_single_name_branch_renders_the_decision_never_the_card_recommendation():
    a = _APP.index('if _tu.get("type") == "single_name_concentration":')
    b = _APP.index("continue", a)
    seg = _APP[a:b]
    assert "recommendation" not in seg and "_md_bold" not in seg
    assert "act_cover_note" not in seg and "same_name_note" not in seg and "earnings_note" not in seg
    assert "broker_qty_check" not in seg
    assert "_sn_dec_or_error(_db_sn_dec, _tu)" in seg
    for needle in ("_safe_html(_tu.get('title'", "_safe_html(_db_sd['text'])",
                   "_safe_html(_db_sd['hold_line'] or '')",
                   "_safe_html('Positions: ' + _tu_tk if _tu_tk else '')"):
        assert needle in seg, needle
    # R7 C3: the weight was measured on the priced part of the book
    assert "st.caption(_home_unpriced_sell_note)" in seg
    # it comes right after the metric branch and before the generic path
    assert _APP.index("if _tu.get(\"type\") in risk_card_decision.METRIC_TYPES:") < a
    assert a < _APP.index("_md_bold(_tu.get('recommendation',''))")


# -- 🔗 Risk Analysis -------------------------------------------------------------------------

def test_risk_analysis_decides_each_single_name_rec_above_the_tabs():
    tabs = _RA.index("(_ra_tab_dash, _ra_tab_action,")
    d = _RA.index("single_name_decision.decide_card(")
    assert d < tabs
    calls = [c for c in _calls("decide_card") if "_ra_cover" in ast.unparse(c)]
    assert len(calls) == 1
    kw = {k.arg: ast.unparse(k.value) for k in calls[0].keywords}
    assert kw == {"conditional": "_ra_cond", "unread": "_ra_unread"}
    seg = _RA[d - 400:d + 300]
    assert '_get_or_offline(st.session_state, "_last_port_df")' in seg
    assert "_ra_sn_ed" in seg
    # the earnings days are Act Today's (the same helper, the same held-data cache)
    pre = _RA[_RA.index("_ra_sn_src = "):d]
    assert "earnings_days_by_ticker(" in pre and '"_last_held_data"' in pre


def test_risk_analysis_drops_the_cross_check_and_the_broker_line():
    assert "_sn_sell" not in _RA and "_sn_line" not in _RA
    assert "broker_qty_check" not in _RA and "_ra_bq" not in _RA


def test_risk_analysis_single_name_branch_renders_the_decision_in_the_right_column():
    i = _RA.index('elif _rtype == "single_name_concentration":')
    j = _RA.index("\n                        else:\n", i)
    seg = _RA[i:j]
    assert "_sn_dec_or_error(_ra_sn_dec, _rec)" in seg
    assert "Today's decision" in seg and "{_safe_html(_rsd_text)}" in seg
    assert "recommendation" not in seg and "expected_outcome" not in seg and "_md_bold" not in seg
    # the shared refresh button: one per page run, routed through `_pending_page`
    assert '_render_stale_refresh("ra_sn_unread")' in seg and "not _ra_refresh_drawn" in seg
    # the button and its `_pending_page` routing live in `_render_stale_refresh`
    assert 'st.button("\U0001f504 Refresh from Home"' not in seg
    assert "nav_page" not in seg
    # it sits between the metric branch and the generic Recommended Action path
    assert _RA.index("elif _rtype in risk_card_decision.METRIC_TYPES:") < i
    assert "Recommended Action" in _RA[j:]


# -- `_sn_dec_or_error`, executed -------------------------------------------------------------

def _helper():
    tree = shared_tree(_APP_PATH)
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_sn_dec_or_error")
    from stock_analyzer import standing_trim_settle
    ns = {"single_name_decision": snd, "standing_trim_settle": standing_trim_settle}
    exec(compile(ast.Module([fn], []), "<app.py>", "exec"), ns)
    return ns["_sn_dec_or_error"]


CARD = {"type": "single_name_concentration", "root_tickers": [{"ticker": "AAA"}]}


def test_sn_dec_or_error_passes_a_real_decision_through():
    f = _helper()
    d = snd.decide("AAA", 16.0, 100.0, {})
    assert f({"AAA": d}, CARD) is d


@pytest.mark.parametrize("decisions", [None, {}, {"AAA": None}, {"AAA": {"state": "x"}}, [], "x",
                                       {"BBB": {"text": "t"}}])
def test_sn_dec_or_error_never_reads_a_missing_decision_as_no_trim(decisions):
    f = _helper()
    d = f(decisions, CARD)
    assert d["state"] == "unchecked" and d["reason"] == "error"
    assert "couldn't run" in d["text"] and d["hold_line"] is None


def test_sn_dec_or_error_a_card_with_no_subject_is_the_error_text():
    f = _helper()
    d = f({"AAA": snd.decide("AAA", 16.0, 100.0, {})}, {"type": "single_name_concentration"})
    assert d["reason"] == "error"


# -- the User Guide sentence ------------------------------------------------------------------

def test_user_guide_states_the_single_name_card_decision():
    assert "no longer sizes a sale of its own: it states today's decision" in _APP
    assert "No single-name decision today" in _APP

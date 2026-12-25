"""A4 C2 part (ii): app.py wiring of `stock_analyzer/risk_card_decision.py`.

No test imports app.py, so the wiring is pinned from its source (and the one helper that is a
pure function, `_card_dec_or_error`, is executed from its extracted source): the Home Tune-up
and the 🔗 Risk Analysis page state each metric card's decision from one Act Today read, the
advisor's advice blocks are gone, the tiles / badges compare nothing against a number, and the
one-refresh-button rule holds. The decisions themselves are tested in
tests/test_risk_card_decision.py.
"""
import ast
import re
import textwrap
from pathlib import Path

import pytest

from stock_analyzer import risk_card_decision as rcd
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

_APP_PATH = Path(__file__).resolve().parent.parent / "app.py"
_APP = _APP_PATH.read_text(encoding="utf-8")
_RA_START = _APP.index('elif page == "🔗 Risk Analysis":')
_RA = _APP[_RA_START:_APP.index('\nelif page == "', _RA_START + 10)]


def _num_compares(src):
    """Compare nodes of `src` (dedented) that hold a numeric literal other than 0."""
    tree = ast.parse(textwrap.dedent(src))
    bad = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Compare):
            for c in [n.left, *n.comparators]:
                if (isinstance(c, ast.Constant) and isinstance(c.value, (int, float))
                        and not isinstance(c.value, bool) and c.value != 0):
                    bad.append(ast.unparse(n))
    return bad


# -- removed advice blocks --------------------------------------------------------------

def test_risk_analysis_page_has_no_advice_expanders_left():
    assert "Rank Defensive-Beta" not in _RA
    assert "_bd_analyze_" not in _RA and "_def_load_comp_" not in _RA
    assert "Find Defensive Recommendations" not in _RA
    assert "Why this matters" not in _RA
    assert "rank_defensive_candidates" not in _APP and "aligned_beta" not in _APP
    assert "beta_diversifying_sectors" not in _APP


def test_the_old_banner_and_its_import_are_gone_from_app_py():
    assert not re.search(r"\b_risk_banner\b", _APP)          # `classify_risk_banner` is another thing
    assert "risk_banner.risk_flags(" not in _APP


def test_the_concentration_cards_keep_their_recommended_action_box():
    # the sector cards still render the advisor's recommendation (A4 C2 re-decided the beta /
    # Sharpe / volatility / drawdown / tail-risk cards; A4 C3a-i re-decided the single-name card)
    assert "Recommended Action" in _RA
    i = _RA.index("elif _rtype in risk_card_decision.METRIC_TYPES:")
    assert "Recommended Action" in _RA[_RA.index("\n                        else:\n", i):]


# -- the page's one read, hoisted above the tabs ----------------------------------------------

def test_the_decisions_are_read_once_above_the_tabs():
    tabs = _RA.index("= st.tabs([")
    for needle in ("_ra_read = _verified_act_today_read()",
                   "_ra_cover = act_sell_cover.view_sell_cover(_ra_view)",
                   "_ra_cond = act_sell_cover.conditional_trim_tickers(_ra_view)",
                   "_ra_unread = stale_withhold.unread_reason(_ra_read)",  # A6 C10
                   "_ra_beta_rec = tuneup_decision.find_beta_rec(_risk_advisor_recs_raw)",
                   "_ra_beta_view = (_ra_beta_card_view(_ra_beta_rec, total_val)",
                   "_ra_beta_dec = _ra_beta_decision(_ra_beta_rec, _ra_read)",
                   "_ra_card_dec = risk_card_decision.decide_cards(",
                   "risk_card_decision.settle_sharpe_hold("):
        assert 0 <= _RA.index(needle) < tabs, needle
    # the advisor list is passed as read (None = couldn't build), never `or []`
    seg = _RA[_RA.index("_ra_card_dec = risk_card_decision.decide_cards("):tabs]
    assert "_risk_advisor_recs_raw," in seg and "or []" not in seg
    assert "unread=_ra_unread" in seg and "conditional=_ra_cond" in seg
    # the beta rec / view are computed there ONCE (the Action Plan block no longer redoes them)
    assert _RA.count("_ra_beta_rec = ") == 1 and _RA.count("_ra_beta_view = ") == 1


def test_the_sharpe_hold_line_is_settled_against_the_briefs_own_sharpe_card():
    seg = _RA[_RA.index("risk_card_decision.settle_sharpe_hold("):]
    seg = seg[:seg.index("(_ra_tab_dash")]
    assert '_get_or_offline(None if _ra_read is None else _ra_read["brief"], "portfolio_tuneup")' in seg


def test_both_decide_cards_calls_pass_the_conditional_trim_names():
    tree = shared_tree(_APP_PATH)
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute) and n.func.attr == "decide_cards"
             and isinstance(n.func.value, ast.Name) and n.func.value.id == "risk_card_decision"]
    assert len(calls) == 2
    for c in calls:
        kw = {k.arg: ast.unparse(k.value) for k in c.keywords}
        assert kw.get("conditional", "").startswith("act_sell_cover.conditional_trim_tickers(") \
            or kw.get("conditional") == "_ra_cond", ast.unparse(c)


def test_home_decides_the_cards_before_any_settler_runs():
    d = _APP.index("_db_card_dec = risk_card_decision.decide_cards(")
    # A4 C3a-i: the single-name sale text is blanked just before it (and `reconcile_tuneup` is gone)
    assert _APP.index("single_name_decision.strip_sale(_db_tuneup)", d - 3000) < d
    assert "held_trim_owner.reconcile_tuneup(" not in _APP
    assert d < _APP.index("tuneup_cover.reconcile_trim_drivers(_db_tuneup", d)
    assert d < _APP.index("standing_trim_settle.settle_same_name(_db_tuneup)", d)
    # one freshness: the same view cover the settlers read, and the same view's conditional names
    seg = _APP[d:d + 400]
    assert "_db_view_cover" in seg and "conditional_trim_tickers(_act_view)" in seg
    # after the beta decision (the beta rec is read from the RAW advisor list first)
    assert _APP.index("_db_beta_view = tuneup_decision.beta_card_view(") < d


def test_home_metric_branch_renders_the_decision_never_the_card_recommendation():
    a = _APP.index("if _tu.get(\"type\") in risk_card_decision.METRIC_TYPES:")
    b = _APP.index("continue", a)
    seg = _APP[a:b]
    assert "recommendation" not in seg and "_md_bold" not in seg
    assert "_card_dec_or_error(_db_card_dec, _tu)" in seg
    for needle in ("_safe_html(_tu.get('title'", "_safe_html(_db_cd['text'])",
                   "_safe_html(_db_cd['hold_line'] or '')"):
        assert needle in seg, needle
    # the generic path (single-name cards) comes after it
    assert _APP.index("_md_bold(_tu.get('recommendation',''))") > b


# -- dashboard tiles, banner, plan tiles, badges ---------------------------------------------

def _dashboard_block():
    a = _RA.index("_rm1, _rm2, _rm3, _rm4, _rm5, _rm6, _rm7 = st.columns(7)")
    a = _RA.rfind("\n", 0, a) + 1                   # from the start of the line, so it dedents
    b = _RA.index("# ── 🧭 Market-Risk Posture")
    b = _RA.rfind("\n", 0, b) + 1
    return _RA[a:b]


def test_dashboard_tiles_state_the_band_from_the_module_and_compare_nothing():
    blk = _dashboard_block()
    for needle in ("risk_card_decision.beta_tile(_beta)", "risk_card_decision.vol_tile(_vol)",
                   "risk_card_decision.sharpe_tile(_sh)", "risk_card_decision.dd_tile(_mdd)"):
        assert needle in blk, needle
    assert _num_compares(blk) == []
    # st.metric draws an up arrow for a delta with no leading "-": every tile is "off"
    assert '"inverse"' not in blk and '"normal"' not in blk
    # the tooltips come from the new keys
    assert '_tip("Portfolio Sharpe")' in blk and '_tip("Portfolio Sortino")' in blk


def test_banner_is_the_modules_view_with_dollars_escaped_and_no_html():
    blk = _dashboard_block()
    i = blk.index("risk_card_decision.banner_view(")
    seg = blk[i:]
    assert "_risk_advisor_recs_raw, _ra_card_dec, beta_view=_ra_beta_view, port_risk=_pr" in seg
    assert '.replace("$", "\\\\$")' in seg
    assert "unsafe_allow_html" not in seg
    for tone, fn in (("warning", "st.warning"), ("success", "st.success")):
        assert f'== "{tone}":' in seg and fn + "(_ra_banner_txt)" in seg
    assert "st.info(_ra_banner_txt)" in seg


def test_plan_tiles_come_from_plan_tile_labels_and_never_read_red():
    assert "risk_card_decision.plan_tile_labels()" in _RA
    assert '"🔴 High"' not in _RA and '"🟡 Elevated"' not in _RA and '"✅ Well Managed"' not in _RA


def test_root_badges_use_the_one_watch_colour_with_no_comparison():
    a = _RA.index('for _rt in _rec["root_tickers"]:')
    a = _RA.rfind("\n", 0, a) + 1
    b = _RA.index("# Right", a)
    b = _RA.rfind("\n", 0, b) + 1
    blk = _RA[a:b]
    assert "_vc = risk_card_decision.ROOT_BADGE_COLOUR" in blk
    assert _num_compares(blk) == []
    assert "#ff4444" not in blk


def test_steady_cards_use_the_ok_caption_then_the_old_helper():
    assert "risk_card_decision.ok_caption(_rec, beta_decision=_ra_beta_dec)" in _RA
    assert "or watchlist_offline.steady_card_caption(_rec)" in _RA


def test_the_beta_explainer_has_no_authority_paragraph():
    assert "professional risk teams require active mitigation" not in _APP
    assert "Why these specific numbers" not in _APP
    assert "Why static, not regime-adjusted?" in _RA


# -- one refresh button per page run ---------------------------------------------------------

def test_one_refresh_button_per_run_routes_through_pending_page():
    assert _RA.count("_ra_refresh_drawn = False") == 1
    for key in ("ra_beta_unread", "ra_plan_unread", "ra_sn_unread", "ra_sec_unread",   # A6 C8b: + sector card
                "ra_sec_ok_unread"):   # RiskAdvisorElevatedVsRoom C3: + the "No Sector Trim" card
        call = f'_render_stale_refresh("{key}")'
        assert _RA.count(call) == 1                           # each in its own segment
        i = _RA.index(call)
        window = _RA[i - 400:i + 400]
        assert "_ra_refresh_drawn" in _RA[i - 400:i]          # the flag guards the draw
        assert "nav_page" not in window
    # each draw sets the flag, and checks it first
    assert _RA.count("_ra_refresh_drawn = True") == 5
    assert _RA.count("not _ra_refresh_drawn") == 5


def test_the_metric_card_box_is_escaped_and_states_the_decision():
    i = _RA.index("elif _rtype in risk_card_decision.METRIC_TYPES:")
    seg = _RA[i:_RA.index('elif _rtype == "single_name_concentration":', i)]   # up to the single-name branch
    assert "_card_dec_or_error(_ra_card_dec, _rec)" in seg
    assert "{_safe_html(_rcd_text)}" in seg
    assert "Today's decision" in seg
    assert "recommendation" not in seg and "expected_outcome" not in seg


# -- the tooltips and the import order --------------------------------------------------------

def test_tips_come_from_the_module_and_the_import_precedes_them():
    t = _APP.index("_TIPS = {")
    assert _APP.index("from stock_analyzer import risk_card_decision") < t
    for key, const in (("Portfolio Beta", "PORTFOLIO_BETA_TIP"),
                       ("Portfolio Volatility", "PORTFOLIO_VOL_TIP"),
                       ("Portfolio Sharpe", "PORTFOLIO_SHARPE_TIP"),
                       ("Portfolio Sortino", "PORTFOLIO_SORTINO_TIP"),
                       ("Portfolio CVaR", "PORTFOLIO_CVAR_TIP"),
                       ("Portfolio Max Drawdown", "PORTFOLIO_MAX_DD_TIP")):
        assert f'"{key}": risk_card_decision.{const}' in _APP[t:], key
        assert isinstance(getattr(rcd, const), str)
    # the shared Analysis keys stay
    assert '"Sharpe Ratio": (' in _APP[t:] and '"Sortino Ratio": (' in _APP[t:]


# -- `_card_dec_or_error`, executed ----------------------------------------------------------

def _helper():
    tree = shared_tree(_APP_PATH)
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_card_dec_or_error")
    ns = {"risk_card_decision": rcd}
    exec(compile(ast.Module([fn], []), "<app.py>", "exec"), ns)
    return ns["_card_dec_or_error"]


def test_card_dec_or_error_passes_a_real_decision_through():
    f = _helper()
    d = rcd.decide_card("sharpe", ("AAA",), {})
    assert f({"sharpe": d}, {"type": "sharpe"}) is d


@pytest.mark.parametrize("decisions", [None, {}, {"sharpe": None}, {"sharpe": {"state": "x"}}, [], "x"])
def test_card_dec_or_error_never_reads_a_missing_decision_as_no_sale(decisions):
    f = _helper()
    for rtype in ("sharpe", "drawdown"):
        d = f(decisions, {"type": rtype, "tickers": ["AAA"]})
        assert d["state"] == rcd.STATE_UNCHECKED and d["reason"] == "error"
        assert "couldn't run" in d["text"] and d["hold_line"] is None
    assert f(decisions, {"type": "volatility"})["text"] == rcd.VOLATILITY_TEXT
    assert f(decisions, {"type": "tail_risk"})["text"] == rcd.TAIL_TEXT


# -- the Sharpe hold-line freshness rule (module function, wired above) -----------------------

def _decs(hold="Adds held: x"):
    return {"sharpe": {"state": "no_sale", "reason": "none", "text": "t", "names": ("AAA",),
                       "hold_line": hold},
            "drawdown": {"state": "no_sale", "reason": "none", "text": "d", "names": (),
                         "hold_line": None}}


_LIVE = [{"type": "sharpe", "priority": "MEDIUM", "root_tickers": [{"ticker": "aaa"}, {"ticker": "BBB"}]}]


def test_the_hold_line_stays_only_when_the_brief_card_names_the_same_holdings():
    same = [{"type": "sharpe", "priority": "HIGH", "tickers": ["BBB", "AAA"]}]
    out = rcd.settle_sharpe_hold(_decs(), _LIVE, same)
    assert out["sharpe"]["hold_line"] == "Adds held: x"
    assert out["drawdown"] == _decs()["drawdown"]


@pytest.mark.parametrize("brief", [
    None, [], "x", {}, [{"type": "beta", "priority": "HIGH", "tickers": ["AAA", "BBB"]}],
    [{"type": "sharpe", "priority": "HIGH", "tickers": ["AAA"]}],
    [{"type": "sharpe", "priority": "HIGH", "tickers": ["AAA", "BBB", "CCC"]}],
    [{"type": "sharpe", "priority": "LOW", "tickers": ["AAA", "BBB"]}],
    [{"type": "sharpe", "priority": "HIGH", "tickers": []}],
])
def test_the_hold_line_is_dropped_on_any_disagreement_or_unreadable_brief(brief):
    out = rcd.settle_sharpe_hold(_decs(), _LIVE, brief)
    assert out["sharpe"]["hold_line"] is None
    assert out["sharpe"]["text"] == "t"          # only the hold line goes


def test_settle_never_mutates_and_never_raises():
    d = _decs()
    rcd.settle_sharpe_hold(d, _LIVE, None)
    assert d["sharpe"]["hold_line"] == "Adds held: x"
    assert rcd.settle_sharpe_hold(None, None, None) == {}
    assert rcd.settle_sharpe_hold({"sharpe": 5}, _LIVE, []) == {"sharpe": 5}
    # a Sharpe decision with no hold line is left as it is
    nohold = _decs(hold=None)
    assert rcd.settle_sharpe_hold(nohold, _LIVE, None) == nohold
    # no live Sharpe item: nothing to agree with
    assert rcd.settle_sharpe_hold(_decs(), [], [{"type": "sharpe", "priority": "HIGH",
                                                  "tickers": ["AAA"]}])["sharpe"]["hold_line"] is None
    # a live list that is not a list
    assert rcd.settle_sharpe_hold(_decs(), None, [])["sharpe"]["hold_line"] is None

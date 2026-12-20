"""R7 C11 wiring pins (AST / text on app.py; no test imports app.py). Each pin names BOTH
ends: the pure helper exists (tested in its own file) and the render site calls it."""
import ast
from pathlib import Path

import pytest

from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
APP_SRC = (ROOT / "app.py").read_text(encoding="utf-8")
_TREE = None


def _tree():
    global _TREE
    if _TREE is None:
        _TREE = shared_tree(ROOT / "app.py")
    return _TREE


def _func(name):
    return next(n for n in ast.walk(_tree())
                if isinstance(n, ast.FunctionDef) and n.name == name)


def _calls(node, dotted):
    return [c for c in ast.walk(node) if isinstance(c, ast.Call)
            and ast.unparse(c.func) == dotted]


# ── RefreshFailNoEpochBump ───────────────────────────────────────────────────
def test_both_failure_branches_of_the_post_trade_refresh_bump_the_epoch():
    fn = _func("_refresh_portfolio_cache_after_trade")
    # branch 1: the outage early-return
    outage = next(n for n in ast.walk(fn) if isinstance(n, ast.If)
                  and ast.unparse(n.test) == "_outcome == 'outage'")
    body = outage.body
    assert isinstance(body[-1], ast.Return)
    assert any(_calls(s, "_bump_coord_epoch") for s in body[:-1]), \
        "the outage branch must bump the epoch before it returns"
    # branch 2: the outer except
    outer = next(n for n in fn.body if isinstance(n, ast.Try))
    handler = outer.handlers[0]
    assert any(_calls(s, "_bump_coord_epoch") for s in handler.body)
    # the success path still bumps once, inside the try body (not in a handler)
    # the try body holds exactly two: the outage branch's and the SUCCESS path's
    in_try_body = [c for s in outer.body for c in _calls(s, "_bump_coord_epoch")]
    assert len(in_try_body) == 2
    # the success-path bump sits between the atomic-commit stamp and the budget republish
    src = ast.unparse(fn)
    seg = src[src.index("republish_stamp"):src.index("_publish_new_position_budget(")]
    assert "_bump_coord_epoch()" in seg


def test_the_bump_helper_increments_the_epoch_by_one():
    fn = _func("_bump_coord_epoch")
    src = ast.unparse(fn)
    assert "_coord_epoch() + 1" in src and "'_coord_epoch'" in src


# ── SummaryPreChangeGreens ───────────────────────────────────────────────────
def test_the_three_greens_step_down_through_the_pure_helpers():
    tree = _tree()
    state_calls = _calls(tree, "home_currency.summary_green_state")
    assert len(_calls(tree, "home_currency.summary_green_heading")) == 2   # Active Vetoes header + ALL HELD badge
    assert "NOT RE-CHECKED</span>" not in APP_SRC      # the badge text comes from the heading
    assert len(state_calls) == 2          # Active Vetoes + the thesis card's ALL HELD badge
    line_calls = _calls(tree, "home_currency.summary_green_line")
    assert len(line_calls) == 2
    div_calls = _calls(tree, "home_currency.diversification_green_line")
    assert len(div_calls) == 1
    # Active Vetoes reads `_reduce_calls`' stamp; Diversification reads `_div_recs_cache`'s
    srcs = [ast.unparse(c) for c in state_calls]
    assert all("'_reduce_calls'" in s for s in srcs)
    assert "'_div_recs_cache'" in ast.unparse(div_calls[0])
    # M2 C4: the call also passes the Brief memo state, computed from `_home_synth_cache`
    assert len(div_calls[0].args) == 2
    assert "_sa_div_memo_state" in ast.unparse(div_calls[0].args[1])
    assert "home_currency.memo_state(" in APP_SRC[APP_SRC.index("_sa_div_memo_state ="):][:200]
    # the memo state comes from the same variables the Act Today step-down already used
    assert any("_sm_memo_state" in s for s in srcs) and any("_pth_memo_state" in s for s in srcs)


def test_the_green_all_held_and_none_active_texts_are_only_rendered_when_fresh():
    i_none = APP_SRC.index("None active</div>")
    window = APP_SRC[i_none - 900:i_none]
    assert "_sm_veto_line is None" in window
    i_held = APP_SRC.index(">ALL HELD</span>")
    assert "_pthc_green_line is None" in APP_SRC[i_held:i_held + 200]
    i_div = APP_SRC.index("✅ No major diversification gaps")
    assert "_sa_div_line" in APP_SRC[i_div - 400:i_div]


# ── N1-Readers ───────────────────────────────────────────────────────────────
def _exclude_calls():
    return _calls(_tree(), "_art_mod.exclude_stale_rows")


def test_the_three_readers_read_the_masked_copy_with_the_strict_trades():
    calls = _exclude_calls()
    by_first = {}
    for c in calls:
        by_first.setdefault(ast.unparse(c.args[0]), []).append(ast.unparse(c.args[1]))
    # (1) Account leverage chart, (2) Summary giveback, (3) Performance Review's tracking start
    # the two new readers use the cached strict read (failures never cached)
    assert by_first["_lev_hist"] == ["_budget_strict_trades()"]
    assert by_first["st.session_state[_lgb_snap_key]"] == ["_budget_strict_trades()"]
    assert "_perf_acct_snap_full_df" in by_first
    assert set(by_first["_perf_acct_snap_full_df"]) == {"_perf_trades_df"}
    # the giveback assess() and the tracking start take the MASKED frames
    assess = _calls(_tree(), "leverage_giveback.assess")
    assert ast.unparse(assess[0].args[0]) == "_lgb_snaps"
    assert any(ast.unparse(c) == "_art_mod.giveback_snapshots(_lgb_snaps, _lgb_excluded)"
               for c in _calls(_tree(), "_art_mod.giveback_snapshots"))
    first = _calls(_tree(), "_perf_review_mod.first_measurable_period_start")
    assert [ast.unparse(c.args[0]) for c in first] == ["_perf_acct_snap_full_m"]
    # the chart plots the masked frame
    plot = _calls(_tree(), "leverage_series_for_chart")
    assert len(plot) == 1 and "_lev_df" in ast.unparse(plot[0])
    assert "_lev_df = _lev_hist.copy()" in APP_SRC


def test_the_left_out_lines_are_shown_for_the_two_readers_without_a_period():
    assert len(_calls(_tree(), "_art_mod.excluded_line_all")) == 2


def test_the_masked_perf_frame_is_built_before_its_first_use():
    i_mask = APP_SRC.index("_perf_acct_snap_full_m, _perf_acct_excluded = _art_mod.exclude_stale_rows(")
    i_first = APP_SRC.index("_perf_review_mod.first_measurable_period_start(")
    i_load = APP_SRC.index("_perf_trades_df = db.load_trades_or_none()")
    assert i_load < i_mask < i_first
    assert APP_SRC.count("_perf_trades_df = db.load_trades_or_none()") == 1


# ── AnalysisBetaEnvelopeSilent ───────────────────────────────────────────────
def test_the_trade_plan_calls_the_beta_envelope_note_builder():
    (c,) = _calls(_tree(), "watchlist_offline.beta_envelope_unchecked_note")
    kw = {k.arg: ast.unparse(k.value) for k in c.keywords}
    assert kw == {"port_risk": "_sa_port_risk", "ticker_beta": "_sa_tick_beta"}


# ── RiskBudgetYoung ──────────────────────────────────────────────────────────
def test_all_four_risk_budget_sites_caption_the_left_out_holdings():
    calls = _calls(_tree(), "portfolio_intelligence.risk_budget_sample_note")
    assert sorted(ast.unparse(c.args[0]) for c in calls) == ["_cs_rb", "_pi_rb", "_rs_rb", "_ss_rb"]
    rb_calls = _calls(_tree(), "portfolio_intelligence.risk_budget")
    assert len(rb_calls) == 4


# ── MacroGap leg 1 ───────────────────────────────────────────────────────────
def test_the_analysis_sector_crash_sets_error_and_passes_it_on():
    # Option B C1a: the Analysis per-ticker stack moved into stock_analyzer/buy_decision.py
    # (`ticker_inputs` builds the sector context, `decide` passes `error` on); app.py keeps
    # neither the fallback dict nor the entry-check call.
    bd = (ROOT / "stock_analyzer" / "buy_decision.py").read_text(encoding="utf-8")
    assert 'sctx = {"sector": None, "classified": False, "error": True}' in bd
    assert 'sector_error=sctx.get("error") is True' in bd
    assert '"classified": False}' not in APP_SRC
    assert "buy_decision.ticker_inputs(" in APP_SRC and "buy_decision.decide(" in APP_SRC


# ── User Guide (R7J C3 follow-up) ────────────────────────────────────────────
def test_the_user_guide_names_every_log_switch_off_reason():
    i = APP_SRC.index("**🧾 Journal vs Robinhood** — below Pending Imports")
    para = APP_SRC[i:APP_SRC.index("\n", i)]
    for needle in ("when the fill's date is after today",
                   "when the fill's date can't be read",
                   "when a Pending Imports row above covers the same fill (the item gives that row's reason when its own Log is off)",
                   "Robinhood's record for the fill couldn't be found"):
        assert needle in para, needle

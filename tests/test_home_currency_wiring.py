"""R3 CostOnlySig wiring pins (AST on app.py; no test imports app.py).

Home's Brief memo signature `_synth_sig` must carry the holdings INCLUDING Avg Cost
(`home_currency.holdings_signature`) and the coordination epoch (`_coord_epoch()`), so a
cost-basis-only correction or any republish misses the memo. The Summary Scorecard's cache
key must be the journal signature, not (row count, max id), which an edited trade does not move.
"""
import ast
from pathlib import Path

import pytest
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
_TREE = None


def _tree() -> ast.Module:
    global _TREE
    if _TREE is None:
        _TREE = shared_tree(ROOT / "app.py")
    return _TREE


def _assign(name):
    out = [n for n in ast.walk(_tree()) if isinstance(n, ast.Assign)
           and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)]
    return out


def _calls(node):
    return [ast.unparse(c.func) for c in ast.walk(node) if isinstance(c, ast.Call)]


def test_synth_sig_carries_the_holdings_signature_and_the_epoch():
    a = _assign("_synth_sig")
    assert len(a) == 1 and isinstance(a[0].value, ast.Tuple)
    calls = _calls(a[0].value)
    assert "home_currency.holdings_signature" in calls
    assert "_coord_epoch" in calls
    # the holdings term is a direct element of the tuple, fed the holdings records
    direct = [ast.unparse(e) for e in a[0].value.elts]
    assert "home_currency.holdings_signature(holdings)" in direct
    assert "_coord_epoch()" in direct


def test_the_old_ticker_shares_only_term_is_gone():
    seg = ast.unparse(_assign("_synth_sig")[0].value)
    assert "_h.get('Shares')" not in seg and "for _h in holdings" not in seg


def test_summary_scorecard_trades_sig_is_the_journal_signature():
    a = _assign("_sc_trades_sig")
    assert a, "_sc_trades_sig assignment missing"
    assert any("journal_match_view.journal_signature" in _calls(n.value) for n in a)
    src = "\n".join(ast.unparse(n.value) for n in a)
    assert "max_id" not in src and "_sc_max_id" not in src


def test_home_currency_is_imported_in_app():
    imports = [n for n in ast.walk(_tree()) if isinstance(n, ast.ImportFrom)
               and n.module == "stock_analyzer"
               and any(al.name == "home_currency" for al in n.names)]
    assert imports


# ═════════════ R3 C3 Snapshot expiry wiring (AST on app.py) ══════════════════
def _top_level_index():
    """{id: line} of the module-level nodes the ordering pin compares."""
    out = {}
    for n in _tree().body:
        src = ast.unparse(n)
        if (isinstance(n, ast.If) and "_pending_page" in ast.unparse(n.test)
                and "_dest" in src and "nav_page" in src):
            out.setdefault("pending_page_block", n.lineno)
        if isinstance(n, ast.Assign) and "home_currency.plan_expiry(" in src:
            out.setdefault("plan_expiry", n.lineno)
        if isinstance(n, ast.With) and "st.sidebar" in ast.unparse(n.items[0]):
            out.setdefault("sidebar", n.lineno)
    return out


def test_expiry_call_sits_after_pending_page_and_before_the_sidebar():
    idx = _top_level_index()
    assert {"pending_page_block", "plan_expiry", "sidebar"} <= set(idx), idx
    assert idx["pending_page_block"] < idx["plan_expiry"] < idx["sidebar"]


def test_expiry_block_pops_prunes_and_records_the_reason():
    n = next(x for x in _tree().body if isinstance(x, ast.Assign)
             and "home_currency.plan_expiry(" in ast.unparse(x))
    block = next(x for x in _tree().body if isinstance(x, ast.If)
                 and "_exp" in ast.unparse(x.test) and "expire" in ast.unparse(x.test))
    src = ast.unparse(block)
    assert n.lineno < block.lineno
    assert 'st.session_state.pop(_k, None)' in src
    assert "st.session_state['_coord_stamps'] = _exp['stamps']" in src
    assert "st.session_state.pop('_snapshot_stamp', None)" in src
    assert "st.session_state['_snapshot_expired_from'] = _exp['expired_from']" in src


def _func(name):
    return next(n for n in ast.walk(_tree()) if isinstance(n, ast.FunctionDef) and n.name == name)


def _home_branch():
    return next(n for n in _tree().body if isinstance(n, ast.If)
                and ast.unparse(n.test) == "page == '🏠 Home'")


def test_home_entry_writes_the_stamp_before_any_publish():
    home = _home_branch()
    first_stmts = [ast.unparse(s) for s in home.body[:6]]
    joined = "\n".join(first_stmts)
    assert "home_currency.snapshot_stamp(_sig_now)" in joined
    assert "st.session_state['_snapshot_stamp']" in joined
    assert "st.session_state.pop('_snapshot_expired_from', None)" in joined
    # the very first session_state write of the branch is the stamp (before any publish)
    stamp_i = next(i for i, s in enumerate(home.body)
                   if "home_currency.snapshot_stamp(" in ast.unparse(s))
    pub_i = next(i for i, s in enumerate(home.body)
                 if "_judgment_opinions_today" in ast.unparse(s))
    assert stamp_i < pub_i


def test_one_clock_read_feeds_the_stamp_the_signature_and_the_memo_date():
    home = _home_branch()
    sig_now_assigns = [n for n in ast.walk(home) if isinstance(n, ast.Assign)
                       and any(isinstance(t, ast.Name) and t.id == "_sig_now" for t in n.targets)]
    assert len(sig_now_assigns) == 1, "exactly one _sig_now clock read in Home"
    assert ast.unparse(sig_now_assigns[0].value) == "_now_et()"
    stamp_line = next(n.lineno for n in ast.walk(home) if isinstance(n, ast.Call)
                      and ast.unparse(n.func) == "home_currency.snapshot_stamp")
    assert sig_now_assigns[0].lineno < stamp_line
    sig = _assign("_synth_sig")[0]
    assert "_sig_now.date().isoformat()" in [ast.unparse(e) for e in sig.value.elts]
    assert "_today_et().isoformat()" not in [ast.unparse(e) for e in sig.value.elts]
    memo = next(n for n in ast.walk(home) if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Subscript) and ast.unparse(t) == "st.session_state['_home_synth_cache']"
                        for t in n.targets))
    d = next(v for k, v in zip(memo.value.keys, memo.value.values)
             if isinstance(k, ast.Constant) and k.value == "date")
    assert ast.unparse(d) == "_sig_now.date().isoformat()"


def test_republisher_stamps_inside_its_atomic_block():
    fn = _func("_refresh_portfolio_cache_after_trade")
    src = ast.unparse(fn)
    # keeps an existing Home stamp; stamps now only when there is none (R3 C3)
    assert "home_currency.republish_stamp(st.session_state.get('_snapshot_stamp'), _now_et())" in src
    assert "home_currency.snapshot_stamp(" not in src
    assert "st.session_state.pop('_snapshot_expired_from', None)" in src
    # the stamp is assigned next to the atomic-commit writes, before the epoch bump
    # R7 C11: the outage branch also bumps (before its return), so "the bump" is the
    # first one AFTER the stamp: the success path's, not the outage branch's.
    assert "_bump_coord_epoch()" in src[src.index("republish_stamp"):]
    assert src.index("republish_stamp") > src.index("st.session_state['_portfolio_value']")


def test_not_loaded_state_names_why_through_not_loaded_reason():
    fn = _func("_render_portfolio_not_loaded")
    calls = _calls(fn)
    assert "home_currency.not_loaded_reason" in calls
    src = ast.unparse(fn)
    assert "_snapshot_expired_from" in src


# ═════════════ R3 C4 Memo currency wiring (AST on app.py, both ends) ═════════
def _parents():
    out = {}
    for p in ast.walk(_tree()):
        for c in ast.iter_child_nodes(p):
            out[c] = p
    return out


def _ancestors_in_body(node, parents):
    """The `If` ancestors whose BODY (not orelse) contains `node`."""
    out, cur = [], node
    while cur in parents:
        par = parents[cur]
        if isinstance(par, ast.If) and cur in par.body:
            out.append(par)
        cur = par
    return out


def _memo_state_assigns():
    return [n for n in ast.walk(_tree()) if isinstance(n, ast.Assign)
            and "home_currency.memo_state(" in ast.unparse(n.value)]


def test_memo_state_is_computed_from_the_memo_the_date_and_the_epoch():
    a = _memo_state_assigns()
    assert len(a) >= 3, "Summary Act Today, the thesis write and Signals each compute it"
    for n in a:
        src = ast.unparse(n.value)
        assert "st.session_state.get('_home_synth_cache')" in src
        assert "_today_et().isoformat()" in src
        assert "_coord_epoch()" in src


def test_thesis_save_sits_only_under_thesis_write_allowed():
    saves = [n for n in ast.walk(_tree()) if isinstance(n, ast.Call)
             and ast.unparse(n.func) == "db.save_portfolio_thesis"]
    assert len(saves) == 1
    par = _parents()
    guards = [i for i in _ancestors_in_body(saves[0], par)
              if "home_currency.thesis_write_allowed(" in ast.unparse(i.test)]
    assert guards, "db.save_portfolio_thesis( must be inside an if calling thesis_write_allowed("
    test_src = ast.unparse(guards[0].test)
    assert "_pth_this_week is not None" in test_src
    assert "_pth_already_written_this_week" in test_src


def test_thesis_write_inputs_are_the_memo_state_and_the_reduce_freshness():
    fn_calls = [n for n in ast.walk(_tree()) if isinstance(n, ast.Call)
                and ast.unparse(n.func) == "home_currency.thesis_write_allowed"]
    assert len(fn_calls) == 1
    assert [ast.unparse(a) for a in fn_calls[0].args] == ["_pth_memo_state", "_pth_reduce_fresh"]
    fresh = next(n for n in ast.walk(_tree()) if isinstance(n, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == "_pth_reduce_fresh" for t in n.targets))
    src = ast.unparse(fresh.value)
    assert "coord_freshness.classify(" in src and "'_reduce_calls'" in src
    assert "_coord_epoch()" in src and "coord_freshness.FRESH" in src


def test_unsaved_week_caption_is_shown_when_the_write_is_held_back():
    src = _tree_src()
    assert "This visit didn't save this week's portfolio record" in src


def _tree_src():
    return (ROOT / "app.py").read_text(encoding="utf-8")


def test_green_act_today_box_is_only_reachable_in_normal_mode():
    boxes = [n for n in ast.walk(_tree()) if isinstance(n, ast.With)
             and 'key="sm_act_clear"' in ast.unparse(n.items[0]).replace("'", '"')]
    assert len(boxes) == 1
    par = _parents()
    anc = _ancestors_in_body(boxes[0], par)
    assert any("_sm_act['mode']" in ast.unparse(i.test) and "'normal'" in ast.unparse(i.test)
               for i in anc), "sm_act_clear must sit under an if requiring _sm_act['mode'] == 'normal'"


def test_summary_act_today_branches_on_the_mode():
    # A6 C4: `stale_withhold.summary_act` decides the strip's mode; the memo state carries the
    # live holdings signature; the old pre-trade caveat line is gone (pinned in test_a6_c4_summary).
    src = _tree_src()
    assert "_sm_act = stale_withhold.summary_act(_sm_read)" in src
    assert "_sm_pre_trade = _sm_act[\"mode\"] == \"changed\"" in src
    assert "home_currency.summary_act_mode(" not in src
    assert "home_currency.pre_trade_line(" not in src
    assert "_sm_pre_trade" in src


def test_signals_applies_the_step_down_after_signals_head_and_before_rendering():
    assigns = [n for n in ast.walk(_tree()) if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "_sa_head" for t in n.targets)]
    by_src = {ast.unparse(n.value): n.lineno for n in assigns}
    head = by_src["sell_check_notice.signals_head(_sa_head, _sa_sc_items, _sa_bstate)"]
    down = by_src["home_currency.signals_step_down(_sa_head, _sa_memo_state)"]
    render = next(n.lineno for n in ast.walk(_tree()) if isinstance(n, ast.If)
                  and ast.unparse(n.test) == "_sa_head['kind'] == 'act'")
    assert head < down < render



# ── both-ends pins added after the Opus C4 review (NB3) ──────────────────────
def _ifs_with_test(src):
    return [n for n in ast.walk(_tree()) if isinstance(n, ast.If) and ast.unparse(n.test) == src]


def test_changed_book_line_is_shown_only_inside_if_mode_is_changed():
    # A6 C4: the withheld line sits under `if _sm_act['mode'] == 'changed'` (it replaced the
    # old pre-trade caveat that sat under `if _sm_pre_trade`).
    warns = [n for n in ast.walk(_tree()) if isinstance(n, ast.Call)
             and ast.unparse(n).startswith("st.warning(_sm_act['line'])")]
    assert len(warns) == 1
    anc = _ancestors_in_body(warns[0], _parents())
    assert any(ast.unparse(i.test) == "_sm_act['mode'] == 'changed'" for i in anc)


def test_zone4_green_no_protective_calls_is_the_else_of_elif_sm_pre_trade():
    (pre,) = _ifs_with_test("_sm_pre_trade")
    # A6 C10b: the "changed" reason comes from `stale_withhold.summary_card_reason`, not a literal.
    assert "summary_card_reason" in ast.unparse(pre.body[-1])
    assert "'changed'" in ast.unparse(pre.body[-1])
    assert "No decision" in ast.unparse(pre.body[-1])
    assert "No protective calls" not in ast.unparse(pre.body)
    assert "No protective calls" in ast.unparse(pre.orelse)
    # the green label appears nowhere else on the page
    greens = [n for n in ast.walk(_tree()) if isinstance(n, ast.Constant)
              and isinstance(n.value, str) and "No protective calls</div>" in n.value]
    assert len(greens) == 1


def test_signals_no_alerts_line_steps_down_before_rendering():
    assigns = [n for n in ast.walk(_tree()) if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "_sa_na" for t in n.targets)]
    src = [(ast.unparse(n.value), n.lineno) for n in assigns]
    note = next(l for v, l in src if v.startswith("sell_check_notice.no_alerts_note("))
    down = next(l for v, l in src
                if v == "home_currency.signals_no_alerts_step_down(_sa_na, _sa_memo_state)")
    render = next(n.lineno for n in ast.walk(_tree()) if isinstance(n, ast.Expr)
                  and "_sa_na['tone'] == 'success'" in ast.unparse(n))
    assert note < down < render

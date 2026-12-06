"""R3 CostOnlySig wiring pins (AST on app.py; no test imports app.py).

Home's Brief memo signature `_synth_sig` must carry the holdings INCLUDING Avg Cost
(`home_currency.holdings_signature`) and the coordination epoch (`_coord_epoch()`), so a
cost-basis-only correction or any republish misses the memo. The Summary Scorecard's cache
key must be the journal signature, not (row count, max id), which an edited trade does not move.
"""
import ast
from pathlib import Path

import pytest
from tests._ast_cache import parse_file_cached

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
_TREE = None


def _tree() -> ast.Module:
    global _TREE
    if _TREE is None:
        _TREE = parse_file_cached(ROOT / "app.py")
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
    assert src.index("republish_stamp") < src.index("_bump_coord_epoch()")
    assert src.index("republish_stamp") > src.index("st.session_state['_portfolio_value']")


def test_not_loaded_state_names_why_through_not_loaded_reason():
    fn = _func("_render_portfolio_not_loaded")
    calls = _calls(fn)
    assert "home_currency.not_loaded_reason" in calls
    src = ast.unparse(fn)
    assert "_snapshot_expired_from" in src

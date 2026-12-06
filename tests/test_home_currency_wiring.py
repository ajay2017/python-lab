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

"""S-D C4 (00)/(0), seen live 2026-10-20: two Analysis sentences that
contradicted the page for a held name.

(00) the "Already held" box advised "consider reduced add-on size" right above
"➕ No add call today" -- first made conditional on the held-add verdict, then (Option B C2,
#26) removed: the earnings date stays as a fact, the add decision is the add box.
(0) a held name 🏠 Home couldn't price, on a Sell verdict, read "Not in your
portfolio — nothing to sell" -- an unpriced holding IS held.
"""
import ast
from pathlib import Path

from tests._ast_cache import shared_tree

_APP = Path(__file__).resolve().parent.parent / "app.py"


def _str_consts(node):
    return [n.value for n in ast.walk(node)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def _names(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def test_no_add_on_earnings_advice_remains():
    # Option B C2 (#26): the held "Already held" box once advised "consider reduced add-on
    # size" on an add call. The add decision is the add box (Grow Today's call); this line
    # keeps the earnings date as a fact, with no advice verb and no add flag of its own.
    src = _APP.read_text(encoding="utf-8")
    page = src[src.index('elif page == "📈 Analysis":'):]
    page = page[:page.index("\nelif page == ", 10)]    # the Analysis page, not the User Guide
    assert "add-on size" not in page and "consider reduced add-on" not in page
    assert "_earn_is_add" not in _names(shared_tree(_APP))
    # the date itself is still printed on the held box
    assert 'f" Earnings in **{_earn_d} days** ({_earn_str})."' in page


def test_unpriced_holding_never_reads_nothing_to_sell():
    tree = shared_tree(_APP)
    ifs = [n for n in ast.walk(tree) if isinstance(n, ast.If)
           and any("nothing to sell" in s for s in _str_consts(n))
           and isinstance(n.test, ast.Compare) and isinstance(n.test.ops[0], ast.In)
           and _names(n.test.comparators[0]) == {"_an_unpriced"}]
    assert len(ifs) == 1, "the 'nothing to sell' caption must be gated on _an_unpriced"
    node = ifs[0]
    assert not any("nothing to sell" in s for s in _str_consts(ast.Module(body=node.body, type_ignores=[])))
    assert any("Trade Journal" in s for s in _str_consts(ast.Module(body=node.body, type_ignores=[])))
    assert any("nothing to sell" in s for s in _str_consts(ast.Module(body=node.orelse, type_ignores=[])))
    assert sum("nothing to sell" in s for s in _str_consts(tree)) == 1

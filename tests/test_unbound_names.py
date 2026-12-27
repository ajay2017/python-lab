"""No name is read that is bound nowhere in its file (XcheckLiveTolUnbound, 2026-12-27).

XcheckBuyHold C2 (b1d16298, 2026-12-25) used `DATA_XCHECK_LIVE_TOL_PCT` in 📈 Analysis's
price-dispute banner without importing it. py_compile and every text pin passed, but the first
live-gap dispute on 📈 Analysis during market hours would have raised NameError instead of
showing the hold. This test fails on the whole class: a name loaded in app.py, cron_runner.py or a
stock_analyzer module that no import, assignment, def, class, argument, except / with / for target,
global or match pattern in the same file ever binds.

It is deliberately coarse (one set of bound names per file, not per scope): it cannot prove a name
is bound where it is used, only catch a name bound NOWHERE, which is the class that shipped.
"""
import ast
import builtins
from pathlib import Path

from tests._ast_cache import shared_tree

ROOT = Path(__file__).resolve().parent.parent
_DUNDERS = {"__file__", "__name__", "__builtins__", "__doc__", "__spec__", "__loader__",
            "__package__", "__path__", "__annotations__", "__dict__", "__class__"}


def _never_bound(tree: ast.AST) -> dict:
    bound = set(dir(builtins)) | _DUNDERS
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            bound.add(n.id)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                bound.add((a.asname or a.name).split(".")[0])
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(n.name)
        elif isinstance(n, ast.arg):
            bound.add(n.arg)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            bound.add(n.name)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            bound.update(n.names)
        elif isinstance(n, ast.MatchAs) and n.name:
            bound.add(n.name)
        elif isinstance(n, ast.MatchStar) and n.name:
            bound.add(n.name)
        elif isinstance(n, ast.MatchMapping) and n.rest:
            bound.add(n.rest)
    out: dict = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in bound:
            out.setdefault(n.id, []).append(n.lineno)
    return out


def _files():
    yield ROOT / "app.py"
    yield ROOT / "cron_runner.py"
    yield from sorted((ROOT / "stock_analyzer").glob("*.py"))


def test_no_name_is_read_that_its_file_never_binds():
    bad = {}
    for path in _files():
        tree = shared_tree(path) if path.name == "app.py" else ast.parse(
            path.read_text(encoding="utf-8"), filename=str(path))
        hits = _never_bound(tree)
        if hits:
            bad[str(path.relative_to(ROOT))] = {k: v[:5] for k, v in sorted(hits.items())}
    assert not bad, f"names read but bound nowhere in their file (a NameError when run): {bad}"


def test_the_scan_catches_a_missing_import():
    # control: the exact shape that shipped (a constant used, its import missing)
    tree = ast.parse("from m import A_TOL\n\ndef f(r):\n    return g(r, A_TOL, B_TOL)\n")
    assert set(_never_bound(tree)) == {"g", "B_TOL"}

"""R3 C2 RegistryGaps wiring pins (AST on app.py; no test imports app.py).

`_earnings_posture_alerts_cache` is produced by 🔔 Catalyst Watch (inside
`_render_holdings_earnings`), registered under producer "catalyst_watch" in
coord_freshness. Both ends are pinned: the registry names the producer (tests in
test_coord_freshness.py) and the producer stamps its keys right after the write here.
"""
import ast
from pathlib import Path

import pytest
from tests._ast_cache import parse_file_cached

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent


def _func(name):
    tree = parse_file_cached(ROOT / "app.py")
    hits = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name]
    assert len(hits) == 1, name
    return hits[0]


def _writes_key(node, key):
    return (isinstance(node, ast.Assign) and any(
        isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant)
        and t.slice.value == key for t in node.targets))


def _stamps_producer(node, producer):
    if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)):
        return False
    call = node.value
    if not (isinstance(call.func, ast.Name) and call.func.id == "_stamp_coord" and call.args):
        return False
    arg = call.args[0]
    return (isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute)
            and arg.func.attr == "keys_for_producer" and arg.args
            and isinstance(arg.args[0], ast.Constant) and arg.args[0].value == producer)


def test_catalyst_watch_stamps_the_earnings_badge_cache_after_writing_it():
    body = _func("_render_holdings_earnings").body
    w = [i for i, n in enumerate(body) if _writes_key(n, "_earnings_posture_alerts_cache")]
    s = [i for i, n in enumerate(body) if _stamps_producer(n, "catalyst_watch")]
    assert len(w) == 1 and len(s) == 1
    assert s[0] > w[0], "the stamp must follow the write it vouches for"

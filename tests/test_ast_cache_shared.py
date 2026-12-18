"""Guard tests for tests/_ast_cache.shared_tree (one read-only tree per process).

See the module docstring in tests/_ast_cache.py for why: 26 test modules held
their own ~83 MB app.py tree for the whole run, ~11 GB at -n 5 (2026-12-18).
"""
import ast
import re
from pathlib import Path

import pytest

from tests import _ast_cache

pytestmark = pytest.mark.fast

_TESTS = Path(__file__).resolve().parent


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """Private on-disk cache dir and a private shared-tree registry, so these
    tests never touch (or fail the session-finish check over) real entries."""
    monkeypatch.setattr(_ast_cache, "_cache_dir", lambda: tmp_path / "cache")
    monkeypatch.setattr(_ast_cache, "_MEMO", {})
    monkeypatch.setattr(_ast_cache, "_SHARED", {})
    return tmp_path


def _write(p: Path, text: str) -> Path:
    p.write_text(text, encoding="utf-8")
    return p


def test_shared_tree_returns_the_same_object_every_call(isolated):
    p = _write(isolated / "mod.py", "x = 1\n\ndef f():\n    return x\n")
    a = _ast_cache.shared_tree(p)
    assert isinstance(a, ast.Module)
    assert _ast_cache.shared_tree(p) is a
    assert _ast_cache.shared_tree(str(p)) is a          # str path, same file


def test_a_different_file_gets_a_different_tree(isolated):
    a = _ast_cache.shared_tree(_write(isolated / "a.py", "x = 1\n"))
    b = _ast_cache.shared_tree(_write(isolated / "b.py", "x = 1\n"))
    assert a is not b


def test_parse_file_cached_still_returns_a_fresh_tree(isolated):
    p = _write(isolated / "mod.py", "x = 1\n")
    shared = _ast_cache.shared_tree(p)
    assert _ast_cache.parse_file_cached(p) is not shared
    assert _ast_cache.parse_file_cached(p) is not _ast_cache.parse_file_cached(p)


def test_a_content_change_builds_a_new_tree_and_drops_the_old_entry(isolated):
    p = _write(isolated / "mod.py", "x = 1\n")
    old = _ast_cache.shared_tree(p)
    _write(p, "x = 2\ny = 3\n")
    new = _ast_cache.shared_tree(p)
    assert new is not old and len(new.body) == 2
    assert _ast_cache.shared_tree(p) is new
    assert len(_ast_cache._SHARED) == 1                  # the stale entry is gone


def test_verify_is_clean_for_an_untouched_tree(isolated):
    _ast_cache.shared_tree(_write(isolated / "mod.py", "def f(a):\n    return a + 1\n"))
    assert _ast_cache.verify_shared_trees() == []


@pytest.mark.parametrize("mutate", [
    lambda t: t.body.pop(),                                         # drop a statement
    lambda t: setattr(t.body[0], "name", "renamed"),                # rename an identifier
    lambda t: setattr(t.body[0].body[0].value, "value", 99),        # change a constant
    lambda t: t.body.reverse(),                                     # reorder
], ids=["pop", "rename", "constant", "reorder"])
def test_verify_flags_a_mutated_tree(isolated, mutate):
    p = _write(isolated / "mut.py", "def f():\n    return 1\n\ndef g():\n    return 2\n")
    tree = _ast_cache.shared_tree(p)
    assert _ast_cache.verify_shared_trees() == []
    mutate(tree)
    assert _ast_cache.verify_shared_trees() == [str(p.resolve())]
    # the `isolated` fixture swaps _SHARED back at teardown, so the deliberately
    # mutated entry never reaches conftest's session-finish check


def test_an_idempotent_parent_annotation_is_not_a_change(isolated):
    """Several wiring tests annotate `node._parent` on the shared app.py tree;
    that adds a non-field attribute and is deliberately not flagged."""
    tree = _ast_cache.shared_tree(_write(isolated / "mod.py", "def f():\n    return 1\n"))
    for n in ast.walk(tree):
        for c in ast.iter_child_nodes(n):
            c._parent = n
    assert _ast_cache.verify_shared_trees() == []


# A module-level `NAME = parse_file_cached(...)` keeps a private ~83 MB tree
# resident for the whole run in every xdist worker. The allow-list is empty:
# use shared_tree(...) at module level.
_MODULE_LEVEL_PARSE = re.compile(r"^[A-Za-z_]\w*\s*(?::[^=]+)?=\s*(?:\w+\.)*parse_file_cached\(")


def test_no_module_level_private_tree_remains():
    offenders = []
    for f in sorted(_TESTS.glob("*.py")):
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if _MODULE_LEVEL_PARSE.match(line):
                offenders.append(f"{f.name}:{i}: {line.strip()}")
    assert not offenders, (
        "module-level parse_file_cached(...) holds a private tree per worker; "
        "use tests._ast_cache.shared_tree:\n" + "\n".join(offenders))


def test_the_module_level_scan_itself_catches_the_pattern():
    assert _MODULE_LEVEL_PARSE.match('_TREE = parse_file_cached(_APP)')
    assert _MODULE_LEVEL_PARSE.match('TREE = _ast_cache.parse_file_cached(ROOT / "app.py")')
    assert not _MODULE_LEVEL_PARSE.match('    tree = parse_file_cached(_APP)')      # function level
    assert not _MODULE_LEVEL_PARSE.match('_TREE = shared_tree(_APP)')

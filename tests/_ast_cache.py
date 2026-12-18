"""Shared, on-disk cache of parsed ASTs for the test suite (test-only).

Why: ``ast.parse`` of app.py (~2.7 MB, ~47K lines) costs ~15s idle and 40-90s
under xdist load, and ~19 test files each parsed it independently, so ~37 of
the 40 slowest tests were just that parse (suite 281s wall vs a 450s hook
timeout). Unpickling the same tree takes ~0.4s.

Two entry points:
* ``parse_file_cached(path)`` -- a FRESH, private tree on every call. Use it
  for any test that mutates the tree (or that you are unsure about).
* ``shared_tree(path)`` -- ONE read-only tree per (path, content) per process.
  One parsed app.py tree is ~83 MB; 26 test modules held their own at module
  level, so each xdist worker held ~2.2 GB for the whole run (2026-12-18: ~11 GB
  at -n 5 on a 15.5 GB laptop, paging; a 1 s test took 373 s). The shared tree
  is built once, then gc-frozen so later collections do not walk it.
  conftest's pytest_sessionfinish calls ``verify_shared_trees()`` and fails the
  run if any shared tree was changed.

Guarantees:
* Key = sha256(file bytes + sys.version + _CACHE_VERSION): any content change
  (mutation tests, another snapshot, an edit) or a Python upgrade misses and
  re-parses -- a stale tree is never served.
* ``parse_file_cached`` returns a FRESH tree (unpickled from bytes), never a
  shared mutable object. An in-process memo holds pickled BYTES, not trees.
* ``shared_tree`` returns THE SAME object on every call while the file content
  is unchanged; READ-ONLY by contract, checked by a structural fingerprint.
* The cache is only an optimisation: any lock/IO/pickle error or timeout falls
  back to a plain ``ast.parse`` of the same source.
"""
from __future__ import annotations

import ast
import gc
import hashlib
import os
import pickle
import re
import sys
import tempfile
import time
from pathlib import Path

_CACHE_VERSION = 1
_WAIT_S = 120.0
_STALE_LOCK_S = 180.0
_POLL_S = 0.1

_MEMO: dict[str, bytes] = {}


def _cache_dir() -> Path:
    return Path(tempfile.gettempdir()) / "drishta-test-ast-cache"


def _plain_parse(raw: bytes, path: Path) -> ast.Module:
    return ast.parse(raw.decode("utf-8-sig"), filename=str(path))



def _key(raw: bytes) -> str:
    h = hashlib.sha256()
    h.update(raw)
    h.update(sys.version.encode())
    h.update(str(_CACHE_VERSION).encode())
    return h.hexdigest()[:32]


def _cache_file(path: Path, key: str) -> Path:
    return _cache_dir() / f"{path.name}-{key}.pkl"


def warm(paths) -> list[str]:
    """Fill the on-disk cache for ``paths`` that have no entry yet; return
    the names parsed.

    Called once from conftest's pytest_configure in the xdist CONTROLLER,
    before any worker starts. Why: a cold app.py parse takes ~37 s idle and
    far longer under 8-worker load; waiters give up after _WAIT_S and each
    parse it themselves, so several 3 MB parses ran at once and paged the
    laptop (one 1.7 s test measured 594 s in the 2026-11-27 snapshot run).
    Warmed first, every worker only unpickles (~1 s). Best effort: any error
    leaves the old per-worker path in place.
    """
    done = []
    for p in paths:
        try:
            p = Path(p)
            if not p.is_file() or _cache_file(p, _key(p.read_bytes())).exists():
                continue
            parse_file_cached(p)
            done.append(p.name)
        except Exception:
            continue
    return done


def prune(max_age_days: float = 7.0) -> int:
    """Delete cache entries not written for ``max_age_days``; return the count.

    Every app.py edit adds a ~9 MB pickle, so the folder had grown to 1.5 GB
    (161 app.py versions) by 2026-11-27. A pruned entry that is still wanted
    only costs one re-parse. Best effort.
    """
    n = 0
    try:
        cutoff = time.time() - max_age_days * 86400
        for f in _cache_dir().glob("*.pkl"):
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
                    n += 1
            except OSError:
                continue
    except Exception:
        pass
    return n


def parse_file_cached(path) -> ast.Module:
    """Return a fresh ``ast.Module`` for ``path``, via the on-disk cache."""
    path = Path(path)
    raw = path.read_bytes()
    try:
        key = _key(raw)
    except Exception:
        return _plain_parse(raw, path)

    memo = _MEMO.get(key)
    if memo is not None:
        try:
            return pickle.loads(memo)
        except Exception:
            _MEMO.pop(key, None)

    try:
        cdir = _cache_dir()
        cache_file = _cache_file(path, key)
        lock_file = cdir / f"{path.name}-{key}.lock"

        def _try_load():
            try:
                data = cache_file.read_bytes()
                tree = pickle.loads(data)
            except Exception:
                return None
            _MEMO[key] = data
            return tree

        tree = _try_load()
        if tree is not None:
            return tree

        cdir.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + _WAIT_S
        while True:
            try:
                fd = os.open(str(lock_file), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                tree = _try_load()
                if tree is not None:
                    return tree
                try:
                    if time.time() - lock_file.stat().st_mtime > _STALE_LOCK_S:
                        os.unlink(str(lock_file))
                        continue
                except OSError:
                    continue  # lock vanished; retry acquiring
                if time.monotonic() > deadline:
                    return _plain_parse(raw, path)
                time.sleep(_POLL_S)
                continue
            break
        try:
            os.close(fd)
            tree = _try_load()  # another worker may have filled it
            if tree is not None:
                return tree
            tree = _plain_parse(raw, path)
            data = pickle.dumps(tree, protocol=pickle.HIGHEST_PROTOCOL)
            tmp = cdir / f"{cache_file.name}.{os.getpid()}.tmp"
            try:
                tmp.write_bytes(data)
                os.replace(str(tmp), str(cache_file))
            finally:
                try:
                    tmp.unlink()
                except OSError:
                    pass
            _MEMO[key] = data
            return pickle.loads(data)
        finally:
            try:
                os.unlink(str(lock_file))
            except OSError:
                pass
    except Exception:
        return _plain_parse(raw, path)


# --- shared_tree: one read-only tree per (path, content) per process ----------
# resolved path -> (content key, tree, fingerprint at build time)
_SHARED: dict[str, tuple[str, ast.Module, tuple[int, str]]] = {}


def _fingerprint(tree: ast.AST) -> tuple[int, str]:
    """Structural fingerprint: (node count, hash of every node's type, lineno,
    col_offset, scalar field values and list lengths, in traversal order).

    Catches the edits a test could plausibly make to a shared tree -- dropping
    or reordering a body, renaming an identifier, changing a constant, swapping
    a child. It deliberately ignores non-field attributes, so an idempotent
    ``node._parent = ...`` annotation is not a change. ~0.7 s for app.py (288k
    nodes), against ~30 s for a full ``ast.dump`` hash.
    """
    h = hashlib.blake2b(digest_size=16)
    upd = h.update
    n = 0
    stack = [tree]
    while stack:
        node = stack.pop()
        n += 1
        parts = [type(node).__name__, getattr(node, "lineno", 0), getattr(node, "col_offset", 0)]
        for f in node._fields:
            v = getattr(node, f, None)
            if isinstance(v, list):
                parts.append(len(v))
                stack.extend(c for c in v if isinstance(c, ast.AST))
            elif isinstance(v, ast.AST):
                stack.append(v)
            else:
                parts.append(v)
        upd(repr(parts).encode())
    return n, h.hexdigest()


def shared_tree(path) -> ast.Module:
    """Return THE SAME ``ast.Module`` for ``path`` on every call (per process).

    READ-ONLY by contract: a test that mutates a tree (``NodeTransformer``,
    ``node.body = ...``, ``fix_missing_locations`` on a tree it built from the
    nodes, ...) must call ``parse_file_cached`` for a private copy instead.
    ``verify_shared_trees()`` (run from conftest's pytest_sessionfinish) fails
    the run when a shared tree no longer matches its build-time fingerprint.

    Built through ``parse_file_cached`` (the on-disk cache / ``warm`` still
    apply). If the file's content changes, a new tree replaces the old entry.
    After a build the heap is gc-frozen so the permanent tree is never walked
    by later collections (best effort).
    """
    path = Path(path)
    raw = path.read_bytes()
    rp = str(path.resolve())
    try:
        key = _key(raw)
    except Exception:
        return parse_file_cached(path)   # no key: cannot memoise safely
    hit = _SHARED.get(rp)
    if hit is not None and hit[0] == key:
        return hit[1]
    _SHARED.pop(rp, None)                 # content changed: drop the old tree
    tree = parse_file_cached(path)
    try:
        fp = _fingerprint(tree)
    except Exception:
        fp = (-1, "")
    _SHARED[rp] = (key, tree, fp)
    try:
        gc.collect()
        gc.freeze()
    except Exception:
        pass
    return tree


def verify_shared_trees() -> list[str]:
    """Return the resolved paths whose shared tree changed since it was built."""
    changed = []
    for rp, (_key_, tree, fp) in list(_SHARED.items()):
        if fp == (-1, ""):
            continue
        try:
            if _fingerprint(tree) != fp:
                changed.append(rp)
        except Exception:
            changed.append(rp)
    return changed


# --- source_segment: ast.get_source_segment without re-splitting per call -----
# The stdlib splits the WHOLE source into lines on every call; in a loop over
# app.py (~49K lines) that is minutes. Same splitter and byte-offset slicing as
# scripts/check_antipatterns.py::_Visitor._source_segment (padded=False).
_LINE_RE = re.compile(r"(.*?(?:\r\n|\n|\r|$))")
_LINES_MEMO: dict[int, tuple[str, list[str]]] = {}


def _split_lines(src: str) -> list[str]:
    hit = _LINES_MEMO.get(id(src))
    if hit is not None and hit[0] is src:  # id reuse after GC can never match
        return hit[1]
    lines = [m[0] for m in _LINE_RE.finditer(src)]
    if len(_LINES_MEMO) > 8:
        _LINES_MEMO.clear()
    _LINES_MEMO[id(src)] = (src, lines)
    return lines


def source_segment(src: str, node) -> str | None:
    """Same result as ``ast.get_source_segment(src, node)`` (padded=False)."""
    start = getattr(node, "lineno", None)
    end = getattr(node, "end_lineno", None)
    col = getattr(node, "col_offset", None)
    end_col = getattr(node, "end_col_offset", None)
    if start is None or end is None or col is None or end_col is None:
        return None
    lineno, end_lineno = start - 1, end - 1
    lines = _split_lines(src)
    if end_lineno == lineno:
        return lines[lineno].encode()[col:end_col].decode()
    first = lines[lineno].encode()[col:].decode()
    last = lines[end_lineno].encode()[:end_col].decode()
    return first + "".join(lines[lineno + 1:end_lineno]) + last

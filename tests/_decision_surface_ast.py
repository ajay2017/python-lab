"""The ONE extractor for the decision-consistency Phase 1 ratchet (test-only helper).

Spec: docs/plans/decision-consistency.md (Phase 1; spec_v2 sections 5.1-5.4 with the v2.1 / v2.2
folds, F7: this module is the only extractor; `scripts/decision_surface_scan.py` imports it, so
the baseline the script writes is exactly what the test reads).

Pure stdlib (`ast`, `re`, `dataclasses`, `collections`). The extractor imports no streamlit and
no `stock_analyzer` module, and it never imports app.py: it only reads a parsed tree. The ratchet
section at the bottom (D2) reads the registry `stock_analyzer.decision_surfaces` (pure data,
stdlib only) for its role / status names, and nothing else.

Hard rules kept here:
* It never mutates a tree. `tests/_ast_cache.shared_tree` hands out ONE read-only app.py tree
  per process and fails the run if it changes, so parent / scope / anchor maps live in our own
  objects keyed by node identity, never as attributes on a node.
* Every public function is one linear walk of the tree (an iterative stack walk, no per-node
  re-walk), because app.py is ~3 MB. Per-tree work is cached inside a call, never in a module
  global keyed by tree identity.

Vocabulary:
* An ANCHOR is a "/"-joined path of elements `page:<label>`, `with:<Name>`, `def:<name>`; "" is
  code under no page branch and outside any def (sidebar, module level).
* A module-level def called from exactly one distinct anchor takes that anchor as its base
  (transitively); a def with zero or two-plus distinct caller anchors, or in a cycle, has the
  base `def:<name>`.
"""
from __future__ import annotations

import ast
import operator
import re
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

# ── public records ────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Lit:
    anchor: str
    text: str
    lineno: int


@dataclass(frozen=True)
class Call:
    anchor: str
    callee: str
    lineno: int


@dataclass(frozen=True)
class GetattrUse:
    anchor: str
    module: str
    lineno: int


@dataclass(frozen=True, order=True)
class BaselineLine:
    leg: str
    key: str
    count: int
    rows: str


# ── phrase patterns (spec 5.2 as widened by F5; all IGNORECASE) ───────────────────────────────

_PATTERN_SRC: dict[str, str] = {
    "s1": r"\b(sell|trim|buy|add|reduce|exit)\s+(?:by\s+|about\s+|~\s*|≈\s*)?(?:\{\}|\d+\b|all\b|half\b)",
    "s2": r"\b(trim|reduce) to\s*≈?\s*(?:\{\}|\d+(?:\.\d+)?)\s*%",
    "s3": r"\breduce\s+(?:\{\}|\d+(?:\.\d+)?)\s*%",
    "w1": r"\b(sell|trim|reduce|exit)\b[^.]{0,30}\bbefore (the|earnings|release)\b",
    "w2": r"\b(buy|add|sell|trim|exit)( it)? (today|now)\b",
    "w3": r"\benter now\b",
    "a1": r"\b(consider|recommend)(s|ed)? (trimming|selling|adding|buying|reducing|taking|exiting)\b",
    "a2": r"\bbest practice would\b",
    "h1": r"\bhold (your|current|full|the)\b",
    "h2": r"\bhold\s*[—–-]",
    "h3": r"\bno (pre-event )?action (needed|required)\b",
    "h4": r"\bacceptable at current size\b",
    "h5": r"\b(do not|don't) (sell|trim|react)\b",
    "h6": r"\bworth the wait\b",
    "h7": r"\bhold (and|through|until|off)\b",
    "h8": r"\bwait (for|until)\b",
    "p1": r"\breallocate to\b",
    "p2": r"\bsuggested size\b",
    "d1": r"\bneither reading overrides\b",
    "d2": r"\brather than resolved\b",
    "d3": r"\bdiagnostic only\b",
    "d4": r"\bsecond opinion\b",
    "d5": r"\brecommendation (above )?(stands|is unchanged)\b",
    "d6": r"\bnot a directive\b",
    "d7": r"\bdoes not change any recommendation\b",
    "d8": r"\bcontext only\b",
}
PATTERNS: dict[str, re.Pattern] = {k: re.compile(v, re.IGNORECASE) for k, v in _PATTERN_SRC.items()}
_PID_ORDER = sorted(PATTERNS)

_WS = re.compile(r"\s+")
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+")
_FIELD = re.compile(r"\{[^{}]*\}")


def phrase_hits(text: str) -> list[tuple[str, str]]:
    """[(pattern_id, segment)] ordered by id then position; one entry per match.

    The segment is the whitespace-collapsed sentence holding the match start.
    """
    t = _WS.sub(" ", text).strip()
    if not t:
        return []
    out: list[tuple[str, str]] = []
    starts: list[int] | None = None
    ends: list[int] = []
    for pid in _PID_ORDER:
        for m in PATTERNS[pid].finditer(t):
            if starts is None:
                splits = list(_SENT_SPLIT.finditer(t))
                starts = [0] + [s.end() for s in splits]
                ends = [s.start() for s in splits] + [len(t)]
            i = bisect_right(starts, m.start()) - 1
            out.append((pid, t[starts[i]:ends[i]].strip()))
    return out


def under_prefix(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


def l2_key_str(key: tuple) -> str:
    return "|".join(str(p) for p in key)


# ── scopes, contexts, the one walk ────────────────────────────────────────────────────────────


class _Scope:
    """A binding scope (module / def / class) or a page branch (imports only).

    `bscope` is the scope that owns plain name bindings: itself, except a page branch, whose
    names bind in the enclosing scope (page branches share the module namespace).
    """
    __slots__ = ("kind", "parent", "imports", "locals", "bscope")

    def __init__(self, kind: str, parent: "_Scope | None") -> None:
        self.kind = kind
        self.parent = parent
        self.imports: dict[str, str | None] = {}
        if kind == "page":
            self.locals = None
            self.bscope = parent.bscope  # type: ignore[union-attr]
        else:
            self.locals: set[str] = set()
            self.bscope = self


class _Ctx:
    """Where a node sits: anchor pieces, scope, qualname and literal-skip flags (immutable use)."""
    __slots__ = ("owner", "elems", "scope", "page", "qual", "exempt", "nolit")

    def __init__(self, owner, elems, scope, page, qual, exempt, nolit) -> None:
        self.owner = owner      # module-level def name whose body this is, else None
        self.elems = elems      # tuple of anchor elements, relative to the owner's base
        self.scope = scope
        self.page = page        # innermost page label, else None
        self.qual = qual        # enclosing function qualname ("" at module level)
        self.exempt = exempt
        self.nolit = nolit

    def with_(self, **kw) -> "_Ctx":
        c = _Ctx(self.owner, self.elems, self.scope, self.page, self.qual, self.exempt, self.nolit)
        for k, v in kw.items():
            setattr(c, k, v)
        return c


class _Index:
    """Everything one walk records."""

    def __init__(self) -> None:
        self.mod_scope = _Scope("module", None)
        self.lits: list[tuple[int, int, str, _Ctx]] = []
        self.calls: list[tuple[ast.Call, _Ctx]] = []
        self.name_calls: list[tuple[ast.Call, _Ctx]] = []
        self.loads: dict[str, list[tuple[ast.Name, _Ctx]]] = defaultdict(list)
        self.assigns: list[tuple[list, ast.AST, _Ctx]] = []
        self.fors: list[tuple[ast.AST, ast.AST, _Ctx]] = []
        self.cache_reads: list[tuple[str, _Ctx]] = []
        self.goo: list[tuple[ast.Call, _Ctx]] = []
        self.withs: list[tuple[str, list[str]]] = []
        self.module_defs: dict[str, list[tuple[ast.AST, _Scope]]] = {}
        self.all_defs: list[tuple[ast.AST, _Scope, _Scope]] = []  # (def, its scope, binding scope)


_NOCHILD = frozenset(
    c for c in vars(ast).values()
    if isinstance(c, type) and issubclass(c, (ast.expr_context, ast.operator, ast.boolop,
                                              ast.unaryop, ast.cmpop)))
_LOGGER_ROOTS = frozenset({"_log", "log", "logger", "logging"})
_POS = operator.itemgetter(0, 1)


def _page_label(test: ast.AST) -> str | None:
    """The label of an exact `page == "<label>"` test, else None."""
    if (type(test) is ast.Compare and len(test.ops) == 1 and type(test.ops[0]) is ast.Eq
            and type(test.left) is ast.Name and test.left.id == "page"):
        c = test.comparators[0]
        if type(c) is ast.Constant and type(c.value) is str:
            return c.value
    return None


# `st` is the streamlit module, never a tab or placeholder: `with st.container(key=…):` is a layout
# wrapper, and keying it would re-key every baseline line under it on a pure layout edit (lead, D0 review).
_WITH_SKIP_NAMES = frozenset({"st"})


def _with_name(expr: ast.AST) -> str | None:
    """`with _tab:` -> "_tab"; `with _ph.container():` -> "_ph"; anything else -> None."""
    if type(expr) is ast.Name:
        return None if expr.id in _WITH_SKIP_NAMES else expr.id
    if type(expr) is ast.Call:
        f = expr.func
        if (type(f) is ast.Attribute and f.attr == "container" and type(f.value) is ast.Name
                and f.value.id not in _WITH_SKIP_NAMES):
            return f.value.id
    return None


def _is_session_state(n: ast.AST) -> bool:
    return (type(n) is ast.Attribute and n.attr == "session_state"
            and type(n.value) is ast.Name and n.value.id == "st")


def _is_logger_call(f: ast.AST) -> bool:
    if type(f) is ast.Name:
        return f.id == "print"
    return (type(f) is ast.Attribute and type(f.value) is ast.Name
            and f.value.id in _LOGGER_ROOTS)


def _arg_names(a: ast.arguments) -> list[str]:
    names = [x.arg for x in a.posonlyargs] + [x.arg for x in a.args] + [x.arg for x in a.kwonlyargs]
    if a.vararg:
        names.append(a.vararg.arg)
    if a.kwarg:
        names.append(a.kwarg.arg)
    return names


def _docstring_id(body: list) -> int | None:
    if body:
        s = body[0]
        if (type(s) is ast.Expr and type(s.value) is ast.Constant
                and type(s.value.value) is str):
            return id(s.value)
    return None


def _str_operand_ids(v: ast.AST, out: set[int]) -> None:
    """Ids of the str Constants / JoinedStrs that are the value, or `+` operands (recursively)."""
    t = type(v)
    if t is ast.JoinedStr or (t is ast.Constant and type(v.value) is str):
        out.add(id(v))
    elif t is ast.BinOp and type(v.op) is ast.Add:
        _str_operand_ids(v.left, out)
        _str_operand_ids(v.right, out)


def _module_dotted(file: str) -> str:
    f = file[:-3] if file.endswith(".py") else file
    return f.replace("\\", "/").replace("/", ".")


def _walk(tree: ast.Module, *, app: bool, file: str, dv: bool = False,
          exempt_funcs: frozenset = frozenset(), prompt_constants: frozenset = frozenset(),
          skip_logger: bool = False) -> _Index:
    idx = _Index()
    modname = _module_dotted(file)
    skip: set[int] = set()
    if prompt_constants:
        for st in tree.body:
            tg = None
            if type(st) is ast.Assign and len(st.targets) == 1:
                tg, val = st.targets[0], st.value
            elif type(st) is ast.AnnAssign and st.value is not None:
                tg, val = st.target, st.value
            if tg is not None and type(tg) is ast.Name and f"{modname}.{tg.id}" in prompt_constants:
                _str_operand_ids(val, skip)
    pkg_parts = file.replace("\\", "/").split("/")[:-1]

    root = _Ctx(None, (), idx.mod_scope, None, "", False, False)
    stack: list[tuple[ast.AST, _Ctx]] = [(tree, root)]
    pop = stack.pop
    push = stack.append
    children = ast.iter_child_nodes
    lits, calls, loads = idx.lits, idx.calls, idx.loads
    A = ast

    while stack:
        node, ctx = pop()
        t = type(node)
        if t is A.Name:
            if type(node.ctx) is A.Load:
                if dv:
                    loads[node.id].append((node, ctx))
            else:
                ctx.scope.bscope.locals.add(node.id)
            continue
        if t is A.Constant:
            v = node.value
            if type(v) is str and not ctx.nolit and not ctx.exempt and id(node) not in skip:
                lits.append((node.lineno, node.col_offset, _FIELD.sub("{}", v), ctx))
            continue
        if t in _NOCHILD:
            continue
        if t is A.Attribute:
            push((node.value, ctx))
            continue
        if t is A.JoinedStr:
            if not ctx.nolit and not ctx.exempt and id(node) not in skip:
                parts = [p.value if type(p) is A.Constant else "{}" for p in node.values]
                lits.append((node.lineno, node.col_offset, "".join(parts), ctx))
            for p in node.values:
                if type(p) is A.FormattedValue:
                    push((p.value, ctx))
            continue
        if t is A.Call:
            calls.append((node, ctx))
            f = node.func
            args = node.args
            if type(f) is A.Name:
                idx.name_calls.append((node, ctx))
            elif (type(f) is A.Attribute and f.attr == "get" and args
                    and _is_session_state(f.value)):
                a0 = args[0]
                if type(a0) is A.Constant and type(a0.value) is str:
                    idx.cache_reads.append((a0.value, ctx))
            if dv and len(args) >= 2:
                a1 = args[1]
                if type(a1) is A.Constant and type(a1.value) is str:
                    idx.goo.append((node, ctx))
            sub = ctx.with_(nolit=True) if (skip_logger and _is_logger_call(f)) else ctx
            push((f, ctx))
            for a in args:
                push((a, sub))
            for k in node.keywords:
                push((k.value, sub))
            continue
        if t is A.Subscript:
            if type(node.ctx) is A.Load and _is_session_state(node.value):
                sl = node.slice
                if type(sl) is A.Constant and type(sl.value) is str:
                    idx.cache_reads.append((sl.value, ctx))
            push((node.value, ctx))
            push((node.slice, ctx))
            continue
        if t is A.If:
            lab = _page_label(node.test) if (app and ctx.scope.bscope is idx.mod_scope) else None
            if lab is not None:
                pctx = ctx.with_(elems=ctx.elems + ("page:" + lab,),
                                 scope=_Scope("page", ctx.scope), page=lab)
                for s in node.body:
                    push((s, pctx))
                for s in node.orelse:
                    push((s, ctx))
                continue
        elif t is A.With or t is A.AsyncWith:
            names: list[str] = []
            for it in node.items:
                push((it.context_expr, ctx))
                if it.optional_vars is not None:
                    push((it.optional_vars, ctx))
                nm = _with_name(it.context_expr)
                if nm is not None:
                    names.append(nm)
            if app and names:
                if ctx.owner is None and ctx.page is not None:
                    idx.withs.append((ctx.page, names))
                bctx = ctx.with_(elems=ctx.elems + tuple("with:" + n for n in names))
            else:
                bctx = ctx
            for s in node.body:
                push((s, bctx))
            continue
        elif t is A.FunctionDef or t is A.AsyncFunctionDef:
            ctx.scope.bscope.locals.add(node.name)
            d = _docstring_id(node.body)
            if d is not None:
                skip.add(d)
            for d_ in node.decorator_list:
                push((d_, ctx))
            a = node.args
            for d_ in a.defaults:
                push((d_, ctx))
            for d_ in a.kw_defaults:
                if d_ is not None:
                    push((d_, ctx))
            sc = _Scope("def", ctx.scope)
            sc.locals.update(_arg_names(a))
            idx.all_defs.append((node, sc, ctx.scope.bscope))
            qual = (ctx.qual + "." + node.name) if ctx.qual else node.name
            exempt = ctx.exempt or (bool(exempt_funcs) and f"{modname}.{qual}" in exempt_funcs)
            if app and ctx.owner is None and not ctx.elems and ctx.scope.bscope is idx.mod_scope:
                idx.module_defs.setdefault(node.name, []).append((node, sc))
                nctx = _Ctx(node.name, (), sc, None, qual, exempt, ctx.nolit)
            else:
                nctx = ctx.with_(elems=ctx.elems + ("def:" + node.name,), scope=sc,
                                 qual=qual, exempt=exempt)
            for s in node.body:
                push((s, nctx))
            continue
        elif t is A.ClassDef:
            ctx.scope.bscope.locals.add(node.name)
            d = _docstring_id(node.body)
            if d is not None:
                skip.add(d)
            for d_ in node.decorator_list:
                push((d_, ctx))
            for d_ in node.bases:
                push((d_, ctx))
            for k in node.keywords:
                push((k.value, ctx))
            qual = (ctx.qual + "." + node.name) if ctx.qual else node.name
            exempt = ctx.exempt or (bool(exempt_funcs) and f"{modname}.{qual}" in exempt_funcs)
            cctx = ctx.with_(scope=_Scope("class", ctx.scope), qual=qual, exempt=exempt)
            for s in node.body:
                push((s, cctx))
            continue
        elif t is A.Lambda:
            a = node.args
            for d_ in a.defaults:
                push((d_, ctx))
            for d_ in a.kw_defaults:
                if d_ is not None:
                    push((d_, ctx))
            sc = _Scope("def", ctx.scope)
            sc.locals.update(_arg_names(a))
            push((node.body, ctx.with_(scope=sc)))
            continue
        elif t is A.Module:
            d = _docstring_id(node.body)
            if d is not None:
                skip.add(d)
        elif t is A.Import:
            for al in node.names:
                if al.asname:
                    nm, q = al.asname, (al.name if al.name.split(".")[0] == "stock_analyzer" else None)
                else:
                    nm = al.name.split(".")[0]
                    q = nm if nm == "stock_analyzer" else None
                ctx.scope.imports[nm] = q
                ctx.scope.bscope.locals.add(nm)
            continue
        elif t is A.ImportFrom:
            mod = node.module or ""
            if node.level:
                parts = pkg_parts[:len(pkg_parts) - (node.level - 1)] if node.level > 1 else pkg_parts
                mod = ".".join(parts) + ("." + mod if mod else "")
            for al in node.names:
                if al.name == "*":
                    continue
                nm = al.asname or al.name
                q = (mod + "." + al.name) if mod.split(".")[0] == "stock_analyzer" else None
                ctx.scope.imports[nm] = q
                ctx.scope.bscope.locals.add(nm)
            continue
        elif t is A.Assign:
            if dv:
                idx.assigns.append((node.targets, node.value, ctx))
        elif t is A.AnnAssign:
            if node.value is not None:
                if dv:
                    idx.assigns.append(([node.target], node.value, ctx))
                push((node.value, ctx))
            push((node.target, ctx))
            continue
        elif t is A.NamedExpr:
            if dv:
                idx.assigns.append(([node.target], node.value, ctx))
        elif t is A.For or t is A.AsyncFor or t is A.comprehension:
            if dv:
                idx.fors.append((node.target, node.iter, ctx))
        elif t is A.ExceptHandler:
            if node.name:
                ctx.scope.bscope.locals.add(node.name)
        for ch in children(node):
            push((ch, ctx))
    lits.sort(key=_POS)
    calls.sort(key=lambda r: (r[0].lineno, r[0].col_offset))
    return idx


# ── name / callee resolution ──────────────────────────────────────────────────────────────────


def _bind_scope(scope: _Scope, name: str) -> _Scope | None:
    """Python's scoping: the innermost binding scope that binds `name` (class scopes only when
    innermost), else None. Page branches share their enclosing scope."""
    s: _Scope | None = scope.bscope
    first = True
    while s is not None:
        if (first or s.kind != "class") and name in s.locals:
            return s
        first = False
        p = s.parent
        s = p.bscope if p is not None else None
    return None


class _Callees:
    """Resolve a Call's func to a qualified callee, with per-scope aliases (S9)."""

    def __init__(self, idx: _Index) -> None:
        self.idx = idx
        self.memo: dict[int, str | None] = {}

    def lookup(self, name: str, scope: _Scope, allow_app: bool) -> str | None:
        s: _Scope | None = scope
        while s is not None:
            imp = s.imports
            if name in imp:
                return imp[name]
            if s.kind == "def" and name in s.locals:
                return None  # a local binding / parameter shadows everything outside
            s = s.parent
        if allow_app and name in self.idx.module_defs:
            return "app." + name
        return None

    def of(self, call: ast.Call, ctx: _Ctx) -> str | None:
        key = id(call)
        if key in self.memo:
            return self.memo[key]
        f = call.func
        res: str | None = None
        if type(f) is ast.Name:
            res = self.lookup(f.id, ctx.scope, True)
        elif type(f) is ast.Attribute:
            attrs: list[str] = []
            n: ast.AST = f
            while type(n) is ast.Attribute:
                attrs.append(n.attr)
                n = n.value
            if type(n) is ast.Name:
                q = self.lookup(n.id, ctx.scope, False)
                if q:
                    attrs.reverse()
                    res = q + "." + ".".join(attrs)
        self.memo[key] = res
        return res


def _join(base: str, elems: tuple) -> str:
    if not elems:
        return base
    return base + "/" + "/".join(elems) if base else "/".join(elems)


class _Anchors:
    """Anchor paths for contexts, resolving module-level def bases through their call sites."""

    def __init__(self, idx: _Index, callees: _Callees) -> None:
        self.idx = idx
        self.call_sites: dict[str, list[tuple[ast.Call, _Ctx]]] = defaultdict(list)
        if idx.module_defs:
            for node, ctx in idx.name_calls:
                nm = node.func.id  # type: ignore[attr-defined]
                if nm in idx.module_defs and callees.of(node, ctx) == "app." + nm:
                    self.call_sites[nm].append((node, ctx))
        self._base: dict[str, str] = {}
        self._busy: set[str] = set()
        self._hits: set[str] = set()
        self._memo: dict[tuple, str | None] = {}

    def base_of(self, name: str) -> str | None:
        b = self._base.get(name)
        if b is not None:
            return b
        if name in self._busy:
            self._hits.add(name)
            return None
        self._busy.add(name)
        anchors: set[str] = set()
        cyc = False
        for _node, ctx in self.call_sites.get(name, ()):
            a = self._anchor(ctx)
            if a is None:
                cyc = True
                break
            anchors.add(a)
        self._busy.discard(name)
        res = next(iter(anchors)) if (not cyc and name not in self._hits and len(anchors) == 1) \
            else "def:" + name
        self._base[name] = res
        return res

    def _anchor(self, ctx: _Ctx) -> str | None:
        if ctx.owner is None:
            return "/".join(ctx.elems)
        k = (ctx.owner, ctx.elems)
        if k in self._memo:
            return self._memo[k]
        b = self.base_of(ctx.owner)
        r = None if b is None else _join(b, ctx.elems)
        if b is not None:
            self._memo[k] = r
        return r

    def anchor(self, ctx: _Ctx) -> str:
        a = self._anchor(ctx)
        return a if a is not None else "def:" + str(ctx.owner)


_RANK = {"D": 3, "F": 2, "H": 1}


class _Classifier:
    """Page class (D / F / H) of an anchor path (F2, G2)."""

    def __init__(self, anchors: _Anchors, page_class: dict, h_sub) -> None:
        self.anchors = anchors
        self.page_class = page_class
        self.h_sub = tuple(h_sub)
        self.memo: dict[str, str] = {}
        self.busy: set[str] = set()

    def cls(self, a: str) -> str:
        return self._cls(a) or "D"

    def _label(self, a: str) -> str:
        for lab in self.page_class:
            p = "page:" + lab
            if a == p or a.startswith(p + "/"):
                return lab
        return a[5:].split("/", 1)[0]

    def _cls(self, a: str) -> str | None:
        m = self.memo.get(a)
        if m is not None:
            return m
        if a == "":
            r: str | None = "D"
        elif a.startswith("page:"):
            r = self.page_class.get(self._label(a), "H")
            if any(under_prefix(a, p) for p in self.h_sub):
                r = "H"
        elif a.startswith("def:"):
            name = a[4:].split("/", 1)[0]
            if name in self.busy:
                return None
            self.busy.add(name)
            best: str | None = None
            try:
                for _node, ctx in self.anchors.call_sites.get(name, ()):
                    c = self._cls(self.anchors.anchor(ctx))
                    if c is not None and (best is None or _RANK[c] > _RANK[best]):
                        best = c
            finally:
                self.busy.discard(name)
            r = best or "D"
        else:
            r = "D"
        if r is not None:
            self.memo[a] = r
        return r


# ── public: literals and L2 ───────────────────────────────────────────────────────────────────


def app_literals(tree: ast.Module) -> list[Lit]:
    idx = _walk(tree, app=True, file="app.py")
    anchors = _Anchors(idx, _Callees(idx))
    return [Lit(anchors.anchor(ctx), text, ln) for ln, _c, text, ctx in idx.lits]


def app_l2_hit_lines(tree: ast.Module, *, page_class: dict, h_subanchors, scanned_prefixes,
                     all_pages: bool = False) -> Iterator[tuple[tuple, int, str]]:
    """((file, anchor, pid, segment), lineno, class) for every L2 hit; `all_pages` skips the scope
    rule and reports every hit with its class (a D0 aid; the ratchet never sets it)."""
    idx = _walk(tree, app=True, file="app.py")
    anchors = _Anchors(idx, _Callees(idx))
    clf = _Classifier(anchors, page_class, h_subanchors)
    scanned = tuple(scanned_prefixes)
    cache: dict[str, list[tuple[str, str]]] = {}
    for ln, _c, text, ctx in idx.lits:
        hits = cache.get(text)
        if hits is None:
            hits = cache[text] = phrase_hits(text)
        if not hits:
            continue
        a = anchors.anchor(ctx)
        cls = clf.cls(a)
        if not (all_pages or cls == "D" or any(under_prefix(a, p) for p in scanned)):
            continue
        for pid, seg in hits:
            yield ("app.py", a, pid, seg), ln, cls


def app_l2_hits(tree: ast.Module, *, page_class: dict, h_subanchors, scanned_prefixes) -> Counter:
    c: Counter = Counter()
    for key, _ln, _cls in app_l2_hit_lines(tree, page_class=page_class,
                                           h_subanchors=h_subanchors,
                                           scanned_prefixes=scanned_prefixes):
        c[key] += 1
    return c


def module_l2_hit_lines(tree: ast.Module, file: str, *, exempt_funcs=frozenset(),
                        prompt_constants=frozenset(),
                        skip_logger_calls: bool = False) -> Iterator[tuple[tuple, int]]:
    idx = _walk(tree, app=False, file=file, exempt_funcs=frozenset(exempt_funcs),
                prompt_constants=frozenset(prompt_constants), skip_logger=skip_logger_calls)
    cache: dict[str, list[tuple[str, str]]] = {}
    for ln, _c, text, ctx in idx.lits:
        hits = cache.get(text)
        if hits is None:
            hits = cache[text] = phrase_hits(text)
        for pid, seg in hits:
            yield (file, ctx.qual or "<module>", pid, seg), ln


def module_l2_hits(tree: ast.Module, file: str, *, exempt_funcs=frozenset(),
                   prompt_constants=frozenset(), skip_logger_calls: bool = False) -> Counter:
    c: Counter = Counter()
    for key, _ln in module_l2_hit_lines(tree, file, exempt_funcs=exempt_funcs,
                                        prompt_constants=prompt_constants,
                                        skip_logger_calls=skip_logger_calls):
        c[key] += 1
    return c


# ── public: calls ─────────────────────────────────────────────────────────────────────────────


def app_calls(tree: ast.Module) -> list[Call]:
    idx = _walk(tree, app=True, file="app.py")
    callees = _Callees(idx)
    anchors = _Anchors(idx, callees)
    out: list[Call] = []
    for node, ctx in idx.calls:
        c = callees.of(node, ctx)
        if c:
            out.append(Call(anchors.anchor(ctx), c, node.lineno))
    return out


def module_calls(tree: ast.Module, file: str) -> list[Call]:
    idx = _walk(tree, app=False, file=file)
    callees = _Callees(idx)
    out: list[Call] = []
    for node, ctx in idx.calls:
        c = callees.of(node, ctx)
        if c:
            out.append(Call(ctx.qual or "<module>", c, node.lineno))
    return out


def getattr_on_modules(tree: ast.Module, modules: frozenset) -> list[GetattrUse]:
    idx = _walk(tree, app=True, file="app.py")
    callees = _Callees(idx)
    anchors = _Anchors(idx, callees)
    out: list[GetattrUse] = []
    for node, ctx in idx.name_calls:
        if node.func.id == "getattr" and node.args and type(node.args[0]) is ast.Name:  # type: ignore[attr-defined]
            q = callees.lookup(node.args[0].id, ctx.scope, False)
            if q in modules:
                out.append(GetattrUse(anchors.anchor(ctx), q, node.lineno))
    out.sort(key=lambda g: g.lineno)
    return out


# ── public: decision values (spec 5.1 rule 3, B4 (i)-(v)) ─────────────────────────────────────

_DV_METHODS = frozenset({"get", "values", "items"})
# builtins that hand their first positional argument's items on (zip is deliberately absent: it
# mixes sources)
_DV_PASSTHRU = frozenset({"enumerate", "sorted", "list", "tuple", "reversed"})


def _target_names(t: ast.AST) -> list[str]:
    if type(t) is ast.Name:
        return [t.id]
    if type(t) in (ast.Tuple, ast.List):
        out: list[str] = []
        for e in t.elts:
            out.extend(_target_names(e))
        return out
    if type(t) is ast.Starred:
        return _target_names(t.value)
    return []


def decision_value_reads(tree: ast.Module, *, sources, caches) -> dict[str, set[str]]:
    sources = frozenset(sources)
    caches = frozenset(caches)
    idx = _walk(tree, app=True, file="app.py", dv=True)
    callees = _Callees(idx)
    anchors = _Anchors(idx, callees)
    dvs: dict[tuple[int, str], set[str]] = {}

    def dv_of(e: ast.AST, ctx: _Ctx):
        t = type(e)
        if t is ast.Name:
            s = _bind_scope(ctx.scope, e.id)
            return dvs.get((id(s), e.id)) if s is not None else None
        if t is ast.Subscript or t is ast.Attribute:
            return dv_of(e.value, ctx)
        if t is ast.Call:
            c = callees.of(e, ctx)
            if c is not None and c in sources:
                return {c}
            f = e.func
            if type(f) is ast.Attribute and f.attr in _DV_METHODS:
                return dv_of(f.value, ctx)
            if (type(f) is ast.Name and f.id in _DV_PASSTHRU and e.args
                    and type(e.args[0]) is not ast.Starred
                    and _bind_scope(ctx.scope, f.id) is None):
                return dv_of(e.args[0], ctx)
        return None

    # (iii) parameter events, for ANY def (module-level, or nested in a page branch / with / def):
    # a call site is a Call of Name(<def name>) whose normal scoping resolves to the scope binding
    # the def; per (def, param) the argument expression at every call site
    groups: dict[tuple[int, str], list[tuple[ast.AST, _Scope]]] = defaultdict(list)
    for fnode, sc, bsc in idx.all_defs:
        groups[(id(bsc), fnode.name)].append((fnode, sc))  # type: ignore[attr-defined]
    group_sites: dict[tuple[int, str], list[tuple[ast.Call, _Ctx]]] = defaultdict(list)
    if groups:
        for call, cctx in idx.name_calls:
            nm = call.func.id  # type: ignore[attr-defined]
            s = _bind_scope(cctx.scope, nm)
            if s is not None and (id(s), nm) in groups:
                group_sites[(id(s), nm)].append((call, cctx))
    param_events: list[tuple[tuple[int, str], list[tuple[ast.AST, _Ctx]]]] = []
    for gkey, defs in groups.items():
        sites = group_sites.get(gkey)
        if not sites:
            continue
        for fnode, sc in defs:
            a = fnode.args  # type: ignore[attr-defined]
            pos = [x.arg for x in a.posonlyargs] + [x.arg for x in a.args]
            for p in pos + [x.arg for x in a.kwonlyargs]:
                exprs: list[tuple[ast.AST, _Ctx]] = []
                ok = True
                for call, cctx in sites:
                    e = None
                    if p in pos:
                        i = pos.index(p)
                        if i < len(call.args) and not any(
                                type(x) is ast.Starred for x in call.args[:i + 1]):
                            e = call.args[i]
                    if e is None:
                        for k in call.keywords:
                            if k.arg == p:
                                e = k.value
                                break
                    if e is None:
                        ok = False
                        break
                    exprs.append((e, cctx))
                if ok:
                    param_events.append(((id(sc), p), exprs))

    def add(key: tuple[int, str], val) -> bool:
        cur = dvs.get(key)
        if cur is None:
            dvs[key] = set(val)
            return True
        if val <= cur:
            return False
        cur |= val
        return True

    while True:
        changed = False
        for targets, value, ctx in idx.assigns:
            v = dv_of(value, ctx)
            if v:
                v = set(v)
                for tg in targets:
                    for nm in _target_names(tg):
                        changed |= add((id(ctx.scope.bscope), nm), v)
        for target, it, ctx in idx.fors:
            v = dv_of(it, ctx)
            if v:
                v = set(v)
                for nm in _target_names(target):
                    changed |= add((id(ctx.scope.bscope), nm), v)
        for key, exprs in param_events:
            acc: set[str] = set()
            for e, cctx in exprs:
                v = dv_of(e, cctx)
                if not v:
                    acc = set()
                    break
                acc |= v
            if acc:
                changed |= add(key, acc)
        if not changed:
            break

    reads: dict[str, set[str]] = defaultdict(set)
    by_name: dict[str, dict[int, set[str]]] = defaultdict(dict)
    for (sid, nm), srcs in dvs.items():
        by_name[nm][sid] = srcs
    for nm, d in by_name.items():
        for _node, ctx in idx.loads.get(nm, ()):
            s = _bind_scope(ctx.scope, nm)
            if s is not None:
                src = d.get(id(s))
                if src:
                    reads[anchors.anchor(ctx)] |= src
    for k, ctx in idx.cache_reads:
        if k in caches:
            reads[anchors.anchor(ctx)].add("cache:" + k)
    for node, ctx in idx.goo:
        f = node.func
        bare = f.id if type(f) is ast.Name else (f.attr if type(f) is ast.Attribute else "")
        callee = callees.of(node, ctx) or ""
        if bare.endswith("get_or_offline") or callee.endswith("get_or_offline"):
            k = node.args[1].value  # type: ignore[attr-defined]
            if k in caches:
                reads[anchors.anchor(ctx)].add("cache:" + k)
    return {a: s for a, s in reads.items() if s}


# ── public: candidates and D0 helpers ─────────────────────────────────────────────────────────


def prompt_candidate_lines(tree: ast.Module) -> list[tuple[str, int]]:
    """Module-level Assign / AnnAssign Name targets whose name contains PROMPT or SYSTEM."""
    out: list[tuple[str, int]] = []
    for st in tree.body:
        targets: list = []
        if type(st) is ast.Assign:
            targets = st.targets
        elif type(st) is ast.AnnAssign:
            targets = [st.target]
        for tg in targets:
            if type(tg) is ast.Name and ("PROMPT" in tg.id or "SYSTEM" in tg.id):
                out.append((tg.id, st.lineno))
    return sorted(out)


def prompt_candidates(tree: ast.Module) -> list[str]:
    return sorted({n for n, _ln in prompt_candidate_lines(tree)})


def with_names_by_page(tree: ast.Module) -> dict[str, list[str]]:
    idx = _walk(tree, app=True, file="app.py")
    acc: dict[str, set[str]] = defaultdict(set)
    for page, names in idx.withs:
        acc[page].update(names)
    return {p: sorted(n) for p, n in acc.items()}


def page_codes(tree: ast.Module) -> dict[str, str]:
    """page label -> key_suffix of the first `_render_portfolio_stale_banner(key_suffix="...")`
    call lexically under that page branch (labels with no such call are omitted)."""
    idx = _walk(tree, app=True, file="app.py")
    out: dict[str, str] = {}
    for node, ctx in idx.name_calls:
        if (node.func.id == "_render_portfolio_stale_banner"  # type: ignore[attr-defined]
                and ctx.owner is None and ctx.page is not None and ctx.page not in out):
            for k in node.keywords:
                if k.arg == "key_suffix" and type(k.value) is ast.Constant \
                        and type(k.value.value) is str:
                    out[ctx.page] = k.value.value
                    break
    return out


# ── baseline I/O (F7) ─────────────────────────────────────────────────────────────────────────

_HEADER = "leg\tkey\tcount\trows"


def write_baseline(path, lines) -> None:
    with open(Path(path), "w", encoding="utf-8", newline="\n") as f:
        f.write(_HEADER + "\n")
        for ln in sorted(lines):
            f.write(f"{ln.leg}\t{ln.key}\t{ln.count}\t{ln.rows}\n")


def read_baseline(path) -> list[BaselineLine]:
    with open(Path(path), encoding="utf-8") as f:
        raw = f.read().splitlines()
    out: list[BaselineLine] = []
    for i, line in enumerate(raw):
        if not line.strip() or (i == 0 and line == _HEADER):
            continue
        leg, key, count, rows = line.split("\t", 3)
        out.append(BaselineLine(leg, key, int(count), rows))
    return out



# ══ public: the ratchet (spec §5.1-§5.4, D2) ═══════════════════════════════════════════════════
# ONE computation shared by tests/test_decision_surfaces.py and `decision_surface_scan.py
# --write-baseline` (F7), so the baseline the script writes is exactly what the test compares.

L1_FILES = ("app.py", "cron_runner.py", "stock_analyzer/notify.py",
            "stock_analyzer/headless_alert_engine.py")
ROWS_NOISE = "noise"   # not decision text (a log line, a call's name in a readout, a pattern false positive)
ROWS_RELAY = "relay"   # the owner chain's own wording, or a relay of it: checked by check_relay_lines (lead, D2)
# `relay:<sid>` names the one deepest OK app.py surface that owns the line (check_relay_lines); plain `relay`
# is for a line where EVERY deepest surface is OK (or a module line whose MODULE_ROLES role is OWNER / RELAY /
# COMPANION).
ROWS_RELAY_SID = re.compile(r"relay:[a-z]+\.[a-z0-9_]+\Z")
_ROW_ID = re.compile(r"[A-Z][A-Za-z0-9]*\Z")
_LEGS = frozenset({"L1", "L2", "L3"})


def _reg():
    from stock_analyzer import decision_surfaces
    return decision_surfaces


@dataclass(frozen=True, order=True)
class Site:
    file: str
    anchor: str
    producer: str
    lineno: int


def is_llm_callee(c: str) -> bool:
    """An LLM call: `<…>.llm.complete` or `ai_provider.call_llm` (L3 scope, spec §5.3)."""
    if c.endswith(".complete") and c.rsplit(".", 1)[0].split(".")[-1] == "llm":
        return True
    return c == "stock_analyzer.ai_provider.call_llm"


def sa_files(root) -> list[str]:
    return sorted(f"stock_analyzer/{q.name}" for q in (Path(root) / "stock_analyzer").glob("*.py"))


def def_quals(tree: ast.Module) -> set[str]:
    """Every def / class qualname as the walk forms it (class and def names joined with "."; a def
    under a module-level if / with / try keeps the enclosing qual). Statement-level only."""
    out: set[str] = set()
    stack: list[tuple[list, str]] = [(tree.body, "")]
    while stack:
        body, pre = stack.pop()
        for st in body:
            t = type(st)
            if t in (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef):
                q = f"{pre}.{st.name}" if pre else st.name
                out.add(q)
                stack.append((st.body, q))
                continue
            for fld in ("body", "orelse", "finalbody"):
                sub = getattr(st, fld, None)
                if type(sub) is list:
                    stack.append((sub, pre))
            for h in getattr(st, "handlers", ()) or ():
                stack.append((h.body, pre))
            for c in getattr(st, "cases", ()) or ():
                stack.append((c.body, pre))
    return out


def _texts(node: ast.AST) -> list[str]:
    out: list[str] = []
    for n in ast.walk(node):
        if type(n) is ast.Constant and type(n.value) is str:
            out.append(n.value)
    return out


def prompt_text_in(tree: ast.Module, name: str) -> str | None:
    """The string text of a module-level prompt constant `name`, or of the def `name` (a function
    that builds the prompt); None when neither exists. Used only for the L3 guard substring check."""
    for st in tree.body:
        if type(st) is ast.Assign and any(type(t) is ast.Name and t.id == name for t in st.targets):
            return "\n".join(_texts(st.value))
        if type(st) is ast.AnnAssign and type(st.target) is ast.Name and st.target.id == name \
                and st.value is not None:
            return "\n".join(_texts(st.value))
        if type(st) in (ast.FunctionDef, ast.AsyncFunctionDef) and st.name == name:
            return "\n".join(_texts(st))
    return None


def app_prompt_text(tree: ast.Module, anchor: str) -> str:
    """The text of every app.py literal whose anchor EQUALS `anchor` (an `app.py::<anchor>` prompt
    source, L3 guard check): a literal under a deeper `with` / `def` is a different anchor and doesn't count."""
    return "\n".join(ln.text for ln in app_literals(tree) if ln.anchor == anchor)


_SDK_TAILS = (".chat.completions.create", ".messages.create")


def direct_sdk_calls(tree: ast.Module) -> list[tuple[int, str]]:
    """(lineno, unparsed callee) of every call that reaches an LLM SDK directly: a callee ending in
    `.chat.completions.create` or `.messages.create`, or in `GenerativeModel`. Read-only walk."""
    out: list[tuple[int, str]] = []
    for n in ast.walk(tree):
        if type(n) is ast.Call:
            txt = ast.unparse(n.func)
            if txt.endswith(_SDK_TAILS) or txt.endswith("GenerativeModel"):
                out.append((n.lineno, txt))
    return sorted(out)


def def_span(tree: ast.Module, name: str) -> tuple[int, int] | None:
    """(lineno, end_lineno) of the first def called `name`, found by the same statement-level walk as
    def_quals (so a def nested under a page branch is found); None when there is none."""
    stack: list[list] = [tree.body]
    while stack:
        body = stack.pop()
        for st in body:
            if type(st) in (ast.FunctionDef, ast.AsyncFunctionDef) and st.name == name:
                return st.lineno, st.end_lineno or st.lineno
            if type(st) in (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef):
                stack.append(st.body)
                continue
            for fld in ("body", "orelse", "finalbody"):
                sub = getattr(st, fld, None)
                if type(sub) is list:
                    stack.append(sub)
            for h in getattr(st, "handlers", ()) or ():
                stack.append(h.body)
            for c in getattr(st, "cases", ()) or ():
                stack.append(c.body)
    return None


def app_page_labels(tree: ast.Module) -> set[str]:
    """Every `page == "<label>"` label of a module-level if / elif chain."""
    out: set[str] = set()
    for st in tree.body:
        while type(st) is ast.If:
            lab = _page_label(st.test)
            if lab is not None:
                out.add(lab)
            st = st.orelse[0] if len(st.orelse) == 1 else None
    return out


def check_ownership(sites, ownership, roles, surfaces) -> tuple[dict, list[str]]:
    """F1 (a) and (c). `sites`: Site list; `ownership`: (file, anchor, producer, k) -> surface id;
    `roles`: producer -> role; `surfaces`: id -> object with .status / .sources."""
    r = _reg()
    groups: dict[tuple, list] = defaultdict(list)
    for s in sites:
        groups[(s.file, s.anchor, s.producer)].append(s)
    owned: dict = {}
    errs: list[str] = []
    used: set = set()
    for g in sorted(groups):
        ss = sorted(groups[g], key=lambda x: x.lineno)
        star = ownership.get(g + ("*",))
        if star is not None and any(k[:3] == g and k[3] != "*" for k in ownership):
            errs.append(f"(a) ambiguous: {g!r} has both a '*' key and an indexed key; keep one form")
        for i, s in enumerate(ss, 1):
            key = g + ("*",) if star is not None else g + (str(i),)
            sid = ownership.get(key)
            if sid is None:
                # an unowned group is told its '*' key; an index key only once the group is already split
                split = any(k[:3] == g and k[3] != "*" for k in ownership)
                hint = key if split else g + ("*",)
                errs.append(f"(a) unowned call site {s.file}:{s.lineno} ({s.producer}): add "
                            f"OWNERSHIP[{hint!r}] = '<surface id>'")
                continue
            used.add(key)
            surf = surfaces.get(sid)
            if surf is None:
                errs.append(f"(a) OWNERSHIP[{key!r}] names unknown surface {sid!r}")
                continue
            role = roles.get(s.producer)
            if role != r.VOICE and s.producer not in surf.sources:
                errs.append(f"(a) {sid} owns {s.file}:{s.lineno} {s.producer} (role {role}) but its "
                            f"sources do not list it: add it to sources, or reassign the call site")
            if role == r.VOICE and surf.status == r.COMPLIES:
                errs.append(f"(c) COMPLIES surface {sid} owns the VOICE call {s.file}:{s.lineno} "
                            f"{s.producer}: a relay may not carry a second voice")
            owned[s] = sid
    for k in sorted(set(ownership) - used):
        errs.append(f"(a) stale OWNERSHIP entry {k!r}: no such call site; delete it")
    return owned, errs


def compare_baseline(expected: Counter, have) -> list[str]:
    """(d) + shrink-only: the baseline must equal the tree, key for key and count for count."""
    errs: list[str] = []
    hm = {(ln.leg, ln.key): ln for ln in have}
    for k in sorted(expected):
        n = expected[k]
        ln = hm.get(k)
        if ln is None:
            errs.append(f"add: {k[0]}\t{k[1]}\t{n}\t<rows>")
        elif ln.count != n:
            why = "a new instance: remove it, or add it with a row" if n > ln.count else \
                "a fix: record the shrink"
            errs.append(f"count: {k[0]}\t{k[1]} is {ln.count} in the baseline, {n} in the tree "
                        f"({why}); set it to {n}")
    for k in sorted(set(hm) - set(expected)):
        ln = hm[k]
        errs.append(f"delete: {ln.leg}\t{ln.key}\t{ln.count}\t{ln.rows} (no longer in the tree)")
    return errs


def check_baseline_rows(lines) -> list[str]:
    """(e): every line names register row IDs; `noise`, `relay` or `relay:<sid>` (alone) only on an L2
    line (F5, and the lead's D2 `relay` tokens, which check_relay_lines confines to owner / relay text)."""
    errs: list[str] = []
    seen: set = set()
    for ln in lines:
        k = (ln.leg, ln.key)
        if k in seen:
            errs.append(f"duplicate baseline key: {ln.leg}\t{ln.key}")
        seen.add(k)
        if ln.leg not in _LEGS:
            errs.append(f"unknown leg {ln.leg!r}: {ln.key}")
        toks = [t for t in ln.rows.split(",") if t] if ln.rows else []
        if not toks:
            errs.append(f"(e) no row: {ln.leg}\t{ln.key}")
        elif toks in ([ROWS_NOISE], [ROWS_RELAY]) or (len(toks) == 1 and ROWS_RELAY_SID.match(toks[0])):
            if ln.leg != "L2":
                errs.append(f"(e) '{toks[0]}' is for L2 lines only: {ln.leg}\t{ln.key}")
        elif not all(_ROW_ID.match(t) for t in toks):
            errs.append(f"(e) not a row ID list (a '?' suggestion not yet checked?): "
                        f"{ln.leg}\t{ln.key}\t{ln.rows}")
    return errs


def _anchor_page_class(reg, paths, rank) -> str | None:
    """Strongest page class (D > F > H) over a surface's `page:` anchor paths, each lowered to H when it
    equals or sits under an H_SUBANCHORS entry; None when it has no `page:` path (def-only surfaces)."""
    best: str | None = None
    for p in paths:
        if not p.startswith("page:"):
            continue
        lab = next((x for x in reg.PAGE_CLASS if p == "page:" + x or p.startswith("page:" + x + "/")),
                   p[5:].split("/", 1)[0])
        c = reg.PAGE_CLASS.get(lab, reg.PAGE_H)
        if any(under_prefix(p, h) for h in reg.H_SUBANCHORS):
            c = reg.PAGE_H
        if best is None or rank[c] > rank[best]:
            best = c
    return best


def check_registry(reg, anchors) -> list[str]:
    """Pure-data well-formedness of the two registry files (no tree)."""
    errs: list[str] = []
    prods = [p.qualname for p in reg.PRODUCERS]
    for q in sorted({q for q in prods if prods.count(q) > 1}):
        errs.append(f"duplicate producer {q}")
    for p in reg.PRODUCERS:
        if p.role not in reg.PRODUCER_ROLES:
            errs.append(f"producer {p.qualname}: unknown role {p.role!r}")
        if not p.kinds <= reg.KINDS:
            errs.append(f"producer {p.qualname}: unknown kinds {sorted(p.kinds - reg.KINDS)}")
    ids = [s.id for s in reg.SURFACES]
    for i in sorted({i for i in ids if ids.count(i) > 1}):
        errs.append(f"duplicate surface {i}")
    caches = {"cache:" + c for c in reg.DECISION_CACHES}
    must_read = {reg.OWNER_S, reg.OWNER_SPLIT, reg.COMPLIES, reg.LEAK}
    rank = {reg.PAGE_D: 3, reg.PAGE_F: 2, reg.PAGE_H: 1}
    for s in reg.SURFACES:
        if s.status not in reg.STATUSES:
            errs.append(f"surface {s.id}: unknown status {s.status!r}")
        if not s.kinds <= reg.KINDS:
            errs.append(f"surface {s.id}: unknown kinds {sorted(s.kinds - reg.KINDS)}")
        if s.page_class not in reg.PAGE_CLASSES:
            errs.append(f"surface {s.id}: unknown page class {s.page_class!r}")
        if s.priority not in ("P1", "P2", "P3"):
            errs.append(f"surface {s.id}: priority {s.priority!r}")
        if s.status in reg.STATUSES_NEEDING_ROWS and not s.rows:
            errs.append(f"(e) surface {s.id} ({s.status}) names no register row")
        if s.page_class == reg.PAGE_F and s.kinds and s.status != reg.COMPLIES and not s.rows:
            errs.append(f"(g) figure-page decision surface {s.id} is neither COMPLIES nor rowed")
        if s.status in must_read and not s.sources:
            errs.append(f"surface {s.id} ({s.status}) has no sources")
        bad = sorted(x for x in s.sources if x.startswith("cache:") and x not in caches)
        if bad:
            errs.append(f"surface {s.id}: {bad} not in DECISION_CACHES")
        if not all(_ROW_ID.match(t) for t in s.rows):
            errs.append(f"surface {s.id}: rows {s.rows!r} are not row IDs")
        if s.status not in (reg.NO_CALL_S, reg.DEAD_S) and s.id not in anchors.ANCHORS:
            errs.append(f"surface {s.id} ({s.status}) has no ANCHORS entry")
        if s.file == "app.py":
            derived = _anchor_page_class(reg, anchors.ANCHORS.get(s.id, ()), rank)
            if derived is not None and derived != s.page_class:
                errs.append(f"surface {s.id}: page_class {s.page_class} but its anchors read {derived}")
    sids = set(ids)
    errs += [f"ANCHORS names unknown surface {k}" for k in sorted(set(anchors.ANCHORS) - sids)]
    for k, v in sorted(anchors.OWNERSHIP.items()):
        if v not in sids:
            errs.append(f"OWNERSHIP[{k!r}] names unknown surface {v}")
        if k[3] != "*" and not k[3].isdigit():
            errs.append(f"OWNERSHIP[{k!r}]: k must be '*' or a 1-based index")
    for m, role in sorted(reg.MODULE_ROLES.items()):
        if role not in reg.MODULE_ROLE_VALUES:
            errs.append(f"MODULE_ROLES[{m}]: unknown role {role!r}")
    for k, (role, src, guard) in sorted(reg.LLM_CALLERS.items()):
        if role not in reg.LLM_ROLE_VALUES:
            errs.append(f"LLM_CALLERS[{k}]: unknown role {role!r}")
        if role == reg.RELAY_PROMPT and not (src and guard):
            errs.append(f"LLM_CALLERS[{k}]: a RELAY_PROMPT needs a prompt source and a guard")
        if guard and not src:
            errs.append(f"LLM_CALLERS[{k}]: a guard needs a prompt source")
    guarded = {src for role, src, guard in reg.LLM_CALLERS.values() if guard and src}
    for c in sorted(reg.PROMPT_CONSTANTS - guarded):
        errs.append(f"PROMPT_CONSTANTS {c}: not a guarded prompt source in LLM_CALLERS (G1)")
    for h in sorted(reg.H_SUBANCHORS):
        lab = h.split("/")[0][len("page:"):]
        if reg.PAGE_CLASS.get(lab) != reg.PAGE_D:
            errs.append(f"H_SUBANCHORS {h}: page is not class D")
    errs += [f"OWNER_SOURCE kind {k!r} unknown" for k in sorted(set(reg.OWNER_SOURCE) - reg.KINDS)]
    return errs


@dataclass
class Ratchet:
    expected: Counter              # (leg, key) -> count
    suggest: dict                  # (leg, key) -> "?Row,?Row" (write-baseline aid only)
    ownership_errors: list
    read_errors: list
    anchor_errors: list
    producer_errors: list
    llm_errors: list
    app_page_codes: dict
    app_pages: set


def _module_file(dotted: str) -> str:
    return dotted.replace(".", "/") + ".py"


def deepest_surfaces(anchor: str, reg, anchors) -> set[str]:
    """app.py surfaces (status not NO-CALL / DEAD) whose anchor path prefixes `anchor`, keeping only those
    with the longest matching path (path depth = count('/') + 1). Empty when none matches."""
    depth: dict[str, int] = {}
    for s in reg.SURFACES:
        if s.file != "app.py" or s.status in (reg.NO_CALL_S, reg.DEAD_S):
            continue
        d = max((p.count("/") + 1 for p in anchors.ANCHORS.get(s.id, ()) if under_prefix(anchor, p)),
                default=0)
        if d:
            depth[s.id] = d
    if not depth:
        return set()
    top = max(depth.values())
    return {sid for sid, d in depth.items() if d == top}


def ratchet(tree_of, reg, anchors, sa_list) -> Ratchet:
    """Everything the ratchet compares, from the real tree. `tree_of(rel)` returns a read-only tree."""
    app = tree_of("app.py")
    roles = {p.qualname: p.role for p in reg.PRODUCERS}
    surfaces = {s.id: s for s in reg.SURFACES}
    calls = {"app.py": app_calls(app)}
    for f in L1_FILES[1:]:
        calls[f] = module_calls(tree_of(f), f)
    sites = sorted(Site(f, c.anchor, c.callee, c.lineno)
                   for f in L1_FILES for c in calls[f] if c.callee in roles)
    owned, own_errs = check_ownership(sites, anchors.OWNERSHIP, roles, surfaces)

    # (b) a surface that must read its source does, through a call site it owns or a decision value
    all_sources = frozenset().union(*(s.sources for s in reg.SURFACES))
    dv = decision_value_reads(app, sources=all_sources, caches=reg.DECISION_CACHES)
    read_errs: list[str] = []
    for s in reg.SURFACES:
        if s.status not in (reg.OWNER_S, reg.OWNER_SPLIT, reg.COMPLIES, reg.LEAK):
            continue
        ok = any(sid == s.id and site.producer in s.sources for site, sid in owned.items())
        if not ok and s.file == "app.py":
            paths = anchors.ANCHORS.get(s.id, ())
            ok = any(srcs & s.sources and any(under_prefix(a, p) for p in paths)
                     for a, srcs in dv.items())
        if not ok:
            read_errs.append(f"(b) {s.id} ({s.status}) reads none of {sorted(s.sources)} under "
                             f"{list(anchors.ANCHORS.get(s.id, ()))}")

    # (f) every anchor path resolves
    lits = app_literals(app)
    app_anchors = {c.anchor for c in calls["app.py"]} | {ln.anchor for ln in lits} | set(dv)
    quals: dict[str, set[str]] = {}

    def _quals(f: str) -> set[str]:
        q = quals.get(f)
        if q is None:
            q = quals[f] = def_quals(tree_of(f))
        return q

    anchor_errs: list[str] = []
    for sid, paths in sorted(anchors.ANCHORS.items()):
        for p in paths:
            if "::" in p:
                f, q = p.split("::", 1)
                if q not in _quals(f):
                    anchor_errs.append(f"{sid}: {p} (no such function)")
            elif not any(under_prefix(a, p) for a in app_anchors):
                anchor_errs.append(f"{sid}: {p} (no code under this anchor path)")

    # producers exist; a DEAD producer has no caller
    prod_errs: list[str] = []
    files = set(sa_list) | {"cron_runner.py"}
    app_names = {q.rsplit(".", 1)[-1] for q in _quals("app.py")}
    for p in reg.PRODUCERS:
        mod, name = p.qualname.split(".", 1) if p.qualname.startswith("app.") else (None, None)
        if mod == "app":
            if name not in app_names:
                prod_errs.append(f"producer {p.qualname}: no such def in app.py")
        else:
            parts = p.qualname.split(".")
            hit = False
            for i in range(len(parts) - 1, 0, -1):
                f = _module_file(".".join(parts[:i]))
                if f in files:
                    hit = ".".join(parts[i:]) in _quals(f)
                    break
            if not hit:
                prod_errs.append(f"producer {p.qualname}: no such function")
        if p.role == reg.DEAD:
            prod_errs += [f"DEAD producer {p.qualname} has a caller at {s.file}:{s.lineno}"
                          for s in sites if s.producer == p.qualname]

    expected: Counter = Counter()
    suggest: dict = {}

    def _rows_of(ids) -> str:
        rows: list[str] = []
        for i in sorted(ids):
            for rr in surfaces[i].rows:
                if rr not in rows:
                    rows.append(rr)
        return ",".join("?" + x for x in rows)

    by_mod: dict[str, set[str]] = defaultdict(set)    # module -> surfaces that read or own it
    for s in reg.SURFACES:
        for x in s.sources:
            by_mod[x.rsplit(".", 1)[0]].add(s.id)
    for site, sid in owned.items():
        by_mod[site.producer.rsplit(".", 1)[0]].add(sid)

    # L1 (d): every VOICE call site
    for site, sid in owned.items():
        if roles.get(site.producer) == reg.VOICE:
            k = ("L1", f"{sid}|{site.file}|{site.anchor}|{site.producer}")
            expected[k] += 1
            suggest[k] = _rows_of([sid])

    # L2: app.py by scope; every stock_analyzer module and cron_runner.py
    scanned = reg._scanned_prefixes(anchors.ANCHORS)
    for key, n in app_l2_hits(app, page_class=reg.PAGE_CLASS, h_subanchors=reg.H_SUBANCHORS,
                              scanned_prefixes=scanned).items():
        k = ("L2", l2_key_str(key))
        expected[k] += n
        top = deepest_surfaces(key[1], reg, anchors)
        relay_s = {reg.OWNER_S, reg.OWNER_SPLIT, reg.COMPLIES}
        suggest[k] = "?" + ROWS_RELAY if top and all(surfaces[i].status in relay_s for i in top) \
            else _rows_of(i for i in top if surfaces[i].status not in relay_s)
    exempt = frozenset(q for q, ro in roles.items() if ro == reg.OWNER)
    skip_mods = {m for m, ro in reg.MODULE_ROLES.items() if ro == reg.REGISTRY}
    for f in list(sa_list) + ["cron_runner.py"]:
        if _module_dotted(f) in skip_mods:
            continue
        for key, n in module_l2_hits(tree_of(f), f, exempt_funcs=exempt,
                                     prompt_constants=reg.PROMPT_CONSTANTS,
                                     skip_logger_calls=f == "cron_runner.py").items():
            k = ("L2", l2_key_str(key))
            expected[k] += n
            q = f"{_module_dotted(f)}.{key[1]}"
            if reg.MODULE_ROLES.get(_module_dotted(f)) in (reg.OWNER, reg.RELAY, reg.COMPANION):
                suggest[k] = "?" + ROWS_RELAY
                continue
            near = {s.id for s in reg.SURFACES
                    if any(q == x or q.startswith(x + ".") for x in s.sources)}
            suggest[k] = _rows_of(near or by_mod.get(_module_dotted(f), ()))

    # L3: every LLM caller registered; guards present; voices / unguarded narratives baselined
    llm_errs: list[str] = []
    llm_sites: Counter = Counter()
    for c in calls["app.py"]:
        if is_llm_callee(c.callee):
            llm_sites[f"app.py::{c.anchor}"] += 1
    for f in list(sa_list) + ["cron_runner.py"]:
        for c in (calls[f] if f in calls else module_calls(tree_of(f), f)):
            if is_llm_callee(c.callee):
                llm_sites[f"{f}::{c.anchor}"] += 1
    reg_llm = reg.LLM_CALLERS
    llm_errs += [f"unregistered LLM caller {k}: add it to LLM_CALLERS with a role"
                 for k in sorted(set(llm_sites) - set(reg_llm))]
    llm_errs += [f"stale LLM_CALLERS entry {k}: no such LLM call" for k in sorted(set(reg_llm) - set(llm_sites))]
    for k in sorted(set(llm_sites) & set(reg_llm)):
        role, src, guard = reg_llm[k]
        if guard:
            if src.startswith("app.py::"):
                text = app_prompt_text(app, src[len("app.py::"):])
            else:
                mod, name = src.rsplit(".", 1)
                f = _module_file(mod)
                text = prompt_text_in(tree_of(f), name) if f in files else None
            if text is None:
                llm_errs.append(f"{k}: prompt source {src} not found")
            elif guard not in text:
                llm_errs.append(f"{k}: guard {guard!r} is not in {src}")
        elif role in (reg.VOICE, reg.NO_CALL):
            expected[("L3", k)] += llm_sites[k]
            suggest[("L3", k)] = ""
    return Ratchet(expected, suggest, own_errs, read_errs, anchor_errs, prod_errs, llm_errs,
                   page_codes(app), app_page_labels(app))



def check_relay_lines(lines, reg, anchors) -> list[str]:
    """A `relay` L2 line is the owner chain's own text.
    - Module line: the module's MODULE_ROLES role is OWNER, RELAY or COMPANION (`relay:<sid>` fails here).
    - app.py line: take `top`, the deepest app.py surfaces whose anchor prefixes the line's anchor
      (deepest_surfaces). Plain `relay` passes only when `top` is non-empty and every surface in it is
      OWNER / OWNER-SPLIT / COMPLIES. `relay:<sid>` passes only when <sid> is in `top` and is one of those.
    So a VOICE's line can't be filed as relay, and a Home-wide OWNER surface can't lend its status to a
    deeper RE-DECIDES / LEAK surface, without a gated MODULE_ROLES or status change."""
    ok_roles = {reg.OWNER, reg.RELAY, reg.COMPANION}
    ok_status = {reg.OWNER_S, reg.OWNER_SPLIT, reg.COMPLIES}
    status = {s.id: s.status for s in reg.SURFACES}
    errs: list[str] = []
    for ln in lines:
        is_sid = ln.rows.startswith("relay:") and ROWS_RELAY_SID.match(ln.rows) is not None
        if ln.leg != "L2" or not (ln.rows == ROWS_RELAY or is_sid):
            continue
        parts = ln.key.split("|")
        f, where = parts[0], parts[1]
        if f == "app.py":
            top = deepest_surfaces(where, reg, anchors)
            if is_sid:
                ok = ln.rows[len("relay:"):] in top and status.get(ln.rows[len("relay:"):]) in ok_status
            else:
                ok = bool(top) and all(status[i] in ok_status for i in top)
            if not ok:
                seen = ", ".join(f"{i} ({status[i]})" for i in sorted(top)) or "none"
                errs.append(f"'{ln.rows}' on an app.py line whose deepest surfaces are {seen}: "
                            f"{ln.leg}\t{ln.key}")
        elif is_sid or reg.MODULE_ROLES.get(_module_dotted(f)) not in ok_roles:
            errs.append(f"'{ln.rows}' on a line outside owner / relay code: {ln.leg}\t{ln.key}")
    return errs

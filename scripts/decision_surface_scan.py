"""D0 report tool for the decision-consistency Phase 1 ratchet (read-only).

Prints what the one extractor (tests/_decision_surface_ast.py, spec F7) sees on the real tree, so
the lead can classify it before the baseline freezes. It parses each file once with a plain
`ast.parse` (scripts are not under the test suite's shared-tree guard) and never imports app.py.
The report modes import no stock_analyzer module (the page classes come from reading
`stock_analyzer/stale_withhold.py` by AST); --write-baseline imports the registry
(`stock_analyzer.decision_surfaces` + `decision_surface_anchors`, pure data).

Modes (one or more per run; each prints a titled block; output is UTF-8):
  --calls PREFIX [PREFIX ...]   resolved calls whose callee starts with a prefix
  --l2                          phrase hits (app.py by page class, stock_analyzer, cron_runner.py)
  --llm                         llm.complete / ai_provider / _call_ai_brief call sites
  --getattr                     getattr(<stock_analyzer module>, ...) in app.py
  --tabs                        `with` names per page, with the page class
  --prompts                     module-level *PROMPT* / *SYSTEM* names per file
  --page-codes                  page label -> stale-banner code
  --write-baseline              regenerate scripts/decision_surface_baseline.tsv from the tree
                                (dsa.ratchet, the computation the test compares; F7). A kept key
                                keeps its rows; a new key gets "?Row" suggestions that the ratchet
                                test rejects until the lead checks them (or writes `noise`, L2).

Usage: python scripts/decision_surface_scan.py --tabs --page-codes
"""
from __future__ import annotations

import argparse
import ast
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests import _decision_surface_ast as dsa  # noqa: E402

_L1_MODULE_FILES = ("cron_runner.py", "stock_analyzer/notify.py",
                    "stock_analyzer/headless_alert_engine.py")
_HOME = "🏠 Home"

_trees: dict[str, ast.Module] = {}


def _tree(rel: str) -> ast.Module:
    t = _trees.get(rel)
    if t is None:
        t = _trees[rel] = ast.parse((ROOT / rel).read_text(encoding="utf-8"), filename=rel)
    return t


def _sa_files() -> list[str]:
    return sorted(f"stock_analyzer/{p.name}" for p in (ROOT / "stock_analyzer").glob("*.py"))


def _surface_sets() -> tuple[frozenset, frozenset]:
    """DECISION_SURFACES / _FIGURE_SURFACES read by AST (the module is never imported)."""
    found: dict[str, frozenset] = {}
    for st in _tree("stock_analyzer/stale_withhold.py").body:
        if type(st) is ast.Assign and len(st.targets) == 1 and type(st.targets[0]) is ast.Name \
                and st.targets[0].id in ("DECISION_SURFACES", "_FIGURE_SURFACES"):
            found[st.targets[0].id] = frozenset(
                n.value for n in ast.walk(st.value)
                if type(n) is ast.Constant and type(n.value) is str)
    return found.get("DECISION_SURFACES", frozenset()), found.get("_FIGURE_SURFACES", frozenset())


def _page_classes() -> tuple[dict[str, str], dict[str, str]]:
    codes = dsa.page_codes(_tree("app.py"))
    decision, figure = _surface_sets()
    cls = {lab: ("D" if c in decision else "F" if c in figure else "H") for lab, c in codes.items()}
    cls[_HOME] = "D"
    return cls, codes


def _block(title: str) -> None:
    print(f"\n=== {title} ===")


def _lines_calls(prefixes: tuple[str, ...]) -> None:
    n = 0
    rows = [("app.py", c) for c in dsa.app_calls(_tree("app.py"))]
    for f in _L1_MODULE_FILES:
        rows += [(f, c) for c in dsa.module_calls(_tree(f), f)]
    for f, c in rows:
        if c.callee.startswith(prefixes):
            print(f"{f}:{c.lineno}\t{c.anchor}\t{c.callee}")
            n += 1
    print(f"# {n} calls")


def _lines_l2(args) -> None:
    cls_map, _codes = _page_classes()
    h_sub, scan = frozenset(args.h_sub), frozenset(args.scan_prefix)
    n = 0
    for key, ln, cls in dsa.app_l2_hit_lines(_tree("app.py"), page_class=cls_map,
                                             h_subanchors=h_sub, scanned_prefixes=scan,
                                             all_pages=args.all_pages):
        print(f"app.py:{ln}\t{cls}\t{key[1]}\t{key[2]}\t{key[3]}")
        n += 1
    print(f"# app.py: {n} hits")
    for f in _sa_files() + ["cron_runner.py"]:
        cron = f == "cron_runner.py"
        m = 0
        for key, ln in dsa.module_l2_hit_lines(_tree(f), f, skip_logger_calls=cron):
            print(f"{f}:{ln}\t{'E' if cron else 'S'}\t{key[1]}\t{key[2]}\t{key[3]}")
            m += 1
        n += m
    print(f"# total with stock_analyzer + cron_runner.py: {n} hits")


_is_llm_callee = dsa.is_llm_callee
_BASELINE = ROOT / "scripts" / "decision_surface_baseline.tsv"


def _write_baseline() -> int:
    from stock_analyzer import decision_surface_anchors as an
    from stock_analyzer import decision_surfaces as ds
    r = dsa.ratchet(_tree, ds, an, _sa_files())
    old = {(ln.leg, ln.key): ln.rows for ln in dsa.read_baseline(_BASELINE)} \
        if _BASELINE.is_file() else {}
    lines = [dsa.BaselineLine(leg, key, n, old.get((leg, key)) or r.suggest.get((leg, key), ""))
             for (leg, key), n in r.expected.items()]
    dsa.write_baseline(_BASELINE, lines)
    gone = sorted(set(old) - set(r.expected))
    todo = dsa.check_baseline_rows(dsa.read_baseline(_BASELINE))
    print(f"wrote {len(lines)} lines to {_BASELINE.relative_to(ROOT)}; {len(gone)} dropped; "
          f"{len(todo)} need rows checked")
    for k in gone:
        print(f"dropped: {k[0]}\t{k[1]}")
    for title, errs in (("ownership", r.ownership_errors), ("reads (b)", r.read_errors),
                        ("anchors (f)", r.anchor_errors), ("producers", r.producer_errors),
                        ("llm", r.llm_errors)):
        for e in errs:
            print(f"[{title}] {e}")
    return 0


def _lines_llm() -> None:
    n = 0
    for c in dsa.app_calls(_tree("app.py")):
        if _is_llm_callee(c.callee):
            print(f"app.py:{c.lineno}\t{c.anchor}\t{c.callee}")
            n += 1
    for f in _sa_files() + ["cron_runner.py"]:
        for c in dsa.module_calls(_tree(f), f):
            if _is_llm_callee(c.callee):
                print(f"{f}:{c.lineno}\t{c.anchor}\t{c.callee}")
                n += 1
    print(f"# {n} calls")


def _lines_getattr() -> None:
    mods = frozenset("stock_analyzer." + Path(f).stem for f in _sa_files()
                     if Path(f).stem != "__init__")
    found = dsa.getattr_on_modules(_tree("app.py"), mods)
    for g in found:
        print(f"app.py:{g.lineno}\t{g.anchor}\t{g.module}")
    print(f"# {len(found)} getattr uses")


def _lines_tabs() -> None:
    cls_map, _codes = _page_classes()
    names = dsa.with_names_by_page(_tree("app.py"))
    for page in sorted(names):
        print(f"{page}\t{cls_map.get(page, 'H')}\t{', '.join(names[page])}")
    print(f"# {len(names)} pages with `with` names")


def _lines_prompts() -> None:
    n = 0
    for f in ["app.py", "cron_runner.py"] + _sa_files():
        for name, ln in dsa.prompt_candidate_lines(_tree(f)):
            print(f"{f}\t{name}\t{ln}")
            n += 1
    print(f"# {n} candidates")


def _lines_page_codes() -> None:
    codes = dsa.page_codes(_tree("app.py"))
    for lab in sorted(codes):
        print(f"{lab}\t{codes[lab]}")
    print(f"# {len(codes)} pages with a stale-banner code")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--calls", nargs="+", metavar="PREFIX")
    ap.add_argument("--l2", action="store_true")
    ap.add_argument("--all-pages", action="store_true",
                    help="with --l2: scan every app literal and print its class")
    ap.add_argument("--h-sub", action="append", default=[], metavar="ANCHOR",
                    help="with --l2: an H_SUBANCHORS prefix (repeatable)")
    ap.add_argument("--scan-prefix", action="append", default=[], metavar="ANCHOR",
                    help="with --l2: a scanned F/H anchor prefix (repeatable)")
    ap.add_argument("--llm", action="store_true")
    ap.add_argument("--getattr", action="store_true")
    ap.add_argument("--tabs", action="store_true")
    ap.add_argument("--prompts", action="store_true")
    ap.add_argument("--page-codes", action="store_true")
    ap.add_argument("--write-baseline", action="store_true")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

    if args.write_baseline:
        return _write_baseline()
    modes = [
        ("calls " + " ".join(args.calls or []), bool(args.calls),
         lambda: _lines_calls(tuple(args.calls))),
        ("l2", args.l2, lambda: _lines_l2(args)),
        ("llm", args.llm, _lines_llm),
        ("getattr", args.getattr, _lines_getattr),
        ("tabs", args.tabs, _lines_tabs),
        ("prompts", args.prompts, _lines_prompts),
        ("page-codes", args.page_codes, _lines_page_codes),
    ]
    todo = [(t, fn) for t, on, fn in modes if on]
    if not todo:
        ap.error("pick at least one mode")
    for title, fn in todo:
        _block(title)
        t0 = time.perf_counter()
        fn()
        print(f"# {title}: {time.perf_counter() - t0:.1f}s (parse time of first-use files included)",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

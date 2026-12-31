"""Decision-consistency Phase 1, D3: check the ratchet's row IDs against the bug register (outside the suite).

Spec c:/tmp/lane_c/dc_phase1/spec_v2.md §5.5. The ratchet test (tests/test_decision_surfaces.py) checks that
every baseline line and every LEAK / OWNER-SPLIT / RE-DECIDES surface NAMES a row, but no test reads the register
(suite inputs only), so this script checks that the names are real and still open:

  * a row ID in `scripts/decision_surface_baseline.tsv` or in `decision_surfaces.SURFACES` that is not an open
    register row (missing, or only in a "## Closed" block): fix the registry / baseline, or log the row;
  * with --class FILE (one row ID per line, '#' comments): a class row that no surface and no baseline line names.

An open row is a register table row (`| Name | ...`) above the first "## Closed" heading.
Run it at each doc sync and paste its output into the reviewer brief. Exit 1 when it finds anything.

    python scripts/decision_surface_rows.py [--class c:/tmp/lane_c/dc_phase1/class_rows.txt]
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from stock_analyzer import decision_surfaces as ds  # noqa: E402
from tests import _decision_surface_ast as dsa  # noqa: E402

_REGISTER = ROOT / "docs" / "bug-register.md"
_BASELINE = ROOT / "scripts" / "decision_surface_baseline.tsv"
_ROW = re.compile(r"^\| ([A-Z][A-Za-z0-9]*) \|")
_TOKENS = {dsa.ROWS_NOISE, dsa.ROWS_RELAY}


def register_rows(text: str) -> tuple[set[str], set[str]]:
    """(open row IDs, every row ID named anywhere in a Closed block)."""
    open_rows: set[str] = set()
    closed_text: list[str] = []
    in_closed = False
    for line in text.splitlines():
        if line.startswith("## "):
            in_closed = line.startswith("## Closed")
        if in_closed:
            closed_text.append(line)
            continue
        m = _ROW.match(line)
        if m:
            open_rows.add(m.group(1))
    closed = set(re.findall(r"\b[A-Z][a-z]+(?:[A-Z][A-Za-z0-9]*)+\b", "\n".join(closed_text)))
    return open_rows, closed


def named_rows() -> dict[str, list[str]]:
    """row ID -> where it is named (surface ids and baseline keys)."""
    out: dict[str, list[str]] = {}
    for s in ds.SURFACES:
        for r in s.rows:
            out.setdefault(r, []).append(f"surface {s.id}")
    for ln in dsa.read_baseline(_BASELINE):
        for r in (t for t in ln.rows.split(",")
                  if t and t not in _TOKENS and not dsa.ROWS_RELAY_SID.match(t)):
            out.setdefault(r, []).append(f"baseline {ln.leg} {ln.key}")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--class", dest="class_file", metavar="FILE")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    open_rows, closed = register_rows(_REGISTER.read_text(encoding="utf-8"))
    named = named_rows()
    bad = 0
    for r in sorted(named):
        if r in open_rows:
            continue
        state = "CLOSED" if r in closed else "MISSING"
        bad += 1
        print(f"{state}\t{r}\t(named by {len(named[r])}: {'; '.join(named[r][:3])}"
              f"{' …' if len(named[r]) > 3 else ''})")
    if args.class_file:
        for line in Path(args.class_file).read_text(encoding="utf-8").splitlines():
            r = line.split("#", 1)[0].strip()
            if r and r not in named:
                bad += 1
                print(f"UNNAMED\t{r}\t(a class row no surface or baseline line names)")
    print(f"# {len(named)} row IDs named; {bad} finding(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

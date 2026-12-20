#!/usr/bin/env python3
"""Read-only: YfBatchDropsTicker step-3 readout from the exported yf_watch_hourly rows.

Pure local file read: no DB, no network, no LLM. The definitions and the pre-registered
D5 trigger are in the stock_analyzer/yf_drop_readout.py module docstring.

Usage:
    1. In the Supabase SQL editor run docs/sql/yf-watch-export.sql (edit its date first),
       then "Download CSV" on the result.
    2. python scripts/yf_drop_readout.py C:/path/to/yf_watch_hourly.csv

Read on or after Fri 2027-01-08.
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stock_analyzer import yf_drop_readout as ydr  # noqa: E402


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python scripts/yf_drop_readout.py <yf_watch_hourly.csv>")
        return 2
    path = Path(argv[1])
    if not path.is_file():
        print(f"not a file: {path}")
        return 2
    with path.open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    print(ydr.report(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

"""Batch 1b C3c-1 (InformOnlyLabels leg (b)): the Market Scanner's "Signal" column names
a MOMENTUM BAND in words that are not buy words. `scanner.momentum_label` / `momentum_tone` /
`relabel` are pure; the app wiring (`_set_scanner_results` re-labels a saved frame,
`_scan_sig_color` is an exact tone map) is pinned by AST."""
import ast
import math
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import constants, scanner
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
_APP = (ROOT / "app.py").read_text(encoding="utf-8")
_TREE = shared_tree(ROOT / "app.py")

OLD_LABELS = ("⬆⬆ Strong Buy", "⬆ Buy", "➡ Hold / Watch", "⬇ Weak", "⬇⬇ Avoid")


# ─── momentum_label boundaries ───────────────────────────────────────────────

@pytest.mark.parametrize("score, expected", [
    (100, scanner.MOMENTUM_STRONG),
    (80, scanner.MOMENTUM_STRONG),
    (79, scanner.MOMENTUM_UP),
    (65, scanner.MOMENTUM_UP),
    (65.0, scanner.MOMENTUM_UP),
    (64.9, scanner.MOMENTUM_NEUTRAL),
    (64, scanner.MOMENTUM_NEUTRAL),
    (45, scanner.MOMENTUM_NEUTRAL),
    (44, scanner.MOMENTUM_WEAK),
    (30, scanner.MOMENTUM_WEAK),
    (29, scanner.MOMENTUM_VERY_WEAK),
    (0, scanner.MOMENTUM_VERY_WEAK),
])
def test_momentum_label_boundaries(score, expected):
    assert scanner.momentum_label(score) == expected


def test_momentum_label_words():
    assert scanner.MOMENTUM_LABELS == (
        "Strong momentum", "Momentum", "Neutral", "Weak", "Very weak")


@pytest.mark.parametrize("bad", [None, float("nan"), float("inf"), "x", True, False, [], {}])
def test_momentum_label_unreadable_is_none(bad):
    assert scanner.momentum_label(bad) is None


def test_band_constants_are_pinned():
    assert constants.SCANNER_MOMENTUM_STRONG_MIN == 80
    assert constants.SCANNER_MOMENTUM_UP_MIN == 65
    assert constants.SCANNER_MOMENTUM_NEUTRAL_MIN == 45
    assert constants.SCANNER_MOMENTUM_WEAK_MIN == 30


def test_no_label_carries_a_buy_or_hold_word():
    for lab in scanner.MOMENTUM_LABELS + (scanner.UNREAD_MOMENTUM_LABEL,):
        low = lab.lower()
        for word in ("buy", "sell", "avoid", "hold", "watch"):
            assert word not in low, (lab, word)


# ─── momentum_tone: exact match only ─────────────────────────────────────────

def test_momentum_tone_maps_every_band():
    assert [scanner.momentum_tone(lab) for lab in scanner.MOMENTUM_LABELS] == [
        "strong", "up", "neutral", "weak", "very_weak"]


@pytest.mark.parametrize("bad", ["⬆ Buy", "⬆⬆ Strong Buy", "Momentum ", "momentum",
                                 "Strong momentum, really", "", "—", None, 65, ["Momentum"]])
def test_momentum_tone_is_exact_match_only(bad):
    assert scanner.momentum_tone(bad) is None


# ─── relabel ─────────────────────────────────────────────────────────────────

def _old_frame():
    df = pd.DataFrame({
        "Ticker": ["A", "B", "C", "D", "E"],
        "Score": [90, 70, 50, 35, 10],
        "Signal": list(OLD_LABELS),
    })
    df.attrs["scan_coverage"] = {"read": 5, "total": 5}
    return df


def test_relabel_replaces_old_labels_from_the_score():
    out = scanner.relabel(_old_frame())
    assert list(out["Signal"]) == [
        "Strong momentum", "Momentum", "Neutral", "Weak", "Very weak"]


def test_relabel_keeps_attrs_and_does_not_mutate_the_input():
    df = _old_frame()
    out = scanner.relabel(df)
    assert out is not df
    assert out.attrs == {"scan_coverage": {"read": 5, "total": 5}}
    assert list(df["Signal"]) == list(OLD_LABELS)       # input untouched
    out.attrs["x"] = 1
    assert "x" not in df.attrs                          # attrs are a copy


def test_relabel_without_a_score_column_returns_the_same_object():
    df = pd.DataFrame({"Ticker": ["A"], "Signal": ["⬆ Buy"]})
    assert scanner.relabel(df) is df


def test_relabel_unreadable_score_reads_a_dash_not_a_band():
    df = pd.DataFrame({"Ticker": ["A", "B"], "Score": [float("nan"), None],
                       "Signal": ["⬆ Buy", "⬆ Buy"]})
    out = scanner.relabel(df)
    assert list(out["Signal"]) == [scanner.UNREAD_MOMENTUM_LABEL] * 2


def test_relabel_empty_frame():
    df = pd.DataFrame({"Ticker": [], "Score": [], "Signal": []})
    out = scanner.relabel(df)
    assert out.empty and list(out.columns) == ["Ticker", "Score", "Signal"]


@pytest.mark.parametrize("obj", [None, "frame", 3, [1, 2], {"Score": [1]}])
def test_relabel_non_dataframe_is_returned_as_given(obj):
    assert scanner.relabel(obj) is obj


# ─── _quick_score uses the band ──────────────────────────────────────────────

def test_quick_score_signal_is_the_momentum_band():
    idx = pd.bdate_range(end="2026-12-18", periods=130)
    closes = [100.0 * (1.004 ** i) for i in range(130)]
    df = pd.DataFrame({"Close": closes, "Volume": [1_000_000.0] * 130}, index=idx)
    row = scanner._quick_score("TST", df)
    assert row is not None
    assert row["Signal"] == scanner.momentum_label(row["Score"]) or (
        # Score is capped at 100 in the row; the band is read before the cap, and both are >= 80
        row["Score"] == 100 and row["Signal"] == scanner.MOMENTUM_STRONG)
    assert row["Signal"] in scanner.MOMENTUM_LABELS
    assert not any(old in row["Signal"] for old in OLD_LABELS)


def test_quick_score_non_finite_score_reads_a_dash_like_relabel(monkeypatch):
    idx = pd.bdate_range(end="2026-12-18", periods=130)
    closes = [100.0 * (1.004 ** i) for i in range(130)]
    df = pd.DataFrame({"Close": closes, "Volume": [1_000_000.0] * 130}, index=idx)
    monkeypatch.setattr(scanner, "_rsi_points", lambda _r: float("nan"))
    row = scanner._quick_score("TST", df)
    assert row is not None and not math.isfinite(row["Score"])
    assert row["Signal"] == scanner.UNREAD_MOMENTUM_LABEL
    # the same word `relabel` writes for that score
    assert list(scanner.relabel(pd.DataFrame({"Score": [row["Score"]], "Signal": ["x"]}))
                ["Signal"]) == [row["Signal"]]


def test_quick_score_source_names_no_buy_word_label():
    src = (ROOT / "stock_analyzer" / "scanner.py").read_text(encoding="utf-8")
    for old in OLD_LABELS:
        assert old not in src


# ─── app wiring (AST) ────────────────────────────────────────────────────────

def _func(name):
    return next(n for n in _TREE.body if isinstance(n, ast.FunctionDef) and n.name == name)


def test_set_scanner_results_assigns_the_relabelled_frame():
    fn = _func("_set_scanner_results")
    hits = []
    for n in ast.walk(fn):
        if (isinstance(n, ast.Assign) and any(
                isinstance(t, ast.Attribute) and t.attr == "scanner_results" for t in n.targets)):
            hits.append(ast.unparse(n.value))
    assert hits == ["_scanner_relabel(df)"]


def test_app_imports_the_scanner_helpers():
    imp = next(n for n in _TREE.body if isinstance(n, ast.ImportFrom)
               and n.module == "stock_analyzer.scanner")
    names = {(a.name, a.asname) for a in imp.names}
    assert ("momentum_tone", "_scanner_momentum_tone") in names
    assert ("relabel", "_scanner_relabel") in names


def test_scan_sig_color_has_no_buy_word_substring_test():
    fn = next(n for n in ast.walk(_TREE)
              if isinstance(n, ast.FunctionDef) and n.name == "_scan_sig_color")
    for n in ast.walk(fn):
        if isinstance(n, ast.Compare) and any(isinstance(op, ast.In) for op in n.ops):
            consts = [c.value for c in ast.walk(n) if isinstance(c, ast.Constant)
                      and isinstance(c.value, str)]
            assert not any("Buy" in c for c in consts), consts
    assert "_scanner_momentum_tone(" in ast.unparse(fn)


def test_scanner_table_names_the_column_momentum_band():
    assert '"Signal": "Momentum band"' in _APP
    assert '.map(_scan_sig_color, subset=["Momentum band"])' in _APP
    assert '.map(_scan_sig_color, subset=["Signal"])' not in _APP

"""BuyWindowSplit Part 2 C3b-6: 🏠 Home's 📋 Watchlist lane writes its held / downgraded cards to the
gate ledger (source "app"), like the 📋 Watchlist page does.

No test imports app.py: AST pins on the write's shape (own try, fresh-build branch only, after the
card loop, db + read-only guards, no recommendation-log row) plus pure behavioural tests on the
builder `gate_ledger.build_watchlist_suppression_rows` the wiring calls, with card dicts shaped like
`watchlist_card.build_card`'s.
"""
from __future__ import annotations

import ast
import pathlib
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import gate_ledger
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_TREE = shared_tree(_ROOT / "app.py")
ET = ZoneInfo("America/New_York")

_BUILDER = "build_watchlist_suppression_rows"


def _lane_fn():
    hits = [n for n in ast.walk(_TREE)
            if isinstance(n, ast.FunctionDef) and n.name == "_home_lane_inputs"]
    assert len(hits) == 1
    return hits[0]


def _name(call):
    f = call.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return f.attr
    return None


def _parents(root):
    out = {}
    for p in ast.walk(root):
        for c in ast.iter_child_nodes(p):
            out[c] = p
    return out


def _call():
    fn = _lane_fn()
    hits = [n for n in ast.walk(fn) if isinstance(n, ast.Call) and _name(n) == _BUILDER]
    assert len(hits) == 1
    return fn, hits[0]


def _ancestors(node, parents):
    out = []
    while node in parents:
        node = parents[node]
        out.append(node)
    return out


def _kw(call, key):
    hits = [k.value for k in call.keywords if k.arg == key]
    return ast.unparse(hits[0]) if hits else None


# ── AST: the write's shape ───────────────────────────────────────────────────
def test_the_builder_is_called_with_source_app_now_et_and_held_tickers():
    _, call = _call()
    assert _kw(call, "source") == "'app'"
    assert _kw(call, "now_et") == "_now"
    assert _kw(call, "held_tickers") == "_held"
    assert _kw(call, "rec_date") == "_today"


def test_the_write_sits_under_the_db_and_read_only_guards():
    fn, call = _call()
    guards = [ast.unparse(a.test) for a in _ancestors(call, _parents(fn)) if isinstance(a, ast.If)]
    assert any("db.has_db()" in g and "_readonly" in g and "not " in g for g in guards)


def test_the_write_has_its_own_try_that_stores_a_save_result():
    fn, call = _call()
    parents = _parents(fn)
    tries = [a for a in _ancestors(call, parents) if isinstance(a, ast.Try)]
    inner = tries[0]                      # the innermost try around the call: its own, not the lane's
    assert [ast.unparse(h.type) for h in inner.handlers] == ["Exception"]
    assert "save_gate_suppressions" in ast.unparse(inner)
    assert "_wl_lane_gate_ledger_save_result" in ast.unparse(fn)
    # the save-result store sits next to the try (a sibling in the guard's body), never inside it
    assert "_wl_lane_gate_ledger_save_result" not in ast.unparse(inner)


def test_the_write_is_in_the_fresh_build_branch_after_the_card_loop_only():
    fn, call = _call()
    parents = _parents(fn)
    # the fresh-build branch is the `elif _names:` arm: an If whose test is `_names` sitting in the
    # orelse of the cache-hit If (test reads `_prev`)
    fresh = [a for a in _ancestors(call, parents)
             if isinstance(a, ast.If) and ast.unparse(a.test) == "_names"]
    assert len(fresh) == 1
    fresh = fresh[0]
    hit = parents[fresh]
    assert isinstance(hit, ast.If) and "_prev" in ast.unparse(hit.test)
    assert fresh in hit.orelse            # not reachable on a cache hit
    # after the card loop: a statement of the branch's own body that follows `for _tk in _names`
    loops = [s for s in fresh.body if isinstance(s, ast.For) and ast.unparse(s.target) == "_tk"]
    assert len(loops) == 1
    guard = [a for a in _ancestors(call, parents) if isinstance(a, ast.If) and a in fresh.body]
    assert guard and guard[-1].lineno > loops[0].end_lineno


def test_home_still_writes_no_rec_log_row_and_the_only_db_write_is_the_ledger():
    fn = _lane_fn()
    names = {_name(n) for n in ast.walk(fn) if isinstance(n, ast.Call)}
    assert "save_recommendations" not in names
    assert "build_enter_now_rows" not in names
    writes = {n.func.attr for n in ast.walk(fn)
              if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
              and isinstance(n.func.value, ast.Name) and n.func.value.id == "db"
              and n.func.attr.startswith(("save", "upsert", "insert", "delete", "update",
                                          "release", "write"))}
    assert writes == {"save_gate_suppressions"}


def test_the_lane_writes_only_through_the_builder_it_filters():
    # a cache-hit run never reaches the call: the cards a hit returns are `_prev["cards"]`
    fn = _lane_fn()
    src = ast.unparse(fn)
    assert src.count(_BUILDER + "(") == 1


# ── pure: the rows the wiring would write ────────────────────────────────────
def _stretch_card(ticker="XYZ", action="ENTRY_HELD", kind="entry_stretch", **kw):
    """A card shaped like `watchlist_card.build_card`'s ENTRY_HELD stretch card (the keys the
    builder reads: suppression_kind, action, ticker, price, score, gate_value, gate_threshold)."""
    card = {"ticker": ticker, "action": action, "score": 72.0, "price": 108.0,
            "suppression_kind": kind, "gate_value": 4.0, "gate_threshold": 3.5}
    card.update(kw)
    return card


_OPEN = datetime(2026, 12, 23, 10, 0, tzinfo=ET)       # a Wednesday, after the 09:30 open
_PRE = datetime(2026, 12, 23, 8, 0, tzinfo=ET)


def _rows(cards, now=_OPEN, held=None, sectors=None):
    return gate_ledger.build_watchlist_suppression_rows(
        cards, rec_date=date(2026, 12, 23), source="app", sector_by_ticker=sectors,
        held_tickers=held, now_et=now)


def test_a_stretch_held_lane_card_writes_one_app_g40_row():
    rows = _rows([_stretch_card()], sectors={"XYZ": "Technology"})
    assert len(rows) == 1
    r = rows[0]
    assert r["source"] == "app" and r["gate_id"] == "G-40"
    assert r["ticker"] == "XYZ" and r["sector"] == "Technology"
    assert r["rec_date"] == "2026-12-23" and r["price_at_suppress"] == 108.0


def test_an_enter_now_lane_card_writes_no_row():
    assert _rows([_stretch_card(action="ENTER_NOW", kind=None)]) == []
    assert _rows([{"ticker": "ABC", "action": "ENTER_NOW", "score": 80.0, "price": 50.0}]) == []


def test_a_held_ticker_entry_hold_writes_no_row():
    assert _rows([_stretch_card()], held={"xyz"}) == []
    assert [r["gate_id"] for r in _rows([_stretch_card()], held={"OTHER"})] == ["G-40"]


def test_a_pre_open_clock_on_a_trading_day_writes_nothing():
    assert _rows([_stretch_card()], now=_PRE) == []


def test_a_near_entry_downgrade_card_writes_its_fit_row():
    card = _stretch_card(ticker="XOM", action="NEAR_ENTRY", kind="sector",
                         gate_value=40.0, gate_threshold=35.0)
    rows = _rows([card], held={"XOM"})            # a held name keeps its G-05 / G-06 / G-13 row
    assert [r["gate_id"] for r in rows] == ["G-05"]


def test_a_card_missing_a_sector_key_still_writes_its_row_with_no_sector():
    rows = _rows([_stretch_card()], sectors={})
    assert len(rows) == 1 and rows[0]["sector"] is None

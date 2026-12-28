"""BuyWindowSplit Part 2 C3b-8a: app.py's wiring of `lane_room_links` (render only; no test imports app.py).

* AST pins on `_publish_new_position_budget`: the extension runs only when the lane is wired, after
  the lane merge and before the post-pass, from the SAME one allocations read and the held set the
  lane decision used.
* AST pins on `_lane_room_links_brief` and (C4g) its extracted measuring block `_room_link_states`: the
  brief reads `_today_et()` once and hands it over, the helper keys the memo and `measure` on that
  `today` and reads no clock; the failure path returns the worst case, never Grow-only; the ETF Grow
  pick loads the ETF lane's way (`load_all(ticker)`, a different `st.cache_data` key from
  `load_all(ticker, "6mo")`); no `.get(...) or {}` / `or []`.
* The helper is EXECUTED here: its source is cut out of app.py and run against a stubbed session
  and spy loaders, so the bundle map (`_grow_composites` first, only the missing names loaded), the
  per-ET-day pair memo and the 5-minute negative load memo are exercised, not just grepped.
* Both versions are 14 and equal, and the golden file carries only 14.
"""
import ast
import datetime
import json
import pathlib
import re
from functools import lru_cache
from types import SimpleNamespace

import pytest

from stock_analyzer import daily_briefing, group_cap_surfaces
from stock_analyzer import daily_budget as dbud
from stock_analyzer import lane_room_links as L
from tests._ast_cache import shared_tree, source_segment
from tests.test_cap_room import MON, _closes, _entry, _rets
from tests.test_lane_room_links import _bundles, _gcard, _gpick, _grow

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_APP = _ROOT / "app.py"
_TREE = shared_tree(_APP)


def _fn(name):
    hits = [n for n in ast.walk(_TREE) if isinstance(n, ast.FunctionDef) and n.name == name]
    assert len(hits) == 1, (name, len(hits))
    return hits[0]


def _name(call):
    f = call.func
    return f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else None)


def _calls(node, name):
    return [n for n in ast.walk(node) if isinstance(n, ast.Call) and _name(n) == name]


@lru_cache(maxsize=None)
def _src_of(name):
    return source_segment(_APP.read_text(encoding="utf-8"), _fn(name))


# ═════════════════ _publish_new_position_budget ═════════════════
def test_publish_calls_the_helper_once_under_lane_inputs_between_merge_and_postpass():
    fn = _fn("_publish_new_position_budget")
    (call,) = _calls(fn, "_lane_room_links_brief")
    (merge,) = [c for c in _calls(fn, "merge_brief") if len(c.args) == 3]       # the sized merge
    (post,) = _calls(fn, "postpass")
    assert merge.lineno < call.lineno < post.lineno
    # it sits in an `if lane_inputs is not None:` of its own
    owners = [n for n in ast.walk(fn) if isinstance(n, ast.If) and call in list(ast.walk(n))
              and "lane_inputs is not None" in ast.unparse(n.test)]
    assert owners
    assert [ast.unparse(a) for a in call.args] == ["_brief", "_allocs", "_held"]
    assert isinstance(post.args[0], ast.Name) and post.args[0].id == "_brief"


def test_publish_initialises_held_before_the_lane_leg_and_takes_it_from_the_lane_decision():
    fn = _fn("_publish_new_position_budget")
    body = ast.unparse(fn)
    assert body.index("_held = None") < body.index("_lane_held_sold(")
    (held_call,) = _calls(fn, "_lane_held_sold")
    (decide,) = _calls(fn, "decide")
    assert [ast.unparse(a) for a in decide.args][6] == "_held"
    assert len(_calls(fn, "_budget_strict_allocations")) == 1               # still ONE allocations read


def test_no_constant_is_compared_in_the_helper_or_the_call_site():
    for name in ("_lane_room_links_brief", "_room_link_states", "_publish_new_position_budget"):
        tree = _fn(name)
        for node in ast.walk(tree):
            if isinstance(node, ast.Compare):
                text = ast.unparse(node)
                assert not re.search(r"\b[A-Z][A-Z_]{4,}\b", text), text


# ═════════════════ _lane_room_links_brief: shape ═════════════════
def test_the_brief_reads_today_once_and_the_helper_shares_it_with_the_memo_key_and_measure():
    fn = _fn("_lane_room_links_brief")
    (read,) = _calls(fn, "_today_et")
    (call,) = _calls(fn, "_room_link_states")                   # C4g: the measuring block is extracted
    assert call.args[1] is read
    assert ast.unparse(call.args[0]) == "_names['pairs']"
    assert {k.arg: ast.unparse(k.value) for k in call.keywords} == {"grow": "_grow", "now": "_now_et()"}
    assert not _calls(fn, "measure") and not _calls(fn, "load_all")
    helper = _fn("_room_link_states")
    (measure,) = _calls(helper, "measure")
    assert isinstance(measure.args[2], ast.Name) and measure.args[2].id == "today"
    body = ast.unparse(helper)
    assert "today.isoformat()" in body
    assert not _calls(helper, "_today_et") and not _calls(helper, "_now_et")      # the caller's clock
    assert "date.today" not in body and "utcnow" not in body


def test_the_failure_path_returns_the_worst_case_never_grow_only():
    fn = _fn("_lane_room_links_brief")
    outer = [t for t in fn.body if isinstance(t, ast.Try)]
    assert len(outer) == 1 and len(outer[0].handlers) == 1
    h = outer[0].handlers[0]
    assert "logging.warning" in ast.unparse(h)
    (ret,) = [n for n in ast.walk(h) if isinstance(n, ast.Return)]
    assert ast.unparse(ret.value) == "_lrl.extend_brief(brief, _names, {})"
    # when no name joins, the brief is returned as given
    assert "return brief" in ast.unparse(fn)


def test_the_failed_branch_extends_with_no_states_before_any_measure_or_memo_write():
    fn = _fn("_lane_room_links_brief")
    (iff,) = [n for n in fn.body if isinstance(n, ast.If) and "failed" in ast.unparse(n.test)]
    assert ast.unparse(iff.test) == "_names.get('failed')"
    assert "logging.warning" in ast.unparse(iff)
    (ret,) = [n for n in ast.walk(iff) if isinstance(n, ast.Return)]
    assert ast.unparse(ret.value) == "_lrl.extend_brief(brief, _names, {})"
    assert not _calls(iff, "measure") and not _calls(iff, "load_all")
    assert not _calls(iff, "_parallel_load_all") and "session_state" not in ast.unparse(iff)
    # it comes right after the `_names is None` return and before the try that measures
    idx = fn.body.index(iff)
    assert "_names is None" in ast.unparse(fn.body[idx - 1].test)
    assert isinstance(fn.body[idx + 1], ast.Try)


def test_a_failed_name_decision_is_executed_without_loading_or_a_memo_write(monkeypatch):
    g = _grow([_gpick("P")], [_gcard("W")])
    session = {"_grow_composites": {}}
    failed = {"base": ["P"], "extra": ["W"], "pairs": [("P", "W")], "failed": True}
    monkeypatch.setattr(L, "link_names", lambda *_a: failed)
    out, calls = _run(session, _brief_of(g))
    assert calls == {"parallel": [], "single": []}
    assert "_lane_link_pairs_memo" not in session and "_lane_link_load_fail" not in session
    assert out["grow_today"]["room_links"]["neighbours"] == {"P": ["W"], "W": ["P"]}
    assert out["grow_today"]["room_links"]["worst"] == ["P", "W"]


def test_etf_picks_load_the_etf_lanes_way_and_the_rest_through_the_parallel_loader():
    fn = _fn("_room_link_states")
    singles = _calls(fn, "load_all")
    assert len(singles) == 1 and len(singles[0].args) == 1 and not singles[0].keywords
    (par,) = _calls(fn, "_parallel_load_all")
    assert len(par.args) == 1 and not par.keywords                          # the default 6mo period
    assert _calls(fn, "etf_pick_names")


def test_bundles_start_from_the_grow_composites_session_key():
    body = _src_of("_room_link_states")
    assert '"_grow_composites"' in body and "candidate_bundles(" in body


def test_no_offline_sentinel_collapse_in_the_helper():
    for fn in (_fn("_lane_room_links_brief"), _fn("_room_link_states")):
        for node in ast.walk(fn):
            if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
                first = node.values[0]
                assert not (isinstance(first, ast.Call) and _name(first) == "get"), ast.unparse(node)


def test_the_two_memos_are_not_coordination_caches():
    from stock_analyzer import coord_freshness
    reg = repr(coord_freshness.__dict__)
    assert "_lane_link_pairs_memo" not in reg and "_lane_link_load_fail" not in reg


# ═════════════════ _lane_room_links_brief: executed ═════════════════
ET = datetime.timezone(datetime.timedelta(hours=-5))
TODAY = datetime.date(2026, 12, 21)
NOW = datetime.datetime(2026, 12, 21, 10, 3, tzinfo=ET)
NEXT_BUCKET = datetime.datetime(2026, 12, 21, 10, 8, tzinfo=ET)


def _run(session, brief, allocs=None, held=("X", "Y"), *, today=TODAY, now=NOW, loaded=None,
         etf_loaded=None, boom=False):
    """`_lane_room_links_brief` cut out of app.py, bound to a stubbed session and spy loaders.
    Returns (result, calls) where calls = {"parallel": [[tickers]], "single": [ticker]}."""
    calls = {"parallel": [], "single": []}

    def _parallel(tickers, period="6mo"):
        calls["parallel"].append(list(tickers))
        if boom:
            raise RuntimeError("yahoo down")
        return {t: (loaded or {}).get(t) for t in tickers}

    def _single(t):
        calls["single"].append(t)
        return (etf_loaded or {}).get(t)

    ns = {"st": SimpleNamespace(session_state=session), "_today_et": lambda: today,
          "_now_et": lambda: now, "group_cap_surfaces": group_cap_surfaces,
          "load_all": _single, "_parallel_load_all": _parallel}
    exec(compile(_src_of("_room_link_states"), "<app.py>", "exec"), ns)       # C4g: the extracted block
    exec(compile(_src_of("_lane_room_links_brief"), "<app.py>", "exec"), ns)
    return ns["_lane_room_links_brief"](brief, {} if allocs is None else allocs, set(held)), calls


def _brief_of(g):
    return {"act_today": [], "grow_today": g}


def test_grow_composites_come_first_and_only_the_missing_names_load():
    bd = _bundles()
    g = _grow([_gpick("P")], [_gcard("W")])
    session = {"_grow_composites": {"P": bd["P"]}}
    out, calls = _run(session, _brief_of(g), loaded={"W": bd["W"]})
    assert calls == {"parallel": [["W"]], "single": []}
    assert out["grow_today"]["room_links"]["neighbours"] == {"P": ["W"], "W": ["P"]}
    assert out["grow_today"]["room_links"]["worst"] == []                  # a confirmed link
    # every name already in the composites: nothing loads at all
    out2, calls2 = _run({"_grow_composites": {"P": bd["P"], "W": bd["W"]}}, _brief_of(g))
    assert calls2 == {"parallel": [], "single": []}
    assert out2["grow_today"]["room_links"] == out["grow_today"]["room_links"]
    # the input is never mutated
    assert "room_links" not in g


def test_an_etf_grow_pick_loads_with_one_positional_argument():
    bd = _bundles()
    etf = dict(_gpick("ETFP"), asset_type="etf")
    g = _grow([etf], [_gcard("W")])
    out, calls = _run({"_grow_composites": {}}, _brief_of(g),
                      loaded={"W": bd["W"]}, etf_loaded={"ETFP": bd["P"]})
    assert calls == {"parallel": [["W"]], "single": ["ETFP"]}
    assert out["grow_today"]["room_links"]["neighbours"] == {"ETFP": ["W"], "W": ["ETFP"]}


def test_a_pair_is_measured_once_per_et_day_and_another_days_memo_is_ignored():
    bd = _bundles()
    g = _grow([_gpick("P")], [_gcard("W")])
    session = {"_grow_composites": {"P": bd["P"]}}
    _out, c1 = _run(session, _brief_of(g), loaded={"W": bd["W"]})
    assert c1["parallel"] == [["W"]]
    memo = session["_lane_link_pairs_memo"]
    assert memo == {"day": TODAY.isoformat(), "pairs": {("P", "W"): "linked"}}
    out2, c2 = _run(session, _brief_of(g), loaded={"W": bd["W"]})              # same day: no load
    assert c2 == {"parallel": [], "single": []}
    assert out2["grow_today"]["room_links"]["neighbours"] == {"P": ["W"], "W": ["P"]}
    stale = {"_grow_composites": {"P": bd["P"]},
             "_lane_link_pairs_memo": {"day": "2026-12-18", "pairs": {("P", "W"): "clear"}}}
    out3, c3 = _run(stale, _brief_of(g), loaded={"W": bd["W"]})                # another day: ignored
    assert c3["parallel"] == [["W"]]
    assert out3["grow_today"]["room_links"]["neighbours"] == {"P": ["W"], "W": ["P"]}
    assert stale["_lane_link_pairs_memo"]["day"] == TODAY.isoformat()


def test_a_failed_load_is_not_retried_in_the_same_bucket_and_is_retried_in_the_next():
    bd = _bundles()
    g = _grow([_gpick("P")], [_gcard("W")])
    session = {"_grow_composites": {"P": bd["P"]}}
    out, c1 = _run(session, _brief_of(g), loaded={})                           # W fails to load
    assert c1["parallel"] == [["W"]]
    assert out["grow_today"]["room_links"]["worst"] == ["P", "W"]              # unmeasured = linked
    assert "_lane_link_pairs_memo" not in session                              # never cached
    assert session["_lane_link_load_fail"]["tickers"] == {"W"}
    _out2, c2 = _run(session, _brief_of(g), loaded={"W": bd["W"]}, now=NOW.replace(minute=4))
    assert c2["parallel"] == []                                                # same 5-minute bucket
    out3, c3 = _run(session, _brief_of(g), loaded={"W": bd["W"]}, now=NEXT_BUCKET)
    assert c3["parallel"] == [["W"]]                                           # next bucket: retried
    assert out3["grow_today"]["room_links"]["worst"] == []
    assert session["_lane_link_pairs_memo"]["pairs"] == {("P", "W"): "linked"}


def test_a_loader_crash_reads_every_pair_as_linked_never_grow_only():
    g = _grow([_gpick("P")], [_gcard("W"), _gcard("E")])
    session = {"_grow_composites": {}}
    out, calls = _run(session, _brief_of(g), boom=True)
    assert calls["parallel"]
    rl = out["grow_today"]["room_links"]
    assert rl["neighbours"] == {"E": ["P", "W"], "P": ["E", "W"], "W": ["E", "P"]}
    assert rl["worst"] == ["E", "P", "W"]


def test_nothing_extra_or_a_held_day_returns_the_same_brief_and_loads_nothing():
    g = _grow([_gpick("P")], [])
    b = _brief_of(g)
    out, calls = _run({}, b)
    assert out is b and calls == {"parallel": [], "single": []}
    held = _brief_of(_grow([_gpick("P")], [_gcard("W")], entry_hold={"check": "trend"}))
    out2, calls2 = _run({}, held)
    assert out2 is held and calls2 == {"parallel": [], "single": []}
    junk, calls3 = _run({}, "not a brief")
    assert junk == "not a brief" and calls3 == {"parallel": [], "single": []}


def test_an_unreadable_composites_value_is_treated_as_no_bundles():
    bd = _bundles()
    g = _grow([_gpick("P")], [_gcard("W")])
    out, calls = _run({"_grow_composites": "junk"}, _brief_of(g), loaded={"W": bd["W"], "P": bd["P"]})
    assert calls["parallel"] == [["P", "W"]]
    assert out["grow_today"]["room_links"]["neighbours"] == {"P": ["W"], "W": ["P"]}


# ═════════════════ the version bump ═════════════════
def test_both_sizing_versions_are_14_and_equal_and_the_golden_carries_only_14():
    # 13 -> 14 with BuyWindowSplit Part 2 C3b-8b (2026-12-26); the version 13 lines stay pinned
    assert dbud.BUDGET_SIZING_VERSION == daily_briefing.SIZING_FORMULA_VERSION == 14
    src = (_ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    assert re.search(r"^#\s+13 = BuyWindowSplit Part 2 C3b-8a \(2026-12-26\)", src, re.M)
    bsrc = (_ROOT / "stock_analyzer" / "daily_budget.py").read_text(encoding="utf-8")
    assert "# Version 13 (BuyWindowSplit Part 2 C3b-8a, 2026-12-26)" in bsrc
    text = (_ROOT / "tests" / "fixtures" / "grow_today_golden.json").read_text(encoding="utf-8")
    assert set(re.findall(r'"sizing_version":\s*(\d+)', text)) == {"14"}
    assert json.loads(text)


def test_the_architecture_list_names_14_and_keeps_the_version_13_cron_note():
    arch = (_ROOT / "docs" / "architecture.md").read_text(encoding="utf-8")
    assert "currently `14`" in arch
    assert "14 = BuyWindowSplit Part 2 C3b-8b" in arch
    assert "cron rows stamped 13 carry no cron sizing change" in arch

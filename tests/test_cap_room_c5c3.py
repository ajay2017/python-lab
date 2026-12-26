"""ClusterWeightUncapped C5c-3 (TabGroupRoomAfterEmail): a page read later than 🏠 Home's budget
states no group-room number that a later buy email may already have used.

Spec: c5c planner spec §C5c-3, as corrected by the Opus review FIX-FIRST (2026-12-25):
- 🏠 Home stamps its budget cache with `alloc_tickers`, the tickers of the allocation map the
  budget was built from (`cluster_watch.budget_alloc_stamp`; None when that map was unreadable).
- `group_line(..., allocs=)`: when `allocs` is PASSED, a room NUMBER is stated only when `allocs` is
  a dict and every one of its tickers is in the budget's `alloc_tickers`. The allocation table is
  first-writer-wins per (day, ticker) and a row only ever gains `released_at` (frees room), so a
  covered map can't have used more room than the budget counted. Not covered: a visible clause says
  why no number is stated. The number-free sentences (no room left / today's buys use the rest)
  stay: a later email only uses more room.
- Not passed (🏠 Home's own Notices call, built in the same render) = unchanged.
- 🏆 Health (`health_decisions.build` → `correlation_line` → `_group_part`) passes it through.
No app.py import: AST only. Tests read only suite inputs.
"""
from __future__ import annotations

import ast
import datetime
import pathlib

import pytest

from stock_analyzer import cluster_watch as cw
from stock_analyzer import health_decisions as hd
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP_PY = _ROOT / "app.py"

HEAD = "🕸 Correlated-group cap:"
TAIL = (" No group trim: the app sells on stops, Sell calls and the sector and single-name caps, "
        "not on group weight.")
PRE = (f"{HEAD} ANT, CRWD, OKTA move together and are 31.8% of your holdings "
       "(linked as of the Fri Dec 18 close; weights at today's prices), under your 35% group cap. "
       "No add to these three is held for group weight today; any size Grow Today gives one of "
       "them, and any size Grow Today, 📋 Watchlist, 📈 Analysis, 🏠 Research or a buy email gives a new buy that moves with them, keeps "
       "the group at or under 35% after the trade; a new buy is held when the holdings it moves "
       "with together reach 35%, or when its link to them can't be measured.")
NUMBER = (" After today's emailed buys and the buys 🏠 Home sizes, the group cap limits a further "
          "buy into the group to 3.0% of your holdings today.")
ROOM = PRE + NUMBER + TAIL
LATER = PRE + (" No room figure here: a buy email came after 🏠 Home's last check and may have "
               "used some of the group's room.") + TAIL
UNCHECKED = PRE + (" No room figure here: today's buy emails couldn't be checked against 🏠 Home's "
                   "last check.") + TAIL
USED_UP = PRE + (" Today's emailed buys and the buys 🏠 Home sizes use the rest of the group's room, so the "
                 "group cap allows no further buy into the group today.") + TAIL
TOP = ["ANT", "CRWD", "OKTA"]
WED = datetime.date(2026, 12, 23)
_MISSING = object()


def _read():
    comps = [{"tickers": list(TOP), "lo": 31.8}]
    return {"state": "ok", "as_of": "2026-12-18", "need": 20, "cap": 35.0, "components": comps,
            "groups": [0], "unmeasured": []}


def _budget(alloc_tickers=("ANT",), left=3.0, committed=2.0):
    b = {"state": "ok", "day": "2026-12-23", "computed_at": "2026-12-23T09:50:00-05:00",
         "rooms": {"state": "ok", "reason": None, "sectors": [],
                   "groups": [{"label": "ANT, CRWD, OKTA", "members": list(TOP), "used_pct": 30.0,
                               "committed_pct": committed, "left_pct": left, "worst": False}]}}
    if alloc_tickers is not _MISSING:
        b["alloc_tickers"] = list(alloc_tickers) if isinstance(alloc_tickers, tuple) else alloc_tickers
    return b


def _row(created_at="2026-12-23T14:45:00+00:00", released_at=None):
    return {"shares": 3.0, "dollars": 600.0, "source": "scan", "created_at": created_at,
            "released_at": released_at}


def _line(allocs, budget=None):
    return cw.group_line(_read(), budget=budget if budget is not None else _budget(), today=WED,
                         allocs=allocs)


# ── the stamp ───────────────────────────────────────────────────────────────────────────────────
def test_the_stamp_is_the_sorted_upper_tickers_of_a_readable_map():
    assert cw.budget_alloc_stamp({"nvda": _row(), "ANT": _row()}) == ["ANT", "NVDA"]
    assert cw.budget_alloc_stamp({}) == []


@pytest.mark.parametrize("bad", [None, [], "rows", 0])
def test_an_unreadable_map_stamps_none(bad):
    assert cw.budget_alloc_stamp(bad) is None


# ── T15: the number only when the page's allocations are all ones the budget counted ─────────────
def test_not_passed_keeps_the_room_number():
    assert cw.group_line(_read(), budget=_budget(), today=WED) == ROOM
    assert cw.group_line(_read(), budget=_budget(_MISSING), today=WED) == ROOM


@pytest.mark.parametrize("allocs, stamp", [
    ({}, ()),
    ({}, ("ANT",)),                          # a row the budget counted is gone from this read: never
    ({"ANT": _row()}, ("ANT",)),             # happens (first writer wins), and it only frees room
    ({"ant": _row()}, ("ANT",)),
    ({"ANT": _row(released_at="2026-12-23T15:00:00+00:00")}, ("ANT",)),   # released since: frees room
])
def test_allocations_the_budget_counted_keep_the_number(allocs, stamp):
    assert _line(allocs, _budget(stamp)) == ROOM


def test_the_race_an_email_between_homes_allocation_read_and_its_stamp_states_no_number():
    """Home read `{}` from its 5-minute allocation cache, the scan email wrote NVDA, Home re-stamped
    `computed_at` later from the same cached `{}`: NVDA's `created_at` is BEFORE `computed_at`, but
    the budget never counted it."""
    assert _line({"NVDA": _row("2026-12-23T14:47:00+00:00")}, _budget(())) == LATER


@pytest.mark.parametrize("allocs", [
    {"ANT": _row(), "NVDA": _row("2026-12-23T16:30:00+00:00")},
    {"NVDA": _row(released_at="2026-12-23T16:40:00+00:00")},   # released later rows too: conservative
    {"NVDA": "malformed row"},
])
def test_a_ticker_the_budget_did_not_count_states_no_number(allocs):
    assert _line(allocs, _budget(("ANT",))) == LATER


@pytest.mark.parametrize("allocs", [None, [], "rows", 0])
def test_unreadable_allocations_state_no_number(allocs):
    assert _line(allocs) == UNCHECKED


@pytest.mark.parametrize("stamp", [_MISSING, None, "ANT", 5, {"ANT": 1}])
def test_a_budget_without_a_readable_stamp_states_no_number(stamp):
    assert _line({}, _budget(stamp)) == UNCHECKED
    assert _line({"ANT": _row()}, _budget(stamp)) == UNCHECKED


def test_the_number_free_sentences_stay_after_a_later_email():
    """A later email only uses MORE room, so "no further buy" stays true."""
    b = _budget(("ANT",), left=0.0, committed=5.0)
    for allocs in ({"NVDA": _row()}, None, {}):
        assert _line(allocs, b) == USED_UP
    assert cw.group_line(_read(), budget=b, today=WED) == USED_UP


def test_the_at_cap_and_unread_lines_are_unchanged_by_allocs():
    at_cap = _read()
    at_cap["components"][0]["lo"] = 36.0
    for allocs in (None, {}, {"NVDA": _row()}):
        assert (cw.group_line(at_cap, budget=_budget(), today=WED, allocs=allocs)
                == cw.group_line(at_cap, budget=_budget(), today=WED))
        assert cw.group_line(None, budget=_budget(), today=WED, allocs=allocs) == cw.group_line(None)


def test_no_budget_or_another_day_still_states_the_plain_line():
    assert _line({"NVDA": _row()}, budget={}) == PRE + TAIL
    b = _budget()
    b["day"] = "2026-12-22"
    assert _line({"NVDA": _row()}, b) == PRE + TAIL


# ── 🏆 Health passes it through ──────────────────────────────────────────────────────────────────
def _add_view():
    e = cw.add_blocks_cache_entry({}, {}, day=WED, epoch=1, corr_coverage={"left_out": []})
    return cw.add_blocks_from_cache(e, WED, 1)


@pytest.mark.parametrize("allocs, expect", [({"NVDA": _row()}, LATER), (None, UNCHECKED),
                                            ({"ANT": _row()}, ROOM)])
def test_health_correlation_line_relays_the_guarded_group_line(allocs, expect):
    t = hd.correlation_line(_read(), _add_view(), _budget(), WED, allocs=allocs)["text"]
    assert t.startswith(expect[:-len(TAIL)])
    assert t.startswith(cw.group_line(_read(), _budget(), WED, allocs=allocs) + " ")


def test_health_correlation_line_without_allocs_is_unchanged():
    t = hd.correlation_line(_read(), _add_view(), _budget(), WED)["text"]
    assert t.startswith(ROOM + " ")


def test_health_build_passes_allocs_to_the_diversification_line():
    kw = dict(recs=None, beta_decision=None, group_read=_read(), add_view=_add_view(),
              budget=_budget(), today=WED, read=None, port_df=None)
    later = hd.build(**kw, allocs={"NVDA": _row()})["diversification"]["text"]
    assert "No room figure here: a buy email came after" in later
    assert NUMBER.strip() not in later
    assert NUMBER.strip() in hd.build(**kw)["diversification"]["text"]


# ── wiring pins (AST) ───────────────────────────────────────────────────────────────────────────
def _tree():
    return shared_tree(_APP_PY)


def _func(name):
    (fn,) = [n for n in _tree().body if isinstance(n, ast.FunctionDef) and n.name == name]
    return fn


def _group_line_calls():
    return [n for n in ast.walk(_tree())
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == "group_line" and isinstance(n.func.value, ast.Name)
            and n.func.value.id == "cluster_watch"]


def test_only_the_tab_call_passes_the_strict_allocations():
    calls = _group_line_calls()
    assert len(calls) == 2
    tab = [c for c in calls if isinstance(c.args[0], ast.Name) and c.args[0].id == "_pi_group_read"]
    home = [c for c in calls if c not in tab]
    assert len(tab) == 1 and len(home) == 1
    assert [k.arg for k in tab[0].keywords] == ["budget", "today", "allocs"]
    assert ast.unparse(tab[0].keywords[2].value) == "_budget_strict_allocations()"
    assert [k.arg for k in home[0].keywords] == ["budget", "today"]


def test_the_health_build_call_passes_the_strict_allocations():
    calls = [n for n in ast.walk(_tree()) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute) and n.func.attr == "build"
             and isinstance(n.func.value, ast.Name) and n.func.value.id == "health_decisions"]
    assert len(calls) == 1
    kw = {k.arg: ast.unparse(k.value) for k in calls[0].keywords}
    assert kw.get("allocs") == "_budget_strict_allocations()"


def test_home_stamps_the_budget_with_the_same_allocations_it_built_it_from():
    fn = _func("_publish_new_position_budget")
    reads = [n for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
             and n.func.id == "_budget_strict_allocations"]
    assert len(reads) == 1, "read the allocations ONCE: the budget and its stamp must share one map"
    (assign,) = [n for n in ast.walk(fn) if isinstance(n, ast.Assign) and n.value is reads[0]]
    local = assign.targets[0].id
    (post,) = [n for n in ast.walk(fn) if isinstance(n, ast.Call)
               and isinstance(n.func, ast.Attribute) and n.func.attr == "postpass"]
    assert isinstance(post.args[3], ast.Name) and post.args[3].id == local
    stamps = [n for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
              and n.func.attr == "budget_alloc_stamp"]
    assert len(stamps) == 1
    assert isinstance(stamps[0].args[0], ast.Name) and stamps[0].args[0].id == local
    assert '"alloc_tickers"' in ast.unparse(fn) or "'alloc_tickers'" in ast.unparse(fn)

"""BuyWindowSplit Part 2 C4c-1: the pure pieces C4c wires (nothing here is wired into app.py yet).

  a  watchlist_card.build_checked: the page's two-pass price check (and Home's lane variant)
  b  page_sizing: a callable `wl_ready`, `watchlist_members`, the reserved-room tail on a withdrawn name
  c  watchlist_mirror: `sizes_label`, `no_share_view`, `card_view(no_share=)`
  d  buy_size.f255_cause (and `_f255_view` byte-identical to its pre-extraction literals)
  e  budget_room.watchlist_release_offered (a reserved HOME_WITHDRAWN row offers the release)
  f  the two budget_view min notes   g  the sizing_path no-size caption
"""
import ast
import pathlib

import pandas as pd
import pytest

from stock_analyzer import budget_room, budget_view, buy_size, daily_budget, db, entry_rr_hold
from stock_analyzer import page_sizing as ps
from stock_analyzer import sizing_path, watchlist_card
from stock_analyzer import watchlist_mirror as wm
from stock_analyzer.constants import NET_CAPITAL_POSITION_CAP_PCT, SINGLE_NAME_CEILING
from tests.test_page_sizing_c4a import (NOW, TODAY, _alloc, _ask, _home, _lane, _plan, _st, _wd)

ROOT = pathlib.Path(__file__).resolve().parent.parent


# ═══ a. build_checked ═════════════════════════════════════════════════════════
class _Rec:
    """Recorders for `build_card`, `read_price_check`, `in_lane` and `price_held_for`."""

    def __init__(self, monkeypatch, actions, lanes=(None,), disputed=False):
        self.builds, self.reads, self.lane_calls, self.held_calls = [], [], [], []
        self._actions = list(actions)
        self._lanes = list(lanes)
        self._disputed = disputed
        monkeypatch.setattr(watchlist_card, "build_card", self._build)
        monkeypatch.setattr(entry_rr_hold, "in_lane", self._in_lane)
        monkeypatch.setattr(entry_rr_hold, "price_held_for", self._price_held_for)

    def _build(self, ticker, bundle, **kw):
        self.builds.append((ticker, bundle, kw))
        a = self._actions[min(len(self.builds) - 1, len(self._actions) - 1)]
        return {"action": a, "n": len(self.builds)}

    def _in_lane(self, ticker, budget, allocs, today, *, price_held=None):
        self.lane_calls.append((ticker, budget, allocs, today, price_held))
        return self._lanes[min(len(self.lane_calls) - 1, len(self._lanes) - 1)]

    def _price_held_for(self, raw, today, ticker, pc, needs_check):
        self.held_calls.append((raw, today, ticker, pc, needs_check))
        return frozenset({str(ticker).upper()}) if (pc is not None and self._disputed) else frozenset()

    def reader(self, tk):
        self.reads.append(tk)
        return {"read": tk}


def _run(rec, ticker="abc", held=(), **kw):
    args = dict(port_df="PD", portfolio_beta=1.1, fit_state="ok", run_ctx="RC", news_items=["n"],
                group_read="GR", held=held, lane_budget="LB", budget_raw="BR", allocs="AL",
                today=TODAY, read_price_check=rec.reader)
    args.update(kw)
    return watchlist_card.build_checked(ticker, "BUNDLE", **args)


def test_a_non_ready_action_builds_once_and_reads_nothing(monkeypatch):
    rec = _Rec(monkeypatch, ["NEAR_ENTRY"])
    card = _run(rec)
    assert card == {"action": "NEAR_ENTRY", "n": 1} and len(rec.builds) == 1 and rec.reads == []


def test_a_held_name_reads_nothing_even_when_ready(monkeypatch):
    rec = _Rec(monkeypatch, ["ENTER_NOW"])
    card = _run(rec, ticker="ABC", held=["abc", " xyz "])
    assert card["n"] == 1 and rec.reads == [] and len(rec.builds) == 1


def test_a_non_collection_held_is_an_empty_set(monkeypatch):
    rec = _Rec(monkeypatch, ["ENTER_NOW"])
    _run(rec, held=None)
    assert rec.reads == ["ABC"] and len(rec.builds) == 2


def test_home_variant_with_the_name_in_lane_reads_nothing(monkeypatch):
    rec = _Rec(monkeypatch, ["ENTER_NOW"], lanes=[True])
    card = _run(rec, recheck_lane=False)
    assert card["n"] == 1 and rec.reads == [] and len(rec.builds) == 1


def test_home_variant_rebuilds_with_the_same_lane_and_the_read(monkeypatch):
    rec = _Rec(monkeypatch, ["ENTER_NOW", "ENTRY_HELD"], lanes=[None])
    card = _run(rec, recheck_lane=False)
    assert card == {"action": "ENTRY_HELD", "n": 2} and rec.reads == ["ABC"]
    assert len(rec.lane_calls) == 1                      # Home's lane is never recomputed
    (t0, b0, k0), (t1, b1, k1) = rec.builds
    assert t0 == t1 == "abc" and b0 == b1 == "BUNDLE"
    assert k0["price_check"] is None and k1["price_check"] == {"read": "ABC"}
    assert k0["grow_lane"] is None and k1["grow_lane"] is None
    rest0 = {k: v for k, v in k0.items() if k != "price_check"}
    rest1 = {k: v for k, v in k1.items() if k != "price_check"}
    assert rest0 == rest1
    assert rest0 == dict(port_df="PD", portfolio_beta=1.1, fit_state="ok", run_ctx="RC",
                         news_items=["n"], group_read="GR", soft=None, sector_ctx=None,
                         grow_lane=None)


def test_home_variant_with_lane_false_also_pays_the_read(monkeypatch):
    rec = _Rec(monkeypatch, ["ENTER_NOW", "ENTER_NOW"], lanes=[False])
    _run(rec, recheck_lane=False)
    assert rec.reads == ["ABC"] and rec.builds[1][2]["grow_lane"] is False


def test_page_variant_lane_true_and_still_true_returns_the_pass0_card(monkeypatch):
    rec = _Rec(monkeypatch, ["ENTER_NOW"], lanes=[True, True])
    card = _run(rec)
    assert card is not None and card["n"] == 1 and len(rec.builds) == 1
    assert rec.reads == ["ABC"] and len(rec.lane_calls) == 2


def test_page_variant_returns_the_very_same_pass0_object(monkeypatch):
    rec = _Rec(monkeypatch, ["ENTER_NOW"], lanes=[True, True])
    first = {}

    orig = rec._build

    def spy(ticker, bundle, **kw):
        out = orig(ticker, bundle, **kw)
        first.setdefault("card", out)
        return out

    monkeypatch.setattr(watchlist_card, "build_card", spy)
    assert _run(rec) is first["card"]


def test_page_variant_a_disputed_read_rebuilds_out_of_the_lane(monkeypatch):
    rec = _Rec(monkeypatch, ["ENTER_NOW", "ENTRY_HELD"], lanes=[True, False], disputed=True)
    card = _run(rec)
    assert card == {"action": "ENTRY_HELD", "n": 2}
    k1 = rec.builds[1][2]
    assert k1["grow_lane"] is False and k1["price_check"] == {"read": "ABC"}
    # the second price-held set was built from the read and "needs_check" True; the first without
    assert rec.held_calls[0][3] is None and rec.held_calls[0][4] is False
    assert rec.held_calls[1][3] == {"read": "ABC"} and rec.held_calls[1][4] is True
    assert rec.lane_calls[0][1:4] == ("LB", "AL", TODAY)


def test_page_variant_a_non_lane_name_rebuilds_with_the_new_lane(monkeypatch):
    rec = _Rec(monkeypatch, ["ENTRY_HELD", "ENTRY_HELD"], lanes=[None, None])
    _run(rec)
    assert len(rec.builds) == 2 and rec.builds[1][2]["grow_lane"] is None


def test_a_raising_reader_propagates(monkeypatch):
    rec = _Rec(monkeypatch, ["ENTER_NOW"])

    def boom(tk):
        raise RuntimeError("no read")

    with pytest.raises(RuntimeError):
        _run(rec, read_price_check=boom)


def test_a_raising_build_card_propagates(monkeypatch):
    rec = _Rec(monkeypatch, ["ENTER_NOW"])

    def boom(*a, **k):
        raise ValueError("no card")

    monkeypatch.setattr(watchlist_card, "build_card", boom)
    with pytest.raises(ValueError):
        _run(rec)


def test_a_non_dict_card_is_returned_without_a_read(monkeypatch):
    rec = _Rec(monkeypatch, ["ENTER_NOW"])
    monkeypatch.setattr(watchlist_card, "build_card", lambda *a, **k: None)
    assert _run(rec) is None and rec.reads == []


def test_watchlist_card_never_imports_page_sizing():
    tree = ast.parse((ROOT / "stock_analyzer" / "watchlist_card.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""] + [a.name for a in node.names]
        assert not any(n.split(".")[-1] == "page_sizing" for n in names)


# ═══ b. page_sizing ═══════════════════════════════════════════════════════════
class _Ready:
    def __init__(self, answers=None, boom=()):
        self.seen, self.answers, self.boom = [], answers or {}, set(boom)

    def __call__(self, tk):
        self.seen.append(tk)
        if tk in self.boom:
            raise RuntimeError("card failed")
        return self.answers.get(tk)


def _qual_world():
    """A held ask, a Home candidate, an owned (allocated) ask, a non-member and one qualifying member."""
    allocs = {"OW": _alloc(22, source="scan:morning")}
    cache, grow = _home([_pick_gp()], _lane([]), allocs=allocs)
    return cache, grow, allocs


def _pick_gp():
    from tests.test_page_sizing_c4a import _pick
    return _pick("GP", 80, 24)


def _members(cache, grow, allocs, ready, asks):
    return _plan(cache, asks, mode="analysis", allocs=allocs, grow=grow, held={"HH"},
                 wl_members={"HH", "GP", "OW", "MB", "MB2"}, wl_ready=ready)


def test_a_callable_wl_ready_is_called_only_for_the_qualifying_member():
    cache, grow, allocs = _qual_world()
    ready = _Ready({"MB": True})
    out = _members(cache, grow, allocs, ready,
                   [_ask("HH", 40), _ask("GP"), _ask("OW"), _ask("XX", 40), _ask("MB", 40)])
    assert ready.seen == ["MB"]
    assert _st(out, "MB") == ps.NOT_IN_DAY_LIST


def test_a_callable_wl_ready_false_sizes_as_before():
    cache, grow, allocs = _qual_world()
    out = _members(cache, grow, allocs, _Ready({"MB": False}), [_ask("MB", 40)])
    assert out["results"]["MB"]["ps"]["shares"] == 40


@pytest.mark.parametrize("answer", ["yes", 1, 0, None, "", [], {}])
def test_a_callable_wl_ready_non_bool_is_no_decision_for_that_member_only(answer):
    cache, grow, allocs = _qual_world()
    out = _members(cache, grow, allocs, _Ready({"MB": answer}), [_ask("MB", 40), _ask("XX", 40)])
    assert _st(out, "MB") == ps.NO_DECISION and out["results"]["MB"]["note"] == ps._WHY_WL_CARD
    assert out["results"]["XX"]["ps"]["shares"] == 40


def test_a_raising_callable_is_no_decision_for_that_member_only():
    cache, grow, allocs = _qual_world()
    ready = _Ready({"MB2": True}, boom={"MB"})
    out = _members(cache, grow, allocs, ready, [_ask("MB", 40), _ask("MB2", 40), _ask("XX", 40)])
    assert _st(out, "MB") == ps.NO_DECISION and out["results"]["MB"]["note"] == ps._WHY_WL_CARD
    assert _st(out, "MB2") == ps.NOT_IN_DAY_LIST
    assert out["results"]["XX"]["ps"]["shares"] == 40
    assert ready.seen == ["MB", "MB2"]


def test_a_non_callable_non_dict_wl_ready_is_no_decision():
    cache, grow, allocs = _qual_world()
    for bad in (None, "MB", 5):
        out = _members(cache, grow, allocs, bad, [_ask("MB", 40)])
        assert _st(out, "MB") == ps.NO_DECISION


def _stand_in(v):
    return pd.DataFrame({"x": [1]}) if v else None


def _rec_of(h, w, t):
    return db.classify_load_result(_stand_in(h), _stand_in(w), _stand_in(t), 1.0)


def test_watchlist_members_against_the_real_load_records():
    wlist = [" abc", "def ", "", "  ", "ABC", "ghi"]
    expect = frozenset({"ABC", "DEF", "GHI"})
    assert ps.watchlist_members(wlist, _rec_of(True, False, True)) is None       # watchlist failed
    assert ps.watchlist_members(wlist, _rec_of(True, False, False)) is None      # watchlist + trades
    assert ps.watchlist_members(wlist, _rec_of(False, True, True)) is None       # holdings failed
    assert ps.watchlist_members(wlist, _rec_of(True, True, False)) == expect     # trades only
    assert ps.watchlist_members(wlist, _rec_of(True, True, True)) == expect      # no record
    assert ps.watchlist_members(wlist, None) == expect
    assert ps.watchlist_members(wlist, {}) == expect
    assert isinstance(ps.watchlist_members(wlist, None), frozenset)


def test_watchlist_members_fails_closed_on_anything_else():
    assert ps.watchlist_members(None, None) is None
    assert ps.watchlist_members({"A": 1}, None) is None
    assert ps.watchlist_members("ABC", None) is None
    assert ps.watchlist_members(["A"], {"scope": "partial", "detail": "something new"}) is None
    assert ps.watchlist_members(["A"], {"scope": "holdings", "detail": ps._TRADES_ONLY_DETAIL}) is None
    assert ps.watchlist_members(["A"], {"x": 1}) is None
    assert ps.watchlist_members(["A"], "failed") is None
    assert ps.watchlist_members(["A"], ["failed"]) is None
    assert ps.watchlist_members(["A"], {"scope": "partial", "detail": ps._TRADES_ONLY_DETAIL,
                                        "at": 5.0}) == frozenset({"A"})
    assert ps.watchlist_members({"A", "b"}, None) == frozenset({"A", "B"})
    assert ps.watchlist_members(("a",), None) == frozenset({"A"})
    assert ps.watchlist_members([None, 5], None) == frozenset({"5"})


def test_the_trades_only_detail_is_what_the_db_builds():
    rec = _rec_of(True, True, False)
    assert rec["scope"] == "partial" and rec["detail"] == ps._TRADES_ONLY_DETAIL


_TAIL7 = " Its 7 sh stay held in today's budget."
_TAIL_NONE = " Its room stays held in today's budget."


def _shares_none_alloc():
    a = _alloc(7)
    a["shares"] = None
    return a


@pytest.mark.parametrize("alloc,tail", [(lambda: _alloc(7), _TAIL7), (_shares_none_alloc, _TAIL_NONE)])
def test_room_tail_on_a_veto_line(alloc, tail):
    allocs = {"VE": alloc()}
    cache, grow = _home(lane=_lane([]), allocs=allocs, news_skipped=[{"ticker": "VE"}])
    for mode in ("watchlist", "analysis"):
        kw = dict(wl_members=set(), wl_ready={}) if mode == "analysis" else {}
        out = _plan(cache, [_ask("VE")], mode=mode, allocs=allocs, grow=grow, **kw)
        row = out["results"]["VE"]
        assert row["status"] == ps.HOME_WITHDRAWN and row["reserved"] is True
        assert row["note"].endswith(tail) and row["note"].count(tail.strip()) == 1
        assert "its news reads negative" in row["note"]


def test_room_tail_on_a_price_held_line():
    allocs = {"PH": _alloc(7, source="scan:morning")}
    cache, grow = _home(lane=_lane([]), allocs=allocs, price_held_picks=[{"ticker": "PH"}])
    out = _plan(cache, [_ask("PH")], mode="watchlist", allocs=allocs, grow=grow)
    row = out["results"]["PH"]
    assert row["status"] == ps.HOME_WITHDRAWN and "two price sources disagree" in row["note"]
    assert row["note"].endswith(_TAIL7)


def test_room_tail_on_an_unreadable_withdrawn_entry():
    # a digest whose withdrawn entry has no readable line, and no veto maps: Home's unread-withdrawn line
    allocs = {"NL": _alloc(7)}
    cache, _grow = _home(lane=_lane([]), allocs=allocs)
    dg = {"state": "ok", "banner": None, "withdrawn": {"NL": None}, "cooled": {}, "no_decision": {},
          "vetoes": None, "veto_keys": None}
    out = _plan(cache, [_ask("NL")], mode="watchlist", allocs=allocs, digest=dg)
    row = out["results"]["NL"]
    assert row["status"] == ps.HOME_WITHDRAWN and row["reserved"] is True
    # Home withdrew it but its own entry is unreadable: Home's withdrawal, never another reason's words
    assert row["note"] == ps._WITHDRAWN_UNREAD_LINE + _TAIL7 and row["tone"] == "amber"
    assert wm.card_view(row)["kind"] == wm.KIND_NOT_TODAY
    dg2 = dict(dg, withdrawn={"NL": {"line": 5}})            # a non-string line: the same
    out2 = _plan(cache, [_ask("NL")], mode="watchlist", allocs=allocs, digest=dg2)
    assert out2["results"]["NL"]["note"] == ps._WITHDRAWN_UNREAD_LINE + _TAIL7


def test_a_digest_withdrawn_lines_own_text_is_not_doubled():
    allocs = {"WD": _alloc(7)}
    cache, grow = _home(lane=_lane([], withdrawn=[_wd("WD", 7)]), allocs=allocs)
    out = _plan(cache, [_ask("WD")], mode="watchlist", allocs=allocs, grow=grow)
    assert out["results"]["WD"]["note"] == "WD: no longer a buy today (x). Its 7 sh stay held."


def test_room_tail_needs_an_allocation_and_the_held_day_is_unchanged():
    # a veto on a name with no allocation is out of the withdrawn branch altogether (F-390)
    cache, grow = _home(lane=_lane([]), news_skipped=[{"ticker": "VS"}])
    out = _plan(cache, [_ask("VS")], mode="watchlist", grow=grow)
    assert "stay held" not in out["results"]["VS"]["note"]
    banner = "Holding new buys today (r): no Watchlist name is sized."
    allocs = {"EM": _alloc(7)}
    cache, grow = _home(lane=_lane([], state="held", banner=banner), allocs=allocs)
    out = _plan(cache, [_ask("EM")], mode="watchlist", allocs=allocs, grow=grow)
    assert out["results"]["EM"]["note"] == banner + _TAIL7


# ═══ e. watchlist_release_offered ═════════════════════════════════════════════
def test_release_offered_on_a_reserved_withdrawn_row_and_on_budget_reserved():
    f = budget_room.watchlist_release_offered
    assert f({"status": ps.HOME_WITHDRAWN, "reserved": True}, True) is True
    assert f({"status": daily_budget.BUDGET_RESERVED}, True) is True
    for trading in (False, None, 1, "yes"):
        assert f({"status": ps.HOME_WITHDRAWN, "reserved": True}, trading) is False
        assert f({"status": daily_budget.BUDGET_RESERVED}, trading) is False
    for row in ({"status": ps.SESSION_HELD}, {"status": ps.NOT_IN_DAY_LIST},
                {"status": ps.HOME_NO_SIZE}, {"status": ps.HOME_WITHDRAWN},
                {"status": ps.HOME_WITHDRAWN, "reserved": False},
                {"status": ps.HOME_WITHDRAWN, "reserved": "yes"},
                {"status": ps.HOME_WITHDRAWN, "reserved": 1}, None, "x", []):
        assert f(row, True) is False, row


def test_release_offered_reads_the_key_and_budget_room_never_imports_page_sizing():
    tree = ast.parse((ROOT / "stock_analyzer" / "budget_room.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                 else [node.module or ""] + [a.name for a in node.names]
                 if isinstance(node, ast.ImportFrom) else [])
        assert not any(n.split(".")[-1] == "page_sizing" for n in names)


# ═══ c. watchlist_mirror ══════════════════════════════════════════════════════
@pytest.mark.parametrize("stamp,want", [
    ("2026-12-28T09:50:12-05:00", "Sizes as 🏠 Home set them at 9:50 AM ET."),
    ("2026-12-28T12:05:00-05:00", "Sizes as 🏠 Home set them at 12:05 PM ET."),
    ("2026-07-01T10:15:00-04:00", "Sizes as 🏠 Home set them at 10:15 AM ET."),
    ("2026-12-28T14:50:12+00:00", "Sizes as 🏠 Home set them at 9:50 AM ET."),
    ("2026-07-01T14:15:00+00:00", "Sizes as 🏠 Home set them at 10:15 AM ET."),
    ("2026-12-28T09:50:00", None), ("garbage", None), ("", None), (None, None),
])
def test_sizes_label_clock(stamp, want):
    assert wm.sizes_label({"brief_built_at": stamp}, 2) == want


def test_sizes_label_count_and_cache_guards():
    cache = {"brief_built_at": "2026-12-28T09:50:12-05:00"}
    assert wm.sizes_label(cache, 1) is not None
    for n in (0, -1, True, False, "2", None, 1.0):
        assert wm.sizes_label(cache, n) is None, n
    for bad in (None, "x", [], 5, {}):
        assert wm.sizes_label(bad, 2) is None


_PORTFOLIO = dict(price=100.0, portfolio_value=100000.0, net_capital=50000.0)


def test_no_share_view_for_a_plan_that_could_not_be_made():
    g = wm.KIND_NO_DECISION
    base = "No decision on a size: it couldn't be checked."
    for plan in (None, "x", [], {"state": "unknown"}, {"state": "unknown", "reason": None},
                 {"state": "unknown", "reason": "  "}, {"state": "unknown", "reason": 5}):
        v = wm.no_share_view(plan, "stop", "ABC", **_PORTFOLIO)
        assert (v["kind"], v["tone"], v["badge"], v["line"]) == (g, "grey", wm.BADGE_NO_DECISION, base)
        # a firm F-255 hold doesn't depend on 🏠 Home: it decides even when the plan couldn't be made
        v = wm.no_share_view(plan, "ceiling", "ABC", **_PORTFOLIO)
        assert (v["kind"], v["tone"], v["badge"]) == (wm.KIND_NOT_TODAY, "amber", wm.BADGE_NOT_TODAY)
        assert v["line"].startswith("Not a buy today: one share of ABC is above the ")
        v = wm.no_share_view(plan, "capital", "ABC", price=100.0, portfolio_value=1e5, net_capital=0.0)
        assert v["kind"] == wm.KIND_NOT_TODAY
    v = wm.no_share_view({"state": "unknown", "reason": budget_view.HOME_NOT_LOADED_WHY}, None, "ABC",
                         **_PORTFOLIO)
    assert v["line"] == "No decision on a size: today's Grow Today list isn't loaded — open 🏠 Home first."
    v = wm.no_share_view({"state": "unknown", "reason": ps._WHY_CRASH}, None, "ABC", **_PORTFOLIO)
    assert v["line"] == ps._WHY_CRASH and v["kind"] == g
    v = wm.no_share_view({"state": "unknown", "reason": "No decision on a size: x"}, None, "ABC",
                         **_PORTFOLIO)
    assert v["line"] == "No decision on a size: x."
    v = wm.no_share_view({"state": "unknown", "reason": "it broke."}, None, "ABC", **_PORTFOLIO)
    assert v["line"] == "No decision on a size: it broke."


def test_no_share_view_ceiling_and_capital_are_amber_not_a_buy_today():
    ok = {"state": "ok"}
    v = wm.no_share_view(ok, "ceiling", "ABC", **_PORTFOLIO)
    assert (v["kind"], v["badge"], v["tone"]) == (wm.KIND_NOT_TODAY, wm.BADGE_NOT_TODAY, "amber")
    assert v["line"] == (f"Not a buy today: one share of ABC is above the {int(SINGLE_NAME_CEILING)}% "
                         "single-name ceiling for this account.") and v["shares"] is None
    v = wm.no_share_view(ok, "capital", "ABC", **_PORTFOLIO)
    assert v["kind"] == wm.KIND_NOT_TODAY and v["line"] == (
        f"Not a buy today: one share of ABC is above the {int(NET_CAPITAL_POSITION_CAP_PCT)}% "
        "net-capital cap.")
    v = wm.no_share_view(ok, "capital", "ABC", price=100.0, portfolio_value=1e5, net_capital=0.0)
    assert v["kind"] == wm.KIND_NOT_TODAY and v["line"] == (
        "Not a buy today: there is no net capital left to size a new position against.")


def test_no_share_view_portfolio_stop_and_unknown_are_grey():
    ok = {"state": "ok"}
    v = wm.no_share_view(ok, "portfolio", "ABC", **_PORTFOLIO)
    assert (v["kind"], v["badge"], v["tone"]) == (wm.KIND_NO_DECISION, wm.BADGE_NO_DECISION, "grey")
    assert v["line"] == ("No decision on a size: your portfolio value isn't loaded this session. "
                         "Open 🏠 Home to load it.")
    v = wm.no_share_view(ok, "stop", "ABC", **_PORTFOLIO)
    assert v["kind"] == wm.KIND_NO_DECISION and v["line"] == (
        "No decision on a size: the stop is missing or at or above the price, so no position size "
        "can be set.")
    for r in ("weird", None, ""):
        v = wm.no_share_view(ok, r, "ABC", **_PORTFOLIO)
        assert v["kind"] == wm.KIND_NO_DECISION
        assert v["line"] == "No decision on a size: no position size could be worked out for ABC."


def test_no_share_view_never_raises_and_is_never_a_buy():
    for plan in (None, {"state": "unknown", "reason": "x"}, {"state": "ok"}, {"state": "sized"}, 5):
        for reason in ("ceiling", "capital", "portfolio", "stop", "weird", None, 5):
            v = wm.no_share_view(plan, reason, "ABC", **_PORTFOLIO)
            assert v["kind"] != wm.KIND_BUY and v["tone"] != "green" and v["shares"] is None
    v = wm.no_share_view({"state": "ok"}, "ceiling", "ABC", price=object(), portfolio_value=object(),
                         net_capital=object())
    assert v["kind"] != wm.KIND_BUY and isinstance(v["line"], str) and v["line"]


def _pt_row(shares=None):
    return {"status": daily_budget.PASSTHROUGH,
            "ps": None if shares is None else {"shares": shares}, "note": "n"}


def test_card_view_uses_no_share_only_for_a_passthrough_row_without_a_whole_share():
    ns = wm.no_share_view({"state": "ok"}, "ceiling", "ABC", **_PORTFOLIO)
    v = wm.card_view(_pt_row(), None, no_share=ns)
    assert v == ns and set(v) == {"kind", "badge", "tone", "line", "shares"}
    assert wm.card_view(_pt_row(0), no_share=ns) == ns
    # 3 shares: the unchanged path (a PASSTHROUGH row with a whole share is a buy)
    assert wm.card_view(_pt_row(3), no_share=ns) == wm.card_view(_pt_row(3))
    # a SIZED row with no whole share: unchanged
    sized = {"status": daily_budget.SIZED, "ps": {"shares": 0}, "note": "n"}
    assert wm.card_view(sized, no_share=ns) == wm.card_view(sized)
    # a session wins
    hold = ps.session_hold(NOW.replace(hour=8))
    assert wm.card_view(_pt_row(), hold, no_share=ns) == wm.card_view(_pt_row(), hold)
    assert wm.card_view(_pt_row(), hold, no_share=ns)["kind"] == wm.KIND_SESSION
    # not-a-dict row: the missing-row view
    assert wm.card_view(None, no_share=ns) == wm.card_view(None)


def test_card_view_ignores_a_buy_or_malformed_no_share():
    plain = wm.card_view(_pt_row())
    buy = {"kind": wm.KIND_BUY, "badge": wm.BADGE_BUY, "tone": "green", "line": "x", "shares": 5}
    assert wm.card_view(_pt_row(), no_share=buy) == plain
    ok = {"kind": wm.KIND_NOT_TODAY, "badge": wm.BADGE_NOT_TODAY, "tone": "amber", "line": "x"}
    assert wm.card_view(_pt_row(), no_share=ok)["kind"] == wm.KIND_NOT_TODAY
    for bad in (None, "x", 5, [], {}, {"kind": None, "line": "x"}, {"kind": "no_decision"},
                {"kind": "no_decision", "line": ""},
                dict(ok, badge=wm.BADGE_BUY), dict(ok, badge=""), dict(ok, badge=None),
                dict(ok, tone="green"), dict(ok, tone=None), dict(ok, kind=wm.KIND_SESSION),
                dict(ok, kind="whatever")):
        assert wm.card_view(_pt_row(), no_share=bad) == plain, bad
    # the unchanged path for a passthrough row is a no-decision, never a buy
    assert plain["kind"] != wm.KIND_BUY


def test_no_input_ever_yields_a_buy_from_no_share():
    for plan in (None, {"state": "unknown", "reason": "x"}, {"state": "ok"}):
        for reason in ("ceiling", "capital", "portfolio", "stop", "weird", None):
            ns = wm.no_share_view(plan, reason, "ABC", **_PORTFOLIO)
            for row in (_pt_row(), _pt_row(0), None, {"status": daily_budget.PASSTHROUGH}):
                v = wm.card_view(row, no_share=ns)
                assert v["kind"] != wm.KIND_BUY, (plan, reason, row)


# ═══ d. f255_cause ════════════════════════════════════════════════════════════
_CEIL = int(SINGLE_NAME_CEILING)
_CAP = int(NET_CAPITAL_POSITION_CAP_PCT)
# the literals `_f255_view` returned before the extraction (copied before the refactor; price 120.5)
_F255 = [
    ("ceiling", 100000.0, 50000.0, "Not a buy today", "amber",
     f"Not a buy today — one share of ABC is above the {_CEIL}% single-name ceiling for this account",
     f"Position sizing unavailable — one share is ~0% of your portfolio, above the {_CEIL}% "
     "single-name ceiling. The stop is fine; this name is too large for this account at the "
     "current cap."),
    ("capital", 100000.0, 50000.0, "Not a buy today", "amber",
     f"Not a buy today — one share of ABC is above the {_CAP}% net-capital cap",
     f"Position sizing unavailable — one share is ~0% of your net capital, above the {_CAP}% "
     "net-capital cap. This is separate from the single-name book cap."),
    ("capital", 100000.0, 0.0, "Not a buy today", "amber",
     "Not a buy today — there is no net capital left to size a new position against", ""),
    ("portfolio", None, None, "No decision", "grey",
     "No decision — your portfolio value isn't loaded this session", "Open 🏠 Home to load it."),
    ("stop", 100000.0, 5000.0, "No decision", "grey",
     "No decision — the stop is missing or at or above the price, so no position size can be set", ""),
    ("weird", 1.0, 1.0, "No decision", "grey",
     "No decision — no position size could be worked out for ABC", ""),
    (None, 1.0, 1.0, "No decision", "grey",
     "No decision — no position size could be worked out for ABC", ""),
]


@pytest.mark.parametrize("reason,pv,nc,badge,tone,title,body", _F255)
def test_f255_view_is_byte_identical_to_its_pre_extraction_output(reason, pv, nc, badge, tone, title, body):
    ask = {"no_size_reason": reason, "ask": {"price": 120.5}}
    v = buy_size._f255_view(ask, {"portfolio_value": pv, "net_capital": nc}, "ABC")
    assert v == {"badge": badge, "tone": tone, "title": title, "body": body,
                 "source": None, "caption": None}


@pytest.mark.parametrize("reason,pv,nc,badge,tone,title,body", _F255)
def test_f255_cause_is_the_clause_after_the_badge(reason, pv, nc, badge, tone, title, body):
    c = buy_size.f255_cause(reason, "ABC", price=120.5, portfolio_value=pv, net_capital=nc)
    assert c == {"tone": tone, "why": title[len(badge) + 3:], "body": body}


# ═══ f / g. wording ═══════════════════════════════════════════════════════════
def test_min_note_wording_is_pinned_for_grow_and_lane():
    gt_entry = {"status": daily_budget.SIZED, "shares": 24}
    ps_ = {"shares": 8, "total_cost": 800.0, "stop": 94.0, "uncapped_shares": 8}
    r = budget_view._gt_result(ps_, gt_entry, False, True, lane=False)
    assert r["note"] == ("Buy 8: 🏠 Grow Today sized 24 at its price; at today's price the size "
                         "limits allow 8.")
    r = budget_view._gt_result(ps_, gt_entry, False, True, lane=True)
    assert r["note"] == ("Buy 8: 🏠 Home's 📋 From your Watchlist block sized 24 at its price; at "
                         "today's price the size limits allow 8.")
    same = dict(ps_, shares=24)
    assert budget_view._gt_result(same, gt_entry, False, True, lane=False)["note"] == (
        budget_view.GROW_TODAY_MIRROR_NOTE)
    assert budget_view._gt_result(same, gt_entry, False, True, lane=True)["note"] == (
        budget_view.LANE_MIRROR_NOTE)


def test_sizing_path_no_size_wording():
    assert sizing_path.watchlist_no_size_caption("NEAR_ENTRY", False, "ABC") == (
        "📐 No size: this name isn't Ready to Enter.")

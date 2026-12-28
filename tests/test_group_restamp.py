"""GroupReReadAfterTrade, lane B chunks 0 + 1 (owner 2026-12-28, variant C' with guards B1-B3b):
`stock_analyzer/group_restamp.py`, the pure re-stamp of Grow Today's `group_room` after an in-app trade.
Not wired into app.py yet (lane A's chunk 3).

  0  the hole, through the REAL `budget_view.postpass` and `cap_room.Ledger`: after the owner bought a
     name N that is not a Home candidate and correlated with a held name A, a Grow pick P2 carrying its
     PRE-trade stamp is sized so that A + N + P2 passes GROUP_CEILING; re-stamped against the post-trade
     read it is sized to stay at or under the cap;
  1  `restamp`: the CLEAR stamp, every drop (firm hold, no decision, missing bundle, an add whose name
     was sold out), the fail-closed B1 path (unreadable read, an exception, a double failure), purity
     (inputs untouched, order and lengths kept, `group_held_*` untouched), group membership after an
     add, a bridging buy, a full exit and a short-history holding, and the cap invariant at the exact
     boundary.
"""
import copy
import datetime

import pandas as pd
import pytest

from stock_analyzer import budget_view as bv
from stock_analyzer import group_cap as gc
from stock_analyzer import group_restamp as gr
from stock_analyzer.constants import GROUP_CEILING
from stock_analyzer.market_time import ET
from tests.test_cap_room import _book, _cand_like, _closes, _entry, _fill, _read, _rets

pytestmark = pytest.mark.fast

_COLS = ["traded_at", "action", "ticker", "shares", "price"]
TODAY = datetime.date(2026, 12, 28)                                       # a Monday
NOW = ET.localize(datetime.datetime(2026, 12, 28, 11, 0))
# net capital 100,000 -> day budget 40,000; the leverage room never binds these sizes
INPUTS = {"gross_book": 140000.0, "net_capital": 100000.0, "basis_state": "levered",
          "cash_balance": -40000.0, "cash_as_of": "2026-12-28T14:45:00+00:00"}
PX = 100.0

# the POST-trade book: A and N (just bought, not a Home candidate) move together; 100,000 in all
POST_ROWS = [("A", 12000.0, "Tech"), ("N", 10000.0, "Tech"), ("B", 28000.0, "Energy"),
             ("C", 25000.0, "Health"), ("D", 25000.0, "Fin")]
W_POST = {"A": 12.0, "N": 10.0, "B": 28.0, "C": 25.0, "D": 25.0}
GROSS = 100000.0


def _df(rows=POST_ROWS):
    return pd.DataFrame(rows, columns=["Ticker", "Market Value", "Sector"])


def _post_data():
    return _book([["A", "N"], ["B"], ["C"], ["D"]])


def _pre_data():
    d = _post_data()
    d.pop("N")
    return d


def _bundle():
    """A candidate that moves with A / N (the family of seed 1000)."""
    return _cand_like([0])


def _buy_n():
    """N bought today at 09:40 ET (before the 09:45 cash stamp): 100 sh at 100."""
    return pd.DataFrame([{"traded_at": "2026-12-28T14:40:00+00:00", "action": "BUY", "ticker": "N",
                          "shares": 100, "price": PX}])


def _pick(tk="P2", shares=200, stamp="absent", sector="Comm", **kw):
    it = {"ticker": tk, "composite_score": 80.0, "score": 70.0, "price": PX, "asset_type": "stock",
          "sector": sector,
          "sizing": {"shares": shares, "total_cost": round(shares * PX, 2), "stop": 94.0,
                     "uncapped_shares": shares}}
    if stamp != "absent":
        it["group_room"] = stamp
    it.update(kw)
    return it


def _grow(picks=(), adds=(), **kw):
    g = {"tone": "bull", "new_picks": list(picks), "add_positions": list(adds), "overflow_picks": [],
         "group_held_picks": [], "group_held_adds": [], "group_held_pick_cards": [],
         "group_held_add_cards": [], "flat_day_held": []}
    g.update(kw)
    return g


def _size(grow, trades=None, rows=POST_ROWS, tk="P2"):
    """P2's post-budget shares from the REAL postpass on the post-trade frame."""
    out = bv.postpass({"grow_today": grow}, INPUTS, _buy_n() if trades is None else trades, {},
                      TODAY, NOW, None, port_df=_df(rows))
    assert out["cache"] is not None, out["crashed"]
    it = next(i for i in out["brief"]["grow_today"]["new_picks"] if i["ticker"] == tk)
    sh = it["sizing"].get("shares")
    return int(sh) if isinstance(sh, (int, float)) and sh >= 1 else 0


def _group_pct(shares, held_mv=22000.0):
    """The A + N + P2 group as a % of the pre-buy gross (the GROUP_CEILING basis)."""
    return (held_mv + shares * PX) / GROSS * 100.0


def _stamps(grow, key="new_picks"):
    return [it.get("group_room", "ABSENT") for it in grow[key]]


# ═══ chunk 0: the hole ═══════════════════════════════════════════════════════
def _pre_stamp_from_the_pre_trade_read():
    pre = _read(_pre_data(), _fill(_pre_data(), {"A": 12.0, "B": 28.0, "C": 25.0, "D": 25.0}))
    d = gc.decide(pre, "P2", held=False, candidate=_bundle())
    assert d["decision"] == gc.CLEAR
    return gc.room_stamp(d, pre.get("as_of"))


def test_the_pre_trade_stamp_names_only_a():
    # P2 moved with A alone before N was bought
    assert _pre_stamp_from_the_pre_trade_read()["set"] == ["A"]


@pytest.mark.parametrize("which", ["set_none", "set_a"])
def test_c0_hole_a_pre_trade_stamp_sizes_the_group_past_the_cap(which):
    """The documented pre-fix behaviour: postpass on the POST-trade frame, N a non-candidate (UNKNOWN
    group in the Ledger, merged nowhere), P2's group room is built from its PRE-trade stamp alone."""
    stamp = ({"set": None, "as_of": None, "worst": False} if which == "set_none"
             else _pre_stamp_from_the_pre_trade_read())
    sh = _size(_grow([_pick(stamp=stamp)]))
    assert sh == 200                                   # the full F-255 size: no group room bound it
    assert _group_pct(sh) > GROUP_CEILING              # A + N + P2 = 42% of the book


def test_c0_restamped_against_the_post_trade_read_the_group_stays_under_the_cap():
    data = _post_data()
    read = _read(data, W_POST)
    assert read["state"] == "ok"
    grow = _grow([_pick(stamp=_pre_stamp_from_the_pre_trade_read())])
    res = gr.restamp(grow, read, {"P2": _bundle()})
    assert res["ok"] is True
    stamp = res["grow"]["new_picks"][0]["group_room"]
    assert stamp["set"] == ["A", "N"] and stamp["worst"] is False
    sh = _size(res["grow"])
    cap_d = GROUP_CEILING / 100.0 * GROSS
    assert 0 < sh < 200
    assert 22000.0 + sh * PX <= cap_d + 1e-6           # at or under the cap (inclusive)
    assert _group_pct(sh + 1) > GROUP_CEILING - 1e-6   # and one more share would land on / past it
    assert _group_pct(sh) <= GROUP_CEILING + 1e-9


def test_c0_the_hole_holds_without_a_logged_trade_row_too():
    """The same hole with no logged N (the frame alone carries it): the stamp, not the log, is stale."""
    sh = _size(_grow([_pick(stamp={"set": None, "as_of": None, "worst": False})]),
               trades=pd.DataFrame(columns=_COLS))
    assert _group_pct(sh) > GROUP_CEILING


# ═══ chunk 1: restamp ════════════════════════════════════════════════════════
def test_a_clear_stamp_equals_room_stamp_of_the_decision():
    data = _post_data()
    read = _read(data, W_POST)
    grow = _grow([_pick(stamp={"set": None}), _pick("P3", stamp=None)],
                 adds=[{"ticker": "A", "score": 70.0, "group_room": {"set": None}}])
    bundles = {"P2": _bundle(), "P3": _entry(_closes(_rets(77, 200)))}
    out = gr.restamp(grow, read, bundles)
    assert out["ok"] is True
    p2, p3 = out["grow"]["new_picks"]
    assert p2["group_room"] == gc.room_stamp(gc.decide(read, "P2", held=False, candidate=_bundle()),
                                             read["as_of"])
    assert p2["group_room"]["set"] == ["A", "N"]
    assert p3["group_room"]["set"] is None            # joins no held group: {"set": None}, not absent
    add = out["grow"]["add_positions"][0]
    assert add["group_room"] == gc.room_stamp(gc.decide(read, "A", held=True), read["as_of"])
    assert add["group_room"]["set"] == ["A", "N"]


def test_as_of_override_and_ticker_normalisation():
    read = _read(_post_data(), W_POST)
    grow = _grow([_pick(" p2 ")], adds=[{"ticker": "a", "score": 70.0}])
    out = gr.restamp(grow, read, {"p2": _bundle()}, as_of="2026-12-28")
    assert out["grow"]["new_picks"][0]["group_room"]["as_of"] == "2026-12-28"
    assert out["grow"]["add_positions"][0]["group_room"]["as_of"] == "2026-12-28"
    assert out["grow"]["new_picks"][0]["group_room"]["set"] == ["A", "N"]


def test_a_firm_hold_drops_the_stamp():
    w = dict(W_POST, A=20.0, N=16.0, B=24.0, C=20.0, D=20.0)             # A + N = 36% >= the cap
    read = _read(_post_data(), w)
    grow = _grow([_pick(stamp={"set": ["A"]})], adds=[{"ticker": "A", "group_room": {"set": ["A"]}}])
    assert gc.decide(read, "P2", held=False, candidate=_bundle())["decision"] == gc.HELD
    out = gr.restamp(grow, read, {"P2": _bundle()})
    assert out["ok"] is True
    assert "group_room" not in out["grow"]["new_picks"][0]
    assert "group_room" not in out["grow"]["add_positions"][0]


def test_a_no_decision_drops_the_stamp():
    data = _book([["A", "N"], ["B"], ["C"], ["D"]], short={"D": 10})     # D: too little history
    read = _read(data, W_POST)                                           # the whole book is 100% >= cap
    d = gc.decide(read, "P2", held=False, candidate=_bundle())
    assert d["decision"] == gc.NO_DECISION
    out = gr.restamp(_grow([_pick(stamp={"set": None})]), read, {"P2": _bundle()})
    assert out["ok"] is True and "group_room" not in out["grow"]["new_picks"][0]


def test_a_missing_bundle_drops_the_stamp_in_an_ok_read_and_decide_is_not_called(monkeypatch):
    read = _read(_post_data(), W_POST)
    calls = []
    real = gc.decide
    monkeypatch.setattr(gc, "decide", lambda *a, **k: (calls.append(a), real(*a, **k))[1])
    for bundles in (None, {}, {"OTHER": _bundle()}, "x", ["P2"]):
        calls.clear()
        out = gr.restamp(_grow([_pick(stamp={"set": ["A"]})]), read, bundles)
        assert out["ok"] is True and "group_room" not in out["grow"]["new_picks"][0], bundles
        assert calls == [], bundles


def test_an_add_whose_name_is_no_longer_held_drops_the_stamp():
    read = _read(_post_data(), W_POST)
    grow = _grow(adds=[{"ticker": "Z", "group_room": {"set": ["Z"]}},
                       {"ticker": "A", "group_room": {"set": None}}])
    out = gr.restamp(grow, read, {})
    assert "group_room" not in out["grow"]["add_positions"][0]            # Z was sold out
    assert out["grow"]["add_positions"][1]["group_room"]["set"] == ["A", "N"]


def test_an_item_with_no_ticker_loses_its_stamp_and_non_dict_items_pass_through():
    read = _read(_post_data(), W_POST)
    grow = _grow([{"composite_score": 1.0, "group_room": {"set": None}}, "junk", None])
    out = gr.restamp(grow, read, {})
    assert out["ok"] is True
    assert "group_room" not in out["grow"]["new_picks"][0]
    assert out["grow"]["new_picks"][1:] == ["junk", None]


def test_not_applicable_read_decides_clear_with_no_set():
    """Confirmed: `decide` gives CLEAR and no `hi_set` for a book with no holdings, so every stamp is
    `{"set": None}` (joins no held group), and no bundle is needed."""
    d = gc.decide({"state": "not_applicable"}, "P2", held=False, candidate=None)
    assert d["decision"] == gc.CLEAR and d["hi_set"] is None
    out = gr.restamp(_grow([_pick(stamp={"set": ["A"]})], adds=[{"ticker": "A"}]),
                     {"state": "not_applicable"}, None, as_of="2026-12-28")
    assert out["ok"] is True
    assert out["grow"]["new_picks"][0]["group_room"] == {"set": None, "as_of": "2026-12-28",
                                                         "worst": False}
    # an add in a book with no holdings is a sold-out name: its stamp is dropped
    assert "group_room" not in out["grow"]["add_positions"][0]


@pytest.mark.parametrize("read", [None, [], "ok", 5, {}, {"state": "unread", "reason": "r"},
                                  {"state": "weird"}, {"state": None},
                                  {"state": "unread"}, {"as_of": "2026-12-28"}])
def test_an_unreadable_read_drops_every_stamp_and_reports_not_ok(read):
    grow = _grow([_pick(stamp={"set": ["A"]}), _pick("P3", stamp={"set": None})],
                 adds=[{"ticker": "A", "group_room": {"set": ["A"]}}],
                 group_held_picks=[{"ticker": "H"}])
    before = copy.deepcopy(grow)
    out = gr.restamp(grow, read, {"P2": _bundle()})
    assert out["ok"] is False
    g = out["grow"]
    assert [it["ticker"] for it in g["new_picks"]] == ["P2", "P3"]       # nothing moved or removed
    assert all("group_room" not in it for it in g["new_picks"] + g["add_positions"])
    assert g["group_held_picks"] == [{"ticker": "H"}]
    assert grow == before                                                # the input is untouched


def test_an_exception_inside_decide_takes_the_b1_path_and_never_raises(monkeypatch):
    read = _read(_post_data(), W_POST)

    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(gc, "decide", boom)
    grow = _grow([_pick(stamp={"set": ["A"]})], adds=[{"ticker": "A", "group_room": {"set": ["A"]}}])
    out = gr.restamp(grow, read, {"P2": _bundle()})
    assert out["ok"] is False
    assert "group_room" not in out["grow"]["new_picks"][0]
    assert "group_room" not in out["grow"]["add_positions"][0]


def test_a_double_failure_returns_none_so_the_caller_must_not_publish():
    class Bad(list):
        def __iter__(self):
            raise RuntimeError("no iteration")
    grow = _grow()
    grow["new_picks"] = Bad([_pick(stamp={"set": None})])
    out = gr.restamp(grow, _read(_post_data(), W_POST), {"P2": _bundle()})
    assert out == {"grow": None, "ok": False}
    out = gr.restamp(grow, None, None)
    assert out == {"grow": None, "ok": False}


@pytest.mark.parametrize("grow", [None, [], "g", 5])
def test_a_non_dict_grow_is_returned_as_given_and_not_ok(grow):
    out = gr.restamp(grow, _read(_post_data(), W_POST), {})
    assert out["ok"] is False and out["grow"] is grow


def test_inputs_are_never_mutated_and_order_and_other_keys_are_kept():
    read = _read(_post_data(), W_POST)
    held_picks = [{"ticker": "H", "check": "group"}]
    held_cards = [{"ticker": "H"}]
    flat = [{"ticker": "F"}]
    ov = [_pick("OV", stamp={"set": ["A"]})]
    grow = _grow([_pick(stamp={"set": None}), _pick("P3", stamp={"set": ["B"]}),
                  _pick("P4", stamp={"set": None})],
                 adds=[{"ticker": "A", "group_room": {"set": ["A"]}}, {"ticker": "B"}],
                 group_held_picks=held_picks, group_held_pick_cards=held_cards, flat_day_held=flat,
                 group_cap={"state": "ok", "as_of": "2026-12-18"}, overflow_picks=ov, tone="bull")
    before = copy.deepcopy(grow)
    bundles = {"P2": _bundle(), "P3": _bundle()}
    bundles_before = copy.deepcopy({k: None for k in bundles})
    out = gr.restamp(grow, read, bundles)
    g = out["grow"]
    assert grow == before                                                 # deep-equal to the input
    assert g is not grow and g["new_picks"] is not grow["new_picks"]
    assert g["new_picks"][0] is not grow["new_picks"][0]                  # a changed item is a copy
    assert [it["ticker"] for it in g["new_picks"]] == ["P2", "P3", "P4"]  # order and length kept
    assert [it["ticker"] for it in g["add_positions"]] == ["A", "B"]
    # P4 has no bundle: dropped; everything else of an item stays
    assert "group_room" not in g["new_picks"][2]
    assert g["new_picks"][0]["sizing"] == grow["new_picks"][0]["sizing"]
    # keys nobody asked to touch are the very same objects
    for k in ("group_held_picks", "group_held_pick_cards", "flat_day_held", "group_cap",
              "overflow_picks", "group_held_adds", "group_held_add_cards"):
        assert g[k] is grow[k], k
    assert g["overflow_picks"][0]["group_room"] == {"set": ["A"]}
    assert bundles_before == {k: None for k in bundles}


def test_keys_absent_from_grow_are_not_added():
    read = _read(_post_data(), W_POST)
    out = gr.restamp({"tone": "bull", "new_picks": [_pick(stamp={"set": None})]}, read,
                     {"P2": _bundle()})
    assert set(out["grow"]) == {"tone", "new_picks"}
    out = gr.restamp({"tone": "bull", "new_picks": "oops", "add_positions": None}, read, {})
    assert out["ok"] is True and out["grow"] == {"tone": "bull", "new_picks": "oops",
                                                 "add_positions": None}


# ── membership: the re-stamp is a POST-trade component ───────────────────────
def _set_of(data, weights, tk="P", cand=None):
    read = _read(data, weights)
    out = gr.restamp(_grow([_pick(tk, stamp={"set": None})]), read,
                     {tk: cand if cand is not None else _cand_like([0])})
    assert out["ok"] is True
    return out["grow"]["new_picks"][0].get("group_room")


def test_an_add_or_a_trim_gives_the_pre_trade_stamp_again():
    data = _book([["A"], ["B"], ["C"], ["D"]])
    pre_w = {"A": 12.0, "B": 28.0, "C": 25.0, "D": 25.0}
    pre = _set_of(data, pre_w)
    assert pre["set"] == ["A"]
    for a_weight in (18.0, 6.0):                        # added to A / trimmed A: same members
        post = _set_of(data, dict(pre_w, A=a_weight))
        assert post == pre


def _bridge_data(with_bridge):
    r0, r1 = _rets(1000, 200), _rets(1001, 200)
    data = {"ANT": _entry(_closes(r0 + 0.3 * r1 + 0.1 * _rets(5000, 200))),
            "CRWD": _entry(_closes(r0 + 0.3 * r1 + 0.1 * _rets(5001, 200))),
            "SNDK": _entry(_closes(r1 + 0.3 * r0)),
            "OKTA": _entry(_closes(_rets(2000, 200))),
            "XYZ": _entry(_closes(_rets(2001, 200)))}
    if with_bridge:
        data["BRIDGE"] = _cand_like([0, 1])
    return data


_BW = {"ANT": 8.0, "CRWD": 8.0, "SNDK": 8.0, "OKTA": 5.0, "XYZ": 5.0, "BRIDGE": 5.0}


def test_a_buy_that_bridges_two_groups_gives_the_wider_set():
    pre = _set_of(_bridge_data(False), {k: v for k, v in _BW.items() if k != "BRIDGE"})
    assert pre["set"] == ["ANT", "CRWD"]
    post = _set_of(_bridge_data(True), _BW)
    assert post["set"] == ["ANT", "BRIDGE", "CRWD", "SNDK"] and post["worst"] is False


def test_a_full_exit_of_the_bridging_name_gives_the_narrower_set():
    pre = _set_of(_bridge_data(True), _BW)
    assert pre["set"] == ["ANT", "BRIDGE", "CRWD", "SNDK"]
    post = _set_of(_bridge_data(False), {k: v for k, v in _BW.items() if k != "BRIDGE"})
    assert post["set"] == ["ANT", "CRWD"]


def test_a_short_history_holding_gives_the_whole_book_worst_set():
    data = _book([["A", "N"], ["B"], ["C"], ["D"]], short={"D": 10})
    w = {"A": 5.0, "N": 5.0, "B": 5.0, "C": 5.0, "D": 5.0}             # whole book 25% < the cap
    st = _set_of(data, w)
    assert st["set"] == ["A", "B", "C", "D", "N"] and st["worst"] is True
    # an ok read with an unmeasured holding still never invents a bundle: no bundle, no stamp
    out = gr.restamp(_grow([_pick(stamp={"set": None})]), _read(data, w), {})
    assert "group_room" not in out["grow"]["new_picks"][0]


# ── the cap invariant at the exact boundary (the real Ledger via postpass) ───
# every dollar figure derives from GROUP_CEILING, so the tests stay meaningful if the cap moves
CAP_D = round(GROUP_CEILING / 100.0 * GROSS, 6)
A_MV = 20000.0


def _two_group_rows(group_mv):
    """A (fixed) + N make the group; the rest of the 100,000 book is split in three unrelated names."""
    n = group_mv - A_MV
    rest = (GROSS - group_mv) / 3.0
    return [("A", A_MV, "Tech"), ("N", n, "Tech"), ("B", rest, "Energy"), ("C", rest, "Health"),
            ("D", rest, "Fin")]


def _w_of(rows):
    """Exact weights, with the group's two names summing to the cap exactly when the group is at it."""
    w = {t: mv / GROSS * 100.0 for t, mv, _s in rows}
    if abs(w["A"] + w["N"] - GROUP_CEILING) < 1e-9:
        w["N"] = GROUP_CEILING - w["A"]
    return w


def test_cap_invariant_one_share_under_the_cap_is_sized_and_the_next_is_not():
    group = CAP_D - 10 * PX                               # exactly 10 sh of room under the cap
    rows = _two_group_rows(group)
    read = _read(_post_data(), _w_of(rows))
    # an F-255 size of 30 sh: 10 sh is above the remainder floor (BUDGET_PARTIAL_MIN_FRACTION), so the
    # room cut is offered rather than floored away
    out = gr.restamp(_grow([_pick(shares=30, stamp={"set": None})]), read, {"P2": _bundle()})
    sh = _size(out["grow"], rows=rows)
    assert sh == 10
    assert group + sh * PX <= CAP_D + 1e-6                # lands AT the cap, inclusive
    assert group + (sh + 1) * PX > CAP_D


def test_cap_invariant_a_group_exactly_at_the_cap_gives_zero_shares():
    rows = _two_group_rows(CAP_D)                         # A + N = exactly GROUP_CEILING
    read = _read(_post_data(), _w_of(rows))
    d = gc.decide(read, "P2", held=False, candidate=_bundle())
    assert d["decision"] == gc.HELD                       # a group AT the cap is a firm hold (>=)
    out = gr.restamp(_grow([_pick(stamp={"set": None})]), read, {"P2": _bundle()})
    assert "group_room" not in out["grow"]["new_picks"][0]
    assert _size(out["grow"], rows=rows) == 0             # no stamp: no size
    # and a hand-stamped pick at an exactly-full group still gets none from the room itself
    hand = _grow([_pick(stamp={"set": ["A", "N"], "as_of": None, "worst": False})])
    assert _size(hand, rows=rows) == 0


def test_cap_invariant_weights_rounded_to_the_cap_with_exact_value_under_it_gives_no_size():
    """The group is 40 dollars under the cap by exact market value; the read's rounded weights say the
    cap itself. Either way the pick gets no share: the rounded read is a firm hold (stamp dropped), and
    the exact 40 dollars of room is under one share."""
    rows = _two_group_rows(CAP_D - 40.0)
    rounded = dict(_w_of(rows), A=20.0, N=GROUP_CEILING - 20.0)     # the cap together: >= the cap
    read = _read(_post_data(), rounded)
    out = gr.restamp(_grow([_pick(stamp={"set": None})]), read, {"P2": _bundle()})
    assert "group_room" not in out["grow"]["new_picks"][0]
    assert _size(out["grow"], rows=rows) == 0
    exact = _read(_post_data(), _w_of(rows))
    out = gr.restamp(_grow([_pick(stamp={"set": None})]), exact, {"P2": _bundle()})
    assert out["grow"]["new_picks"][0]["group_room"]["set"] == ["A", "N"]
    assert _size(out["grow"], rows=rows) == 0             # 40 dollars of room: not one share

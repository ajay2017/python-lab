"""C4g PlanDownstreamNoLinks: a page ask (📈 Analysis / 🏠 Research / the relays) shares the group room
of the names already bought or allocated today (`ask_room_links`, `budget_view.plan_downstream(
link_states=)`, `page_sizing.plan(link_states=)`, `cap_room.Ledger.bridges_unknown`).

Fixture (gross $100,000): held H $30,000 (Tech), Home's Grow Today pseudo row P $2,000 whose group set is
[H], and an ask X at $100 with a 50-share F-255 size that joins no held group (its sector is its own).
Linked, X's group is H + P + X: $32,000 used of the $35,000 cap, so 30 shares fit.

Pinned: the linked / clear / unmeasured / failed read of every pair; HEAD's behaviour with the argument
left out; when the callable is NOT called (no pair, a reserved / released / logged ask, a held bought
name, a Grow candidate, any minute outside the session, an explicit `room_links`); that it IS called in a
DST-week session with the plan's own date; emailed rows count as bought names; the merged bucket reaches
transitively and charges each row once; independent asks do not eat each other's room; after a trade the
withheld size is worded as the group not being read, never "no room".
"""
import ast
import datetime
import pathlib

import pandas as pd
import pytest

import tests.test_page_sizing_c4a as T
from stock_analyzer import ask_room_links as arl
from stock_analyzer import budget_view as bv
from stock_analyzer import cap_room
from stock_analyzer import daily_budget as dbud
from stock_analyzer import lane_room_links as lrl
from stock_analyzer import page_sizing as ps
from stock_analyzer import watchlist_mirror as wm

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
TODAY, NOW, INPUTS, NO_TRADES, EPOCH = T.TODAY, T.NOW, T.INPUTS, T.NO_TRADES, T.EPOCH
HSET = {"set": ["H"], "as_of": None, "worst": False}
NOSET = {"set": None, "as_of": None, "worst": False}


# ═══ builders ═════════════════════════════════════════════════════════════════
def _frame(*extra):
    rows = [("H", 30000.0, "Tech"), ("O1", 20000.0, "Health"), ("O2", 20000.0, "Fin"),
            ("O3", 15000.0, "Comm"), ("O4", 15000.0, "Util")]
    return pd.DataFrame(rows + list(extra), columns=["Ticker", "Market Value", "Sector"])


def _gpick(tk, shares, group, sector="Tech"):
    p = T._pick(tk, 80, shares, sector=sector)
    p["group_room"] = {"set": list(group), "as_of": None, "worst": False}
    return p


def _x(tk="X", shares=50, group=None, sector="Energy"):
    return T._ask(tk, shares, sector=sector, group_room=dict(NOSET if group is None else group))


def _world(picks=None, allocs=None, df=None):
    df = _frame() if df is None else df
    cache, grow = T._home([_gpick("P", 20, ["H"])] if picks is None else picks, allocs=allocs, port_df=df)
    return df, cache, grow


class Rec:
    """A `link_states` recorder: gives every pair `state` (a callable maps pair -> state)."""

    def __init__(self, state="linked"):
        self.state = state
        self.calls = []

    def __call__(self, pairs, today):
        self.calls.append((list(pairs), today))
        return {p: (self.state(p) if callable(self.state) else self.state) for p in pairs}


def _down(cache, asks, df, allocs=None, trades=None, **kw):
    return bv.plan_downstream(INPUTS, NO_TRADES if trades is None else trades,
                              {} if allocs is None else allocs, cache, TODAY, NOW, asks,
                              mirror_gt=True, independent=True, port_df=df, **kw)


def _sh(out, tk):
    return T._sh(out, tk)


def _page(cache, grow, asks, df, **kw):
    kw.setdefault("wl_members", set())
    kw.setdefault("wl_ready", {})
    return T._plan(cache, asks, mode="analysis", grow=grow, port_df=df, **kw)


# ═══ the headline: linked / clear / unmeasured ═════════════════════════════════
def test_a_linked_ask_shares_the_group_room_and_is_cut_to_30():
    df, cache, _ = _world()
    rec = Rec("linked")
    out = _down(cache, [_x()], df, link_states=rec)
    r = out["results"]["X"]
    assert _sh(out, "X") == 30 and r["cut_by"] == "group"
    assert r["room_label"] == "the H, P, X group"
    assert rec.calls == [([("P", "X")], TODAY)]


def test_a_clear_pair_leaves_the_full_size():
    df, cache, _ = _world()
    assert _sh(_down(cache, [_x()], df, link_states=Rec("clear")), "X") == 50


@pytest.mark.parametrize("name,cb", [
    ("unmeasured", Rec("unmeasured")),
    ("raised", lambda pairs, today: (_ for _ in ()).throw(RuntimeError("boom"))),
    ("non_dict", lambda pairs, today: ["clear"]),
    ("none", lambda pairs, today: None),
    ("missing_pair", lambda pairs, today: {}),
    ("bad_value", lambda pairs, today: {p: 0 for p in pairs}),
    ("clearish_value", lambda pairs, today: {p: "Clear" for p in pairs}),
])
def test_anything_but_a_clear_pair_is_a_link_and_is_labelled_the_group_it_could_join(name, cb):
    df, cache, _ = _world()
    out = _down(cache, [_x()], df, link_states=cb)
    assert _sh(out, "X") == 30 and out["results"]["X"]["cut_by"] == "group"
    assert out["results"]["X"]["room_label"] == "the group it could join (H, P, X)"


def test_a_confirmed_link_keeps_the_plain_label_and_an_unconfirmed_one_is_worst():
    df, cache, _ = _world()
    out = _down(cache, [_x()], df, link_states=Rec("unmeasured"))
    assert "could join" in out["results"]["X"]["room_label"]
    out = _down(cache, [_x()], df, link_states=Rec("linked"))
    assert "could join" not in out["results"]["X"]["room_label"]


def test_the_page_sizing_default_none_fails_closed_like_unmeasured():
    df, cache, grow = _world()
    out = _page(cache, grow, [_x()], df)                               # no link_states at all
    assert _sh(out, "X") == 30
    assert out["results"]["X"]["room_label"] == "the group it could join (H, P, X)"
    out = _page(cache, grow, [_x()], df, link_states=None)
    assert _sh(out, "X") == 30
    out = _page(cache, grow, [_x()], df, link_states="not callable")
    assert _sh(out, "X") == 30
    assert _sh(_page(cache, grow, [_x()], df, link_states=Rec("clear")), "X") == 50


def test_plan_downstream_without_the_argument_is_head():
    df, cache, _ = _world()
    asks = [_x(), _x("Y", 40)]
    for kw in ({}, {"independent": True}):
        a = bv.plan_downstream(INPUTS, NO_TRADES, {}, cache, TODAY, NOW, asks, mirror_gt=True,
                               port_df=df, **kw)
        b = bv.plan_downstream(INPUTS, NO_TRADES, {}, cache, TODAY, NOW, asks, mirror_gt=True,
                               port_df=df, link_states=cap_room.NOT_WIRED, **kw)
        assert a == b
    assert _sh(a, "X") == 50                       # HEAD: sized as if alone, no link measured
    assert _sh(_down(cache, [_x()], df, link_states=Rec("clear")), "X") == _sh(a, "X")


def test_an_explicit_room_links_wins_and_measures_nothing():
    df, cache, _ = _world()
    boom = Rec(lambda p: (_ for _ in ()).throw(AssertionError("measured")))
    out = _down(cache, [_x()], df, link_states=boom, room_links={"neighbours": {}, "worst": []})
    assert boom.calls == [] and _sh(out, "X") == 50


# ═══ when the callable is NOT called ═══════════════════════════════════════════
def test_not_called_when_there_is_no_pair():
    df, cache, _ = _world(picks=[])                # nothing bought or allocated today
    rec = Rec()
    assert _sh(_down(cache, [_x()], df, link_states=rec), "X") == 50
    assert rec.calls == []


def test_not_called_for_a_reserved_ask_and_it_stays_its_emailed_size():
    allocs = {"X": T._alloc(22, source="scan:morning")}
    df, cache, _ = _world(allocs=allocs)
    rec = Rec()
    out = _down(cache, [_x()], df, allocs=allocs, link_states=rec)
    assert rec.calls == [] and out["results"]["X"]["status"] == dbud.BUDGET_RESERVED


def test_not_called_for_a_released_ask():
    allocs = {"X": T._alloc(22, released="2026-12-28T15:00:00+00:00")}
    df, cache, _ = _world(allocs=allocs)
    rec = Rec()
    out = _down(cache, [_x()], df, allocs=allocs, link_states=rec)
    assert rec.calls == []
    assert out["results"]["X"]["exhausted_by"] == dbud.EXHAUSTED_BY_RELEASED


def test_not_called_for_a_logged_ask():
    df, cache, _ = _world()
    trades = pd.DataFrame([{"traded_at": NOW.isoformat(), "action": "BUY", "ticker": "X",
                            "shares": 5, "price": 100.0}])
    rec = Rec()
    _down(cache, [_x()], df, trades=trades, link_states=rec)
    assert rec.calls == []


def test_not_called_when_the_only_bought_name_is_held():
    df, cache, _ = _world(df=_frame(("P", 2000.0, "Tech")))     # P was bought and is now in the frame
    rec = Rec()
    _down(cache, [_x()], df, link_states=rec)
    assert rec.calls == []


def test_a_held_ask_is_paired_with_the_bought_name():
    df, cache, _ = _world()
    rec = Rec("linked")
    _down(cache, [_x("O1", 50, sector="Health")], df, link_states=rec)
    assert rec.calls == [([("O1", "P")], TODAY)]


def test_not_called_for_a_grow_candidate_it_is_mirrored():
    df, cache, _ = _world()
    rec = Rec()
    out = _down(cache, [T._ask("P", 150, sector="Tech", group_room=dict(HSET))], df, link_states=rec)
    assert rec.calls == []
    assert _sh(out, "P") == 20                                   # Home's own size, mirrored


def test_a_released_row_is_never_a_pair():
    allocs = {"R": T._alloc(22, source="scan:morning", released="2026-12-28T15:00:00+00:00")}
    allocs["R"]["group_set"] = ["H"]
    df, cache, _ = _world(picks=[], allocs=allocs)
    rec = Rec()
    _down(cache, [_x()], df, allocs=allocs, link_states=rec)
    assert rec.calls == []                                       # R is released: nothing to pair with
    df, cache, _ = _world(allocs=allocs)                         # plus the live P
    rec = Rec()
    _down(cache, [_x()], df, allocs=allocs, link_states=rec)
    assert rec.calls == [([("P", "X")], TODAY)]


_CLOSED = [
    ("pre_open_0929", T.et(2026, 12, 28, 9, 29)),
    ("close_1600", T.et(2026, 12, 28, 16, 0)),
    ("half_day_1300", T.et(2026, 12, 24, 13, 0)),
    ("saturday", T.et(2026, 12, 26, 12, 0)),
    ("fri_12_25_holiday", T.et(2026, 12, 25, 12, 0)),
]


@pytest.mark.parametrize("name,t", _CLOSED, ids=[n for n, _ in _CLOSED])
def test_never_called_outside_the_session(name, t):
    df, cache, grow = _world()
    rec = Rec()
    out = _page(cache, grow, [_x()], df, now=t, link_states=rec)
    assert rec.calls == []
    assert out["state"] == ps.SESSION_HELD and out["results"]["X"]["status"] == ps.SESSION_HELD


def test_called_in_a_dst_week_session_with_the_plans_own_date():
    today = datetime.date(2027, 3, 15)                           # Monday after the spring-forward Sunday
    now = T.et(2027, 3, 15, 11, 0)
    inputs = dict(INPUTS, cash_as_of="2027-03-15T14:45:00+00:00")
    df = _frame()
    brief = {"act_today": [], "review_list": [], "grow_today": T._grow([_gpick("P", 20, ["H"])])}
    out = bv.postpass(brief, inputs, NO_TRADES, {}, today, now, None, port_df=df)
    cache = out["cache"]
    cache["brief_built_at"] = T.et(2027, 3, 15, 10, 30).isoformat()
    cache["computed_at"] = now.isoformat()
    rec = Rec("linked")
    res = ps.plan(inputs, NO_TRADES, {}, cache, today, now, [_x()], mode="analysis", port_df=df,
                  memo={"date": today.isoformat(), "epoch": EPOCH}, epoch=EPOCH,
                  wl_members=set(), wl_ready={}, digest=wm.digest(out["brief"]["grow_today"]),
                  link_states=rec)
    assert rec.calls == [([("P", "X")], today)]
    assert _sh(res, "X") == 30


# ═══ what counts as bought, how the bucket merges ══════════════════════════════
def test_a_real_emailed_row_counts_as_a_bought_name():
    e = T._alloc(22, source="scan:morning")
    e["group_set"] = ["H"]
    allocs = {"E": e}
    df, cache, _ = _world(picks=[], allocs=allocs)
    rec = Rec("linked")
    out = _down(cache, [_x()], df, allocs=allocs, link_states=rec)
    assert rec.calls == [([("E", "X")], TODAY)]
    assert _sh(out, "X") == 28                                   # H 30,000 + E 2,200 + X, 35,000 cap
    assert out["results"]["X"]["room_label"] == "the E, H, X group"


def test_the_bucket_reaches_a_chain_through_the_row_stamps():
    """X links P; Q's row stamp lists P and H2, so one bucket: H + H2 values, P + Q dollars."""
    df = pd.DataFrame([("H", 25000.0, "Tech"), ("H2", 5000.0, "Health"), ("O1", 20000.0, "Health"),
                       ("O2", 20000.0, "Fin"), ("O3", 15000.0, "Comm"), ("O4", 15000.0, "Util")],
                      columns=["Ticker", "Market Value", "Sector"])
    cache, _ = T._home([_gpick("P", 20, ["H"]), _gpick("Q", 10, ["H2", "P"], sector="Health")],
                       port_df=df)
    assert cache["bucket_of"]["Q"]["group_set"] == ["H2", "P"]
    assert cache["per_ticker"]["P"]["status"] == cache["per_ticker"]["Q"]["status"] == dbud.SIZED
    rec = Rec(lambda pair: "linked" if "P" in pair else "clear")
    out = _down(cache, [_x()], df, link_states=rec)
    assert rec.calls == [([("P", "X"), ("Q", "X")], TODAY)]
    # H 25,000 + H2 5,000 + P 2,000 + Q 1,000 = 33,000 of the 35,000 cap: 20 shares fit
    assert _sh(out, "X") == 20
    assert out["results"]["X"]["room_label"] == "the H, H2, P, Q, X group"


def test_each_bucket_row_is_charged_once_whatever_the_pair_count():
    p1, p2 = _gpick("P1", 15, ["H"]), _gpick("P2", 15, ["H"])
    df, cache, _ = _world(picks=[p1, p2])
    rec = Rec("linked")
    out = _down(cache, [_x()], df, link_states=rec)
    assert rec.calls == [([("P1", "X"), ("P2", "X")], TODAY)]
    assert _sh(out, "X") == 20                                   # H 30,000 + P1 1,500 + P2 1,500 = 33,000


def test_two_independent_asks_do_not_eat_each_others_room():
    df, cache, _ = _world()
    out = _down(cache, [_x("X"), _x("Y", 50, sector="Retail")], df, link_states=Rec("linked"))
    assert _sh(out, "X") == 30 and _sh(out, "Y") == 30


# ═══ after a trade: the group is unread, never "no room" ═══════════════════════
def _after_trade(cache, grow, asks, df, cb, **kw):
    return _page(cache, grow, asks, df, epoch=EPOCH + 1, link_states=cb, **kw)


def test_after_a_trade_a_linked_ask_reads_the_group_unread_and_a_clear_control_is_sized():
    df, cache, grow = _world()
    cb = Rec(lambda pair: "linked" if "X" in pair else "clear")
    out = _after_trade(cache, grow, [_x("X"), _x("Y", 50, sector="Retail")], df, cb)
    r = out["results"]["X"]
    assert r["status"] == dbud.BUDGET_UNKNOWN and r["room_unread"] == "group"
    assert r["note"] == bv.room_unread_note("group")
    assert r.get("exhausted_by") is None and r["ps"] is None
    assert _sh(out, "Y") == 50                                    # not linked to anything bought


def test_after_a_trade_a_row_stamped_through_a_stripped_name_makes_the_ask_unread():
    e = T._alloc(22, source="scan:morning")
    e["group_set"] = ["P"]                                        # E's stamp lists Home's pick P
    allocs = {"E": e}
    df, cache, grow = _world(allocs=allocs)
    cb = Rec(lambda pair: "linked" if pair == ("E", "X") else "clear")
    out = _after_trade(cache, grow, [_x()], df, cb, allocs=allocs)
    r = out["results"]["X"]
    assert ("E", "X") in cb.calls[0][0]
    assert r["status"] == dbud.BUDGET_UNKNOWN and r["room_unread"] == "group"
    assert r["note"] == bv.room_unread_note("group") and r.get("exhausted_by") is None


def test_after_a_trade_a_row_stamped_through_the_asks_held_group_bridges_with_no_link_measured():
    """Departure (4): X's own stamp is [H]; emailed E is stamped [H, P]. After a trade P is stripped,
    E's seed still joins P into H's bucket, so X's group holds a bought name whose group is unread:
    withheld as unread even though every measured pair is clear. Before the trade X is DECIDED from the
    same bucket (H 30,000 + E 2,200 + P 2,000 leaves 8 of 50 shares: under the floor, "Not buying
    today"), never unread."""
    e = T._alloc(22, source="scan:morning")
    e["group_set"] = ["H", "P"]
    allocs = {"E": e}
    df, cache, grow = _world(allocs=allocs)
    out = _after_trade(cache, grow, [_x(group=HSET)], df, Rec("clear"), allocs=allocs)
    r = out["results"]["X"]
    assert r["status"] == dbud.BUDGET_UNKNOWN and r["room_unread"] == "group"
    assert r["note"] == bv.room_unread_note("group") and r.get("exhausted_by") is None
    before = _page(cache, grow, [_x(group=HSET)], df, link_states=Rec("clear"), allocs=allocs)
    b = before["results"]["X"]
    assert "room_unread" not in b and b["status"] == dbud.BUDGET_EXHAUSTED
    assert b["exhausted_by"] == "group_floor" and b["room_label"] == "the E, H, P, X group"


@pytest.mark.parametrize("inputs", [{}, None])
def test_not_called_when_the_budget_basis_cannot_be_read(inputs):
    df, cache, _ = _world()
    rec = Rec("linked")
    out = bv.plan_downstream(inputs, NO_TRADES, {}, cache, TODAY, NOW, [_x()], mirror_gt=True,
                             independent=True, port_df=df, link_states=rec)
    assert rec.calls == [] and out["results"]["X"]["status"] == dbud.BUDGET_UNKNOWN


def test_after_a_trade_a_held_ask_with_no_held_group_linked_to_a_stripped_name_reads_unknown():
    df, cache, grow = _world()
    ask = _x("O1", 50, sector="Health")
    out = _after_trade(cache, grow, [ask], df, Rec("linked"), held={"O1"})
    r = out["results"]["O1"]
    assert r["status"] == dbud.BUDGET_UNKNOWN and r["room_unread"] == "group"
    assert r.get("exhausted_by") is None


def test_a_bridged_ask_never_shows_exhausted_by_for_the_group_room():
    df, cache, grow = _world()
    for cb in (Rec("linked"), Rec("unmeasured"), None):
        out = _after_trade(cache, grow, [_x()], df, cb)
        assert out["results"]["X"].get("exhausted_by") is None
        assert out["results"]["X"]["room_unread"] == "group"


def test_before_a_trade_the_same_linked_ask_is_sized_not_unread():
    df, cache, grow = _world()
    out = _page(cache, grow, [_x()], df, link_states=Rec("linked"))
    assert _sh(out, "X") == 30 and "room_unread" not in out["results"]["X"]


def test_every_other_ask_keeps_head_when_the_argument_is_left_out_after_a_trade():
    df, cache, grow = _world()
    out = bv.plan_downstream(INPUTS, NO_TRADES, {}, T.ps._strip_groups(cache), TODAY, NOW, [_x()],
                             mirror_gt=True, independent=True, port_df=df)
    assert _sh(out, "X") == 50                                    # HEAD: the unknown dollars are not X's


# ═══ the pure module ═══════════════════════════════════════════════════════════
def _cand(tk, shares=50):
    return {"ticker": tk, "sizing": {"shares": shares}}


def _frame_ok(*held):
    return {"state": "ok", "gross": 1.0, "mv": {h: 1.0 for h in held}, "sector": {}}


def test_pairs_for_shape_and_exclusions():
    allocs = {"p": {"dollars": 1, "pseudo": True}, "r": {"dollars": 1, "released_at": "x"},
              "l": {"dollars": 1}, "h": {"dollars": 1}, "res": {"dollars": 1}}
    out = arl.pairs_for([_cand("x"), _cand("res"), _cand("l"), _cand("nosz", 0), _cand("r"),
                         _cand("hh")],
                        allocs, {"L": 500.0}, _frame_ok("H", "HH"), {"R"})
    assert out["asks"] == ["HH", "X"]                  # reserved RES, logged L, released R, unsized NOSZ out
    assert out["bought"] == ["P", "RES"]               # live, not held (H is held), not logged / released
    assert out["pairs"] == [("HH", "P"), ("HH", "RES"), ("P", "X"), ("RES", "X")]
    assert all(a < b for a, b in out["pairs"])


def test_pairs_for_is_empty_when_there_is_nothing_to_pair_and_never_raises():
    assert arl.pairs_for([], {"p": {}}, {}, _frame_ok(), ())["pairs"] == []
    assert arl.pairs_for([_cand("x")], {}, {}, _frame_ok(), ())["pairs"] == []
    junk = arl.pairs_for(object(), object(), object(), object(), object())
    assert junk["failed"] is True and junk["pairs"] == [] and junk["asks"] == []
    wide = arl.pairs_for([_cand("x")], {"p": {"dollars": 1}}, None, None, None)     # an unread frame
    assert wide["pairs"] == [("P", "X")]


def test_pairs_for_falls_back_to_every_pair_flagged_failed(monkeypatch):
    monkeypatch.setattr(arl, "_live_and_rows", lambda *a: (_ for _ in ()).throw(RuntimeError()))
    out = arl.pairs_for([_cand("x")], {"p": {"dollars": 1}}, {}, _frame_ok(), ())
    assert out["failed"] is True and out["pairs"] == [("P", "X")]


def test_links_for_none_when_no_pair_and_the_clear_rule():
    assert arl.links_for({"asks": ["X"], "pairs": []}, {}) is None
    assert arl.links_for("junk", {}) is None
    spec = {"asks": ["X", "Y"], "bought": ["P", "Q"], "pairs": [("P", "X"), ("Q", "X"), ("P", "Y")]}
    out = arl.links_for(spec, {("P", "X"): "linked", ("Q", "X"): "clear", ("P", "Y"): "unmeasured"})
    assert out["neighbours"] == {"P": ["X", "Y"], "X": ["P"], "Y": ["P"]}
    assert out["worst"] == ["Y"]                       # X has a confirmed link; Y only an unmeasured one
    assert out["components"] == [["P", "X", "Y"]]
    allclear = arl.links_for(spec, {p: "clear" for p in spec["pairs"]})
    assert allclear == {"neighbours": {}, "components": [], "worst": []}
    for junk in (None, [], "x", 5):
        every = arl.links_for(spec, junk)
        assert every["worst"] == ["X", "Y"] and set(every["neighbours"]["X"]) == {"P", "Q"}


def test_links_for_a_failed_spec_links_every_pair_whatever_the_states():
    spec = {"asks": ["X"], "bought": ["P"], "pairs": [("P", "X")], "failed": True}
    out = arl.links_for(spec, {("P", "X"): "clear"})
    assert out["neighbours"] == {"P": ["X"], "X": ["P"]} and out["worst"] == ["X"]


def test_the_state_words_are_the_group_reads_own():
    assert (arl.LINKED, arl.CLEAR, arl.UNMEASURED) == (lrl.LINKED, lrl.CLEAR, lrl.UNMEASURED)


def test_links_for_matches_the_lane_extension_on_the_same_pairs():
    """The C3b-8 shape: the same neighbours / worst `lane_room_links.extend` builds."""
    pairs = [("P", "X"), ("Q", "X")]
    st = {("P", "X"): "linked", ("Q", "X"): "unmeasured"}
    mine = arl.links_for({"asks": ["X"], "pairs": pairs}, st)
    theirs = lrl.extend({"tone": "bull"}, {"base": [], "extra": ["X"], "pairs": pairs}, st)["room_links"]
    assert mine["neighbours"] == theirs["neighbours"] and mine["components"] == theirs["components"]
    # X has a confirmed link, so it is not worst; the lane's `extend` also lists the unconfirmed Q, a
    # bought name that carries no meta in the ask run (`apply_links` skips it)
    assert mine["worst"] == [] and theirs["worst"] == ["Q"]


def test_bridges_unknown_reads_the_whole_merged_bucket():
    frame = cap_room.frame_of(_frame())
    meta = {"X": {"sector": "Energy", "group": frozenset({"E"}), "group_worst": False}}
    rows = {"E": {"shares": 1, "dollars": 100.0, "group_set": ["P"], "sector": "Tech"},
            "P": {"shares": 1, "dollars": 100.0, "sector": "Tech"}}          # P: no group stamp = unread
    rooms = {"frame": frame, "meta": meta, "extra_committed": None}
    led = cap_room.build_ledger(rooms, {}, rows)
    assert led.bridges_unknown("X") is True
    meta2 = {"Z": {"sector": "Energy", "group": None, "group_worst": False}}
    led2 = cap_room.build_ledger({"frame": frame, "meta": meta2, "extra_committed": None}, {}, rows)
    assert led2.bridges_unknown("Z") is False                                  # joins nothing bought
    unk = {"sector": "Energy", "group": cap_room.UNKNOWN, "group_worst": False}
    assert led.bridges_unknown("X", unk) is False                              # already withheld
    assert led.bridges_unknown(None, "junk") in (True, False)                  # never raises


# ═══ pins ══════════════════════════════════════════════════════════════════════
def test_the_module_imports_only_cap_room_and_the_stdlib():
    tree = ast.parse((ROOT / "stock_analyzer" / "ask_room_links.py").read_text(encoding="utf-8"))
    mods = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            mods += [(node.module or "") + "." + a.name for a in node.names]
    assert sorted(mods) == ["__future__.annotations", "itertools", "stock_analyzer.cap_room"]


def test_the_module_has_no_threshold_literal_of_its_own():
    tree = ast.parse((ROOT / "stock_analyzer" / "ask_room_links.py").read_text(encoding="utf-8"))
    nums = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)
            and isinstance(n.value, (int, float)) and not isinstance(n.value, bool)}
    assert nums <= {0, 1, 2}, nums                   # a share floor and the 2-name chain; no policy value


def test_ask_room_links_is_a_gate_file():
    import sys
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/ask_room_links.py" in p._GATE_FILES

"""ClusterWeightUncapped C2a: the group cap wired into Grow Today and Home
(docs/plans/cluster-weight-b-c.md; spec 2026-12-20).

`stock_analyzer/group_cap_surfaces.py` adapts the C1 decision (`group_cap`) to the surfaces;
`daily_briefing.build_daily_briefing` takes `group_read=` and runs the group pass right after
the trend pass; the ledger, registry, held-call classification and relays learn the new
buckets; app.py publishes `_group_cap_cache`. app.py is never imported: its wiring is pinned
by AST / source (both ends). No network, no DB.
"""
from __future__ import annotations

import ast
import copy
import pathlib
import re
from datetime import date, datetime
from unittest import mock

import pandas as pd
import pytest

from stock_analyzer import (
    coord_freshness,
    evening_debrief,
    gate_held_buys,
    gate_ledger,
    gate_registry,
    group_cap as gc,
    grow_dropoff,
    home_currency,
    redeploy_buy_check,
    sizing_path,
)
from stock_analyzer import group_cap_surfaces as gcs
from stock_analyzer.constants import GROUP_CEILING
from stock_analyzer.daily_briefing import build_daily_briefing
from tests._ast_cache import shared_tree, source_segment
from tests.conftest import make_port_df
from tests.test_daily_briefing import _etf_candidate
from tests.test_entry_hold_c4b import _OPEN_READ, _PREOPEN_READ, TODAY, _read
from tests.test_group_cap import (
    FORBIDDEN,
    MON,
    _book,
    _cand_book,
    _cand_like,
    _closes,
    _entry,
    _fill,
    _read as _gc_read,
    _rets,
)
from tests.test_trend_hold_a1 import CLEAR_S, HOLD_S, UNKNOWN_S

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = (ROOT / "app.py").read_text(encoding="utf-8")
CAP = GROUP_CEILING


def _firm_read():
    """ANT + CRWD = exactly the cap; SNDK / OKTA / X / Y small. Returns (read, data)."""
    data = _cand_book()
    return _gc_read(data, _fill(data, {"ANT": 20.0, "CRWD": CAP - 20.0, "SNDK": 3.0})), data


def _ant_like_df():
    """A close frame that links to the ANT / CRWD family (seed family 0)."""
    return _cand_like([0])["df"]


def _free_df():
    return _entry(_closes(_rets(77, 200)))["df"]


# ═════════════════ 0. the carried fix (group_cap._decide_candidate) ═══════════════════════
def test_candidate_linked_to_a_firm_group_is_held_when_a_weight_elsewhere_is_unknown():
    data = _cand_book()
    w = _fill(data, {"ANT": 20.0, "CRWD": CAP - 20.0})
    w["SNDK"] = None                                 # an unknown weight elsewhere in the book
    r = _gc_read(data, w)
    d = gc.decide(r, "NEW", held=False, candidate=_cand_like([0]))
    assert d["decision"] == gc.HELD and d["check"] == gc.CHECK_GROUP
    assert d["lo"] == CAP                            # inclusive: exactly at the cap
    assert d["hi"] is None
    assert "Not buying today" in d["reason"]


def test_candidate_unknown_weight_on_the_linked_group_is_still_no_decision():
    data = _cand_book()
    r = _gc_read(data, _fill(data, {"SNDK": None}))
    d = gc.decide(r, "NEW", held=False, candidate=_cand_like([1]))
    assert d["decision"] == gc.NO_DECISION and d["lo"] is None


# ═════════════════ 1. group_cap_surfaces: strict_weights ═══════════════════════════════
def _frame(rows, cols=("Ticker", "Weight (%)")):
    return pd.DataFrame(rows, columns=list(cols))


def test_strict_weights_reads_the_gate_column_when_present_else_weight():
    df = pd.DataFrame({"Ticker": ["ant", "CRWD"], "Weight (%)": [1.0, 2.0],
                       "Gate Weight (%)": [10.0, 20.0]})
    assert gcs.strict_weights(df) == {"ANT": 10.0, "CRWD": 20.0}
    assert gcs.strict_weights(df.drop(columns=["Gate Weight (%)"])) == {"ANT": 1.0, "CRWD": 2.0}


@pytest.mark.parametrize("bad", [None, float("nan"), "12", "x", True, False, float("inf")])
def test_strict_weights_an_unknown_cell_is_none_never_zero(bad):
    df = pd.DataFrame({"Ticker": ["ANT", "CRWD"], "Weight (%)": [5.0, bad]}, dtype=object)
    out = gcs.strict_weights(df)
    assert out["ANT"] == 5.0 and out["CRWD"] is None


def test_strict_weights_bad_frame_is_none_and_empty_is_empty():
    assert gcs.strict_weights(None) is None
    assert gcs.strict_weights("x") is None
    assert gcs.strict_weights(pd.DataFrame({"Weight (%)": [1.0]})) is None      # no Ticker
    assert gcs.strict_weights(pd.DataFrame({"Ticker": ["A"]})) is None          # no weight column
    assert gcs.strict_weights(pd.DataFrame(columns=["Ticker", "Weight (%)"])) == {}
    assert gcs.strict_weights(pd.DataFrame()) == {}


def test_strict_weights_does_not_reuse_gate_wt():
    src = (ROOT / "stock_analyzer" / "group_cap_surfaces.py").read_text(encoding="utf-8")
    assert "_gate_wt" not in src


# ═════════════════ 1. candidate_bundles ═══════════════════════════════════════════════
def test_candidate_bundles_takes_stock_composites_and_etf_bundles():
    comp = {"nvda": {"df": _free_df()}, "BAD": {"df": None}, "ODD": "x"}
    etfs = [{"ticker": "spy", "group": "g", "bundle": {"df": _ant_like_df()}},
            {"ticker": "QQQ", "group": "h", "bundle": None},
            {"ticker": "IWM", "kind": "held_group", "reason": "r"}]
    out = gcs.candidate_bundles(comp, etfs)
    assert set(out) == {"NVDA", "SPY"}
    assert out["SPY"]["df"] is not None
    assert gcs.candidate_bundles(None, None) == {}
    assert gcs.candidate_bundles("junk", 5) == {}


def test_candidate_bundles_history_key_is_accepted():
    out = gcs.candidate_bundles({"A": {"history": _free_df()}}, [])
    assert "A" in out


# ═════════════════ 1. cache_entry / read_from_cache ═══════════════════════════════════
def _not_loaded():
    from stock_analyzer import budget_view
    return {"state": "unread", "reason": budget_view.HOME_NOT_LOADED_WHY}


def test_cache_entry_shape():
    r, _ = _firm_read()
    e = gcs.cache_entry(r, day=date(2026, 12, 21), epoch=4, built_at="2026-12-21T10:00:00-05:00")
    assert e == {"day": "2026-12-21", "epoch": 4, "built_at": "2026-12-21T10:00:00-05:00",
                 "read": r}


def test_read_from_cache_today_and_same_epoch_returns_the_read():
    r, _ = _firm_read()
    e = gcs.cache_entry(r, day=MON, epoch=7, built_at="x")
    assert gcs.read_from_cache(e, MON, 7) is r


@pytest.mark.parametrize("label,cache_day,today,epoch_now", [
    ("yesterday", date(2026, 12, 20), date(2026, 12, 21), 7),
    ("other epoch", date(2026, 12, 21), date(2026, 12, 21), 8),
    ("saturday visit with a friday cache", date(2026, 12, 18), date(2026, 12, 19), 7),
    ("holiday visit with a 12-24 cache", date(2026, 12, 24), date(2026, 12, 25), 7),
])
def test_read_from_cache_stale_reads_as_not_loaded(label, cache_day, today, epoch_now):
    r, _ = _firm_read()
    e = gcs.cache_entry(r, day=cache_day, epoch=7, built_at="x")
    assert gcs.read_from_cache(e, today, epoch_now) == _not_loaded(), label


@pytest.mark.parametrize("bad", [None, "x", [], {}, {"day": "2026-12-21", "epoch": 7},
                                 {"day": "2026-12-21", "epoch": 7, "read": None}])
def test_read_from_cache_absent_or_garbled_reads_as_not_loaded(bad):
    assert gcs.read_from_cache(bad, MON, 7) == _not_loaded()


def test_a_not_loaded_read_holds_every_buy_with_the_home_reason():
    d = gcs.decide_for(_not_loaded(), "NEW", None)
    assert d["decision"] == gc.UNREAD
    assert "open" in d["reason"] and "Home" in d["reason"]


# ═════════════════ 1. decide_for ═══════════════════════════════════════════════════════
def test_decide_for_treats_a_held_name_as_an_add_and_others_as_candidates():
    r, _ = _firm_read()
    add = gcs.decide_for(r, "ant", None)
    assert add["decision"] == gc.HELD and add["reason"].startswith("Not an add today")
    buy = gcs.decide_for(r, "NEW", _cand_like([0]))
    assert buy["decision"] == gc.HELD and buy["reason"].startswith("Not buying today")
    assert gcs.decide_for(r, "NEW", _entry(_closes(_rets(77, 200))))["decision"] == gc.CLEAR


def test_decide_for_unread_read_is_not_held_as_an_add():
    d = gcs.decide_for({"state": "unread", "reason": "r"}, "ANT", None)
    assert d["decision"] == gc.UNREAD


# ═════════════════ 1. clause() over every decide() kind ═════════════════════════════════
def _all_group_decisions():
    from tests.test_group_cap import _all_decisions
    return _all_decisions()


def test_clause_strips_the_leading_prefix_for_every_decision_kind():
    prefixes = ("Not buying today: ", "Not an add today: ", "No buy decision: ",
                "No add decision: ", "No buy decision on correlated groups today: ")
    seen_prefixes = set()
    kinds = set()
    firm, _ = _firm_read()
    extra = [gc.decide(firm, "NEW", held=False, candidate=_cand_like([0])),
             gc.decide(firm, "NEW", held=False, candidate=_entry(_closes(_rets(77, 200))))]
    for d in _all_group_decisions() + extra:
        c = gcs.clause(d)
        kinds.add(d["decision"])
        if d["decision"] == gc.CLEAR:
            assert c is None
            continue
        pre = next(p for p in prefixes if d["reason"].startswith(p))
        seen_prefixes.add(pre)
        assert c == d["reason"][len(pre):]
        assert ": " not in d["reason"].split(": ", 1)[0]
    assert kinds == {gc.CLEAR, gc.HELD, gc.NO_DECISION, gc.UNREAD}
    assert seen_prefixes == set(prefixes)


def test_clause_is_none_for_non_decisions():
    assert gcs.clause(None) is None
    assert gcs.clause({}) is None


# ═════════════════ 1. memo_signature ═══════════════════════════════════════════════════
def _sig_read(a=20.0, b=15.0):
    data = _cand_book()
    return _gc_read(data, _fill(data, {"ANT": a, "CRWD": b}))


def test_memo_signature_ignores_small_intraday_drift_without_a_flag_change():
    base = gcs.memo_signature(_sig_read(18.0, 14.0))          # 32.0
    assert gcs.memo_signature(_sig_read(18.15, 14.15)) == base    # 32.3: still under the cap
    hash(base)


def test_memo_signature_changes_on_a_firm_flag_flip():
    assert gcs.memo_signature(_sig_read(20.0, CAP - 20.0)) != gcs.memo_signature(
        _sig_read(20.0, CAP - 20.1))


def test_memo_signature_changes_on_membership_and_unmeasured_set():
    base = gcs.memo_signature(_sig_read())
    from tests.test_group_cap import _independent
    ind = _independent(("ANT", "CRWD", "Y"))
    other = gcs.memo_signature(_gc_read(ind, _fill(ind, {"ANT": 20.0, "CRWD": 15.0})))
    assert other != base
    young = _book([["ANT", "CRWD"], ["X"], ["YNG"]], short={"YNG": 10})
    young2 = _book([["ANT", "CRWD"], ["X"], ["YNG"]])
    a = gcs.memo_signature(_gc_read(young, _fill(young, {"ANT": 10.0, "CRWD": 10.0})))
    b = gcs.memo_signature(_gc_read(young2, _fill(young2, {"ANT": 10.0, "CRWD": 10.0})))
    assert a != b


def test_memo_signature_non_dict_and_unread_read_are_hashable():
    assert hash(gcs.memo_signature(None)) is not None
    u = gcs.memo_signature({"state": "unread", "reason": "r"})
    assert u != gcs.memo_signature({"state": "unread", "reason": "other"})
    assert gcs.memo_signature({"state": "not_applicable"}) != u


# ═════════════════ 1. apply_grow_safely ═════════════════════════════════════════════════
def _grow():
    return {
        "tone": "bull", "entry_hold": None,
        "new_picks": [
            {"ticker": "NEW", "price": 10.0, "composite_score": 70, "score": 66, "sector": "Tech",
             "asset_type": "stock", "sizing": {"shares": 3}},
            {"ticker": "FREE", "price": 20.0, "composite_score": 71, "score": 67, "sector": "Energy",
             "asset_type": "stock", "sizing": {"shares": 2}},
            {"ticker": "NOBUNDLE", "price": 5.0, "composite_score": 72, "score": 60, "sector": "Tech",
             "asset_type": "stock", "sizing": {"shares": 1}},
        ],
        "add_positions": [
            {"ticker": "ANT", "score": 80, "sector": "Tech", "asset_type": "stock",
             "sizing": {"shares": 1}},
        ],
        "overflow_picks": [{"ticker": "OVR", "composite_score": 75},
                           {"ticker": "OVRFREE", "composite_score": 74}],
        "flat_day_held": [{"ticker": "FLT"}],
    }


def _cands():
    return {"NEW": _cand_like([0]), "FREE": _entry(_closes(_rets(77, 200))),
            "OVR": _cand_like([0]), "OVRFREE": _entry(_closes(_rets(78, 200)))}


def test_apply_grow_safely_matches_apply_to_grow_when_nothing_raises():
    r, _ = _firm_read()
    g = _grow()
    out = gcs.apply_grow_safely(g, r, _cands(), {"ANT": 55.5})
    ref = gc.apply_to_grow(g, r, _cands(), {"ANT": 55.5})
    assert [p["ticker"] for p in out["new_picks"]] == [p["ticker"] for p in ref["new_picks"]]
    assert "FREE" in [p["ticker"] for p in out["new_picks"]]
    held = {p["ticker"]: p for p in out["group_held_picks"]}
    assert held["NEW"]["gate_id"] == "G-39g"
    assert held["NOBUNDLE"]["gate_id"] is None and held["NOBUNDLE"]["check"] == gc.CHECK_GROUP_UNMEASURED
    assert [a["ticker"] for a in out["group_held_adds"]] == ["ANT"]
    assert out["group_held_adds"][0]["gate_id"] == "G-39g"


def test_apply_grow_safely_retries_with_an_unread_read_when_the_pass_raises(monkeypatch):
    r, _ = _firm_read()
    real = gc.apply_to_grow
    seen = []

    def flaky(grow, read, candidates=None, add_prices=None):
        seen.append(read)
        if len(seen) == 1:
            raise RuntimeError("boom")
        return real(grow, read, candidates, add_prices)
    monkeypatch.setattr(gc, "apply_to_grow", flaky)
    out = gcs.apply_grow_safely(_grow(), r, _cands(), {})
    assert seen[1] == {"state": "unread", "reason": "the group check didn't complete"}
    assert out["new_picks"] == [] and out["add_positions"] == []
    for rec in out["group_held_picks"] + out["group_held_adds"]:
        assert rec["gate_id"] is None and rec["check"] == gc.CHECK_GROUP_UNREAD


def test_apply_grow_safely_double_failure_moves_everything_never_unfiltered(monkeypatch):
    r, _ = _firm_read()

    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(gc, "apply_to_grow", boom)
    g = _grow()
    before = copy.deepcopy(g)
    out = gcs.apply_grow_safely(g, r, _cands(), {})
    assert g == before
    assert out["new_picks"] == [] and out["add_positions"] == []
    assert {x["ticker"] for x in out["group_held_picks"]} == {"NEW", "FREE", "NOBUNDLE"}
    assert [x["ticker"] for x in out["group_held_adds"]] == ["ANT"]
    for rec in out["group_held_picks"] + out["group_held_adds"]:
        assert rec["gate_id"] is None and rec["check"] == gc.CHECK_GROUP_UNREAD
        assert rec["reason"] and rec["clears_when"]
    assert all("sizing" not in c for c in out["group_held_pick_cards"] + out["group_held_add_cards"])
    assert out["overflow_picks"] == g["overflow_picks"]


def test_apply_grow_safely_double_failure_still_respects_a_day_hold(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(gc, "apply_to_grow", boom)
    g = {**_grow(), "entry_hold": {"check": "trend"}}
    out = gcs.apply_grow_safely(g, {"state": "ok"}, {}, {})
    assert out["new_picks"] == g["new_picks"]            # already held by the day: nothing moves
    assert out["group_held_picks"] == [] and out["group_held_adds"] == []


def test_apply_grow_safely_non_dict_grow_is_returned_as_given():
    assert gcs.apply_grow_safely(None, {}, {}, {}) is None


# ═════════════════ 1. hold_overflow ═════════════════════════════════════════════════════
def test_hold_overflow_moves_non_clear_overflow_names_to_group_held_other():
    r, _ = _firm_read()
    g = gcs.apply_grow_safely(_grow(), r, _cands(), {})
    before = copy.deepcopy(g)
    out = gcs.hold_overflow(g, r, _cands())
    assert g == before                                          # never mutated
    assert [o["ticker"] for o in out["overflow_picks"]] == ["OVRFREE"]
    other = out["group_held_other"]
    assert [o["ticker"] for o in other] == ["OVR"]
    assert other[0]["reason"].startswith("Not buying today") and other[0]["clears_when"]
    assert other[0].get("gate_id") is None


def test_hold_overflow_key_is_always_present_and_noops_on_a_day_hold_or_bear():
    r, _ = _firm_read()
    for patch in ({"entry_hold": {"check": "trend"}}, {"tone": "bear"}):
        g = {**gcs.apply_grow_safely(_grow(), r, _cands(), {}), **patch}
        out = gcs.hold_overflow(g, r, _cands())
        assert out["group_held_other"] == []
        assert out["overflow_picks"] == g["overflow_picks"]
    clean = gcs.hold_overflow({"new_picks": []}, r, {})
    assert clean["group_held_other"] == []
    assert gcs.hold_overflow(None, r, {}) is None


def test_group_held_other_is_never_ledgered():
    r, _ = _firm_read()
    g = gcs.hold_overflow(gcs.apply_grow_safely(_grow(), r, _cands(), {}), r, _cands())
    assert g["group_held_other"]
    rows = gate_ledger.build_suppression_rows(g, rec_date=date(2026, 12, 21), source="app",
                                              tone="bull")
    assert "OVR" not in {x["ticker"] for x in rows}
    assert "group_held_other" not in gate_ledger._BUCKET_LANES


# ═════════════════ 2. Grow Today through build_daily_briefing ═══════════════════════════
def _brief(etf, *, group_read="unset", trend_state=None, ctx=None, port=None):
    port_df = make_port_df(port or [{"ticker": "HELD", "weight": 10.0, "sector": "Tech"}])
    kw = {}
    if group_read != "unset":
        kw["group_read"] = group_read
    if trend_state is not None:
        kw["trend_state"] = trend_state
    return build_daily_briefing(
        port_df=port_df, alert_list=[], risk_recs=[], news_items=[], macro_events=[],
        held_data={}, scanner_results=None, portfolio_value=100_000.0, today=TODAY,
        market_context=ctx or _read(_OPEN_READ), etf_candidates=[etf], **kw)


def test_an_etf_pick_linked_to_a_firm_group_is_held_with_g39g():
    r, _ = _firm_read()
    b = _brief(_etf_candidate("SPY", df=_ant_like_df()), group_read=r)
    g = b["grow_today"]
    assert g["new_picks"] == []
    rec = g["group_held_picks"][0]
    assert rec["ticker"] == "SPY" and rec["gate_id"] == "G-39g" and rec["check"] == "group"
    assert g["group_held_pick_cards"][0]["ticker"] == "SPY"
    assert g["group_held_other"] == []
    rows = gate_ledger.build_suppression_rows(g, rec_date=TODAY, source="app", tone="bull")
    assert [(x["ticker"], x["gate_id"], x["lane"]) for x in rows if x["gate_id"] == "G-39g"] == [
        ("SPY", "G-39g", "new_pick")]


def test_an_unlinked_etf_pick_stays_in_new_picks():
    r, _ = _firm_read()
    g = _brief(_etf_candidate("SPY", df=_free_df()), group_read=r)["grow_today"]
    assert [p["ticker"] for p in g["new_picks"]] == ["SPY"]
    assert g["group_held_picks"] == []


def test_an_etf_pick_with_no_bundle_prices_reads_no_decision_with_no_gate_id():
    r, _ = _firm_read()
    g = _brief(_etf_candidate("SPY", df=None), group_read=r)["grow_today"]
    assert g["new_picks"] == []
    rec = g["group_held_picks"][0]
    assert rec["gate_id"] is None and rec["check"] == gc.CHECK_GROUP_UNMEASURED
    rows = gate_ledger.build_suppression_rows(g, rec_date=TODAY, source="app", tone="bull")
    assert not [x for x in rows if x["gate_id"] == "G-39g"]


def test_group_read_none_leaves_the_brief_byte_identical():
    etf = _etf_candidate("SPY", df=_ant_like_df())
    base = _brief(etf)["grow_today"]
    none = _brief(etf, group_read=None)["grow_today"]
    assert base == none
    for k in ("group_cap", "group_held_picks", "group_held_adds", "group_held_other",
              "group_held_pick_cards", "group_held_add_cards"):
        assert k not in none
    assert [p["ticker"] for p in none["new_picks"]] == ["SPY"]


def test_an_unread_group_read_holds_the_pick_with_the_reason():
    g = _brief(_etf_candidate("SPY", df=_free_df()),
               group_read={"state": "unread", "reason": "price data didn't load for ANT"}
               )["grow_today"]
    assert g["new_picks"] == []
    rec = g["group_held_picks"][0]
    assert rec["check"] == gc.CHECK_GROUP_UNREAD and rec["gate_id"] is None
    assert "price data didn't load for ANT" in rec["reason"]


def test_the_brief_still_builds_when_the_group_pass_raises(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(gc, "apply_to_grow", boom)
    r, _ = _firm_read()
    g = _brief(_etf_candidate("SPY", df=_free_df()), group_read=r)["grow_today"]
    assert g["new_picks"] == []                                # never returned unfiltered
    assert g["group_held_picks"][0]["check"] == gc.CHECK_GROUP_UNREAD


def test_no_ticker_is_in_both_new_picks_and_group_held_picks():
    r, _ = _firm_read()
    for df in (_ant_like_df(), _free_df(), None):
        g = _brief(_etf_candidate("SPY", df=df), group_read=r)["grow_today"]
        assert not ({p["ticker"] for p in g["new_picks"]}
                    & {p["ticker"] for p in g["group_held_picks"]})


# ═════════════════ 5. trend-held / bear / pre-open days ═════════════════════════════════
def _ledger_rows(g):
    return gate_ledger.build_suppression_rows(g, rec_date=TODAY, source="app", tone="bull")


def test_trend_held_day_writes_identical_g37g_rows_and_no_g39g():
    etf = _etf_candidate("SPY", df=_ant_like_df())
    r, _ = _firm_read()
    runs = {}
    for name, gr in (("none", None), ("firm", r),
                     ("unread", {"state": "unread", "reason": "x"})):
        g = _brief(etf, group_read=gr, trend_state=HOLD_S)["grow_today"]
        assert isinstance(g["entry_hold"], dict)
        runs[name] = _ledger_rows(g)
        assert not [x for x in runs[name] if x["gate_id"] == "G-39g"]
        if gr is not None:
            assert g["group_held_picks"] == [] and g["group_held_adds"] == []
    assert runs["none"] == runs["firm"] == runs["unread"]
    assert any(x["gate_id"] == "G-37g" for x in runs["none"])


def test_clear_trend_does_not_change_the_group_hold():
    r, _ = _firm_read()
    # D1 C3: a clear-trend day also runs the own-chart gate. The candidate frame here is built for the
    # group read (its bars run to Dec 2026, after the golden day), so it has no completed bars to
    # read on 2026-10-15 and would be an own-chart abstention. Re-pinned with intent: the chart read
    # is stubbed CLEAR, so this test still proves the group hold is the same with a clear trend.
    from stock_analyzer import own_chart_hold
    from tests._chart_frames import frame
    clear = own_chart_hold.stats_json(own_chart_hold.read(frame(level=450.0), date(2026, 10, 15)))
    with mock.patch.object(own_chart_hold, "read", return_value=clear):
        g = _brief(_etf_candidate("SPY", df=_ant_like_df()), group_read=r,
                   trend_state=CLEAR_S)["grow_today"]
    assert g["group_held_picks"][0]["gate_id"] == "G-39g"


def test_unreadable_trend_day_makes_no_group_rows():
    r, _ = _firm_read()
    g = _brief(_etf_candidate("SPY", df=_ant_like_df()), group_read=r,
               trend_state=UNKNOWN_S)["grow_today"]
    assert not [x for x in _ledger_rows(g) if x["gate_id"] == "G-39g"]


def test_pre_open_and_bear_days_write_no_group_rows():
    r, _ = _firm_read()
    etf = _etf_candidate("SPY", df=_ant_like_df())
    pre = _brief(etf, group_read=r, ctx=_read(_PREOPEN_READ))["grow_today"]
    assert isinstance(pre["entry_hold"], dict)
    assert not pre.get("group_held_picks")
    bear = _brief(etf, group_read=r, ctx=_read(_OPEN_READ, tone="bear", sp500_pct=-2.0))["grow_today"]
    assert not bear.get("group_held_picks")
    assert not [x for x in _ledger_rows(bear) if x["gate_id"] == "G-39g"]


# ═════════════════ 3. ledger, registry, held-call classification, relays ═════════════════
def test_ledger_lanes_and_gate_ids_for_the_group_buckets():
    assert gate_ledger._BUCKET_LANES["group_held_picks"] == "new_pick"
    assert gate_ledger._BUCKET_LANES["group_held_adds"] == "add_winner"
    assert gate_ledger._BUCKET_GATE_ID["group_held_picks"] == "G-39g"
    assert gate_ledger._BUCKET_GATE_ID["group_held_adds"] == "G-39g"
    assert "group_held_other" not in gate_ledger._BUCKET_LANES


def test_only_a_firm_group_row_writes_a_ledger_row():
    r, _ = _firm_read()
    g = gc.apply_to_grow(_grow(), r, _cands(), {"ANT": 55.5})
    rows = gate_ledger.build_suppression_rows(g, rec_date=MON, source="app", tone="bull")
    got = {(x["ticker"], x["gate_id"], x["lane"]) for x in rows}
    assert ("NEW", "G-39g", "new_pick") in got and ("ANT", "G-39g", "add_winner") in got
    assert "NOBUNDLE" not in {x["ticker"] for x in rows}          # no-decision: gate_id None


def test_watchlist_group_kind_maps_to_g39_and_the_other_two_kinds_to_no_row():
    card = {"ticker": "AAA", "action": "NEAR_ENTRY", "price": 10.0, "score": 80}
    kw = dict(rec_date=MON, source="app")
    rows = gate_ledger.build_watchlist_suppression_rows([{**card, "suppression_kind": "group"}], **kw)
    assert [(x["gate_id"], x["lane"]) for x in rows] == [("G-39", "downgrade")]
    assert "group" in gate_ledger._WATCHLIST_REASON
    for kind in ("group_unmeasured", "group_unread"):
        assert gate_ledger.build_watchlist_suppression_rows(
            [{**card, "suppression_kind": kind}], **kw) == []


def test_registry_has_both_ids():
    assert "G-39" in gate_registry.GATE_IDS and "G-39g" in gate_registry.GATE_IDS
    assert gate_registry.GATE_IDS["G-39"].startswith("Correlated group at or above the group cap")
    assert gate_registry.GATE_IDS["G-39g"].startswith("Correlated group at or above the group cap")
    ids = list(gate_registry.GATE_IDS)
    assert ids.index("G-39") > ids.index("G-37g") and ids.index("G-39g") > ids.index("G-39")


def test_group_cap_constants_match_the_registered_ids():
    assert gc.GROW_GATE_ID in gate_registry.GATE_IDS and gc.WATCH_GATE_ID in gate_registry.GATE_IDS


def test_held_call_classification():
    assert "G-39g" in gate_held_buys.HELD_CALL_GATES["new_pick"]
    assert "G-39g" in gate_held_buys.HELD_CALL_GATES["add_winner"]
    assert "G-39" in gate_held_buys.HELD_CALL_GATES["downgrade"]
    assert gate_held_buys.GATE_PHRASES["G-39g"] == "the correlated-group cap"
    assert gate_held_buys.GATE_PHRASES["G-39"] == "the correlated-group cap"
    assert set(gate_held_buys.GATE_PHRASES) == set(gate_held_buys.HELD_CALL_IDS)
    assert set(gate_held_buys._PICK_ORDER) >= set(gate_held_buys.HELD_CALL_IDS)
    order = gate_held_buys._PICK_ORDER
    assert order.index("G-39g") > order.index("G-05") and order.index("G-39g") > order.index("G-16")
    assert order.index("G-39g") < order.index("G-25")
    assert gate_held_buys.gate_phrase("G-39g") == "the correlated-group cap"


def test_a_g39g_row_is_a_counted_held_call_with_the_group_caption():
    row = {"ticker": "SPY", "gate_id": "G-39g", "lane": "new_pick", "counterfactual": True,
           "rec_date": "2026-12-21", "source": "app", "composite_score": 80.0}
    cap = gate_held_buys.log_trade_caption([row], "SPY", date(2026, 12, 21))
    assert cap is not None and "the correlated-group cap" in cap
    add = dict(row, ticker="ANT", lane="add_winner")
    wl = dict(row, ticker="WLX", gate_id="G-39", lane="downgrade")
    prepared = gate_held_buys.prepare_holds([row, add, wl])
    assert set(prepared) == {"SPY", "ANT", "WLX"}


def test_group_held_add_reads_paused_in_the_sizing_path():
    assert "group_held_adds" in sizing_path._PAUSE_BUCKETS
    r, _ = _firm_read()
    g = gc.apply_to_grow({"tone": "bull", "entry_hold": None, "new_picks": [],
                          "add_positions": [{"ticker": "ANT", "score": 80, "sector": "Tech",
                                             "asset_type": "stock", "sizing": {}}]}, r, {}, {})
    v = sizing_path.held_add_verdict(
        "ANT", g, brief_date=date(2026, 12, 21), today=date(2026, 12, 21), brief_epoch=3,
        epoch=3, home_ctx={}, now_et=datetime(2026, 12, 21, 10, 0))
    assert v["state"] == "paused"
    assert "Not an add today" in v["reason"] and "group cap" in v["reason"]


def test_redeploy_relays_the_group_buckets_and_never_names_a_pick_it_didnt_get():
    assert "group_held_picks" in redeploy_buy_check._GROW_PICK_HOLD_BUCKETS
    assert "group_held_adds" in redeploy_buy_check._GROW_PICK_HOLD_BUCKETS
    r, _ = _firm_read()
    g = gc.apply_to_grow(_grow(), r, _cands(), {})
    hold = redeploy_buy_check.grow_ticker_hold(
        g, "NEW", brief_date=TODAY, today=TODAY, brief_epoch=1, epoch=1)
    assert hold["bucket"] == "group_held_picks" and hold["gate_id"] == "G-39g"
    assert hold["clears_when"] and "Not buying today" in hold["reason"]


def test_redeploy_drift_guard_reads_the_group_modules_too():
    src = "".join((ROOT / "stock_analyzer" / f).read_text(encoding="utf-8")
                  for f in ("daily_briefing.py", "group_cap.py", "group_cap_surfaces.py"))
    literals = set(re.findall(r'"([a-z_]+_picks)"', src))
    assert "group_held_picks" in literals
    held_lists = literals - {"new_picks", "overflow_picks"}
    assert held_lists <= set(redeploy_buy_check._GROW_PICK_HOLD_BUCKETS)


def test_evening_debrief_counts_the_three_group_buckets():
    labels = dict(evening_debrief._HELD_BACK_OTHER)
    assert labels["group_held_picks"] == "correlated-group cap (would-be picks)"
    assert labels["group_held_adds"] == "correlated-group cap (would-be adds)"
    assert labels["group_held_other"] == "correlated-group cap (cleared every other check)"
    grow = {"group_held_picks": [{"ticker": "A"}], "group_held_adds": [{"ticker": "B"}],
            "group_held_other": [{"ticker": "C"}]}
    got = dict(evening_debrief._held_buckets(grow))
    assert set(got) == set(labels[k] for k in ("group_held_picks", "group_held_adds",
                                               "group_held_other"))


def _dropoff(buckets, ticker="SPY"):
    return grow_dropoff.derive_dropoffs(
        [{"ticker": ticker, "first_seen_at": "2026-12-21T14:00:00+00:00",
          "composite_at_surface": 80.0}],
        set(), buckets, None, set())


def test_grow_dropoff_attributes_a_group_held_pick():
    rec = {"ticker": "SPY", "composite_score": 81.0,
           "reason": "Not buying today: SPY moves with ANT (0.90), whose group is 35.0% of your "
                     "book, at or above your 35% group cap."}
    out = _dropoff({"group_held_picks": [rec]})
    assert out[0]["reason_code"] == "group_held" and out[0]["has_confident_reason"] is True
    assert "group cap" in out[0]["reason_text"]
    out2 = _dropoff({"group_held_other": [rec]})
    assert out2[0]["reason_code"] == "group_held"
    assert _dropoff({"group_held_picks": []})[0]["reason_code"] == "unattributed"


# ═════════════════ 13. coord_freshness ═════════════════════════════════════════════════
def test_group_cap_cache_is_registered_as_a_home_gate_cache():
    ent = coord_freshness.PORTFOLIO_DEPENDENT_KEYS["_group_cap_cache"]
    assert ent["producer"] == "home" and ent["tier"] == coord_freshness.TIER_GATE
    assert coord_freshness._DIMENSION_LABELS["_group_cap_cache"] == "correlated-group cap"
    # the surfaces that read it (C2b): Watchlist, Analysis and Signals (its redeploy headline runs
    # the buy check's group leg). Summary / Trade Journal read the Brief through the memo, not
    # this cache, so a banner there would claim a scope they lack.
    for suffix in ("wl", "an", "aa"):
        assert "_group_cap_cache" in coord_freshness.SURFACE_KEYS[suffix], suffix
    for suffix in ("sm", "tj"):
        assert "_group_cap_cache" not in coord_freshness.SURFACE_KEYS[suffix], suffix


def test_group_cap_cache_expires_with_home_and_is_not_self_checked():
    assert "_group_cap_cache" in home_currency.expiry_keys()
    assert "_group_cap_cache" not in home_currency.DAY_SELF_CHECKED


def test_group_cap_cache_is_a_sentinel_key_in_the_antipattern_gate():
    src = (ROOT / "scripts" / "check_antipatterns.py").read_text(encoding="utf-8")
    assert '"_group_cap_cache"' in src


def test_group_cap_surfaces_is_a_gate_file():
    import sys
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    files = list(p._GATE_FILES)
    assert "stock_analyzer/group_cap_surfaces.py" in files


# ═════════════════ 18. app.py wiring, both ends ═════════════════════════════════════════
_TREE = shared_tree(ROOT / "app.py")


def _calls(tree, callee):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and getattr(n.func, "id", getattr(n.func, "attr", None)) == callee]


def test_both_home_brief_builds_pass_group_read():
    calls = _calls(_TREE, "build_daily_briefing")
    assert len(calls) == 2
    for c in calls:
        kws = {k.arg: k.value for k in c.keywords}
        assert "group_read" in kws
        assert isinstance(kws["group_read"], ast.Name) and kws["group_read"].id == "_gc_read"


def test_home_group_read_uses_the_holdings_list_and_strict_weights_never_gate_wt():
    """AST pin on the `group_cap.read(` call that assigns `_gc_read`: its held tickers come from
    the HOLDINGS list (a holding whose prices didn't load has no held_data entry, which is what
    makes the read unread), its weights from `strict_weights(port_df)`, never `_gate_wt`."""
    assigns = [n for n in ast.walk(_TREE) if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "_gc_read" for t in n.targets)
               and isinstance(n.value, ast.Call)
               and ast.unparse(n.value.func) == "group_cap.read"]
    assert len(assigns) == 1
    args = assigns[0].value.args
    assert len(args) == 4
    assert ast.unparse(args[0]) == "held_data"
    assert isinstance(args[1], ast.ListComp) and ast.unparse(args[1].generators[0].iter) == "holdings"
    assert ast.unparse(args[2]) == "group_cap_surfaces.strict_weights(port_df)"
    assert "_gate_wt" not in ast.unparse(assigns[0])
    # a failed read is the unread read, never a clear
    handler = next(n for n in ast.walk(_TREE) if isinstance(n, ast.Try)
                   and assigns[0] in n.body)
    assert "unread" in ast.unparse(handler.handlers[0])


def test_group_cap_cache_is_published_and_only_read_through_get_or_offline():
    assert 'st.session_state["_group_cap_cache"] = group_cap_surfaces.cache_entry(' in _APP
    for ln in _APP.splitlines():
        if "_group_cap_cache" not in ln:
            continue
        code = ln.strip()
        if code.startswith("#"):
            continue
        publish = code.startswith('st.session_state["_group_cap_cache"] = ')
        stamp = code.startswith("_stamp_coord([") and '"_group_cap_cache"' in code
        offline_read = "get_or_offline" in code
        assert publish or stamp or offline_read, ln     # never a bare .get / `in` on the key
        assert ".get(\"_group_cap_cache\"" not in code and "in st.session_state" not in code


def test_memo_signature_is_inside_synth_sig():
    i = _APP.index("_synth_sig = (")
    j = _APP.index("_synth_cache = st.session_state.get(\"_home_synth_cache\")", i)
    assert "group_cap_surfaces.memo_signature(_gc_read)" in _APP[i:j]


def test_synth_schema_version_is_bumped_and_the_chain_still_parses():
    m = re.search(r"_SYNTH_SCHEMA_VER = (\d+)  # bumped: .*?; was 72: ClusterWeightUncapped C4b: [^;]*; "
                  r"was 71: ClusterWeightUncapped C2a: ([^;]*); was 70: batch 1d: ", _APP)
    assert m and int(m.group(1)) >= 71   # 72 -> 73 by RiskOffRepeatsAfterLog C1
    assert "group_held_picks" in m.group(2) and "group_held_adds" in m.group(2)
    assert "group_held_other" in m.group(2)


def test_the_republisher_writes_and_stamps_the_cache_on_every_path():
    tree = _TREE
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
              and n.name == "_refresh_portfolio_cache_after_trade")
    seg = source_segment(_APP, fn)
    assert seg.count('st.session_state["_group_cap_cache"]') >= 3       # success, outage, except
    assert seg.count('"_group_cap_cache"') >= 5
    assert "group_cap_surfaces.cache_entry(" in seg
    assert "group_cap_surfaces.strict_weights(port_df)" in seg
    assert seg.count("_stamp_coord([") >= 3 and "_group_cap_cache" in seg


def test_the_cron_passes_group_read():
    # C3 (ClusterWeightUncapped): the cron's one build_daily_briefing call passes its own read
    # (was: "does not pass group_read until C3"); cron_runner.py calls none.
    tree = shared_tree(ROOT / "stock_analyzer/headless_alert_engine.py")
    calls = _calls(tree, "build_daily_briefing")
    assert calls
    for c in calls:
        assert "group_read" in {k.arg for k in c.keywords}
    assert not _calls(shared_tree(ROOT / "cron_runner.py"), "build_daily_briefing")


def test_render_sites_count_the_group_buckets_like_the_trend_buckets():
    assert '"group_held_pick_cards"' in _APP or "group_cap_surfaces" in _APP
    for needle in ("_grow_shown", "_held_out_groups", "_do_buckets"):
        i = _APP.index(needle)
        window = _APP[i:i + 4200]
        assert "group_held" in window or "group_cap_surfaces" in window, needle


# ═════════════════ 19. wording of every group string ════════════════════════════════════
def test_no_forbidden_word_in_any_group_string_or_block_title():
    r, _ = _firm_read()
    g = gcs.hold_overflow(gcs.apply_grow_safely(_grow(), r, _cands(), {"ANT": 50.0}), r, _cands())
    blocks = gcs.held_blocks(g)
    assert [b["title"].split(" (")[0] for b in blocks] == ["⛔ Correlated-group cap",
                                                          "⏸ No group decision"]
    texts = []
    for b in blocks:
        texts.append(b["title"])
        texts.extend(b["lines"])
    for key in ("group_held_picks", "group_held_adds", "group_held_other"):
        for it in g[key]:
            texts.extend([it["reason"], it["clears_when"]])
    assert len(texts) >= 6
    banned = tuple(w for w in FORBIDDEN if w not in ("sell", "trim", "**", "$"))
    for t in texts:
        low = t.lower().replace("**", "")
        for w in banned + ("heads-up",):
            assert w not in low, (w, t)


def test_held_blocks_lines_name_the_ticker_reason_and_when_it_clears():
    r, _ = _firm_read()
    g = gcs.apply_grow_safely(_grow(), r, _cands(), {})
    firm, nodec = gcs.held_blocks(g)
    assert firm["lines"]
    for line in firm["lines"]:
        assert line.startswith("**") and " — " in line and " Clears when " in line
        assert "$" not in line.replace("\\$", "")
    assert any("NOBUNDLE" in ln for ln in nodec["lines"])


def test_held_blocks_is_empty_for_a_grow_with_no_group_buckets():
    assert gcs.held_blocks({"new_picks": []}) == []
    assert gcs.held_blocks(None) == []
    assert gcs.held_blocks({"group_held_picks": "x"}) == []


def test_held_blocks_escapes_dollar_signs():
    g = {"group_held_picks": [{"ticker": "A", "check": "group", "reason": "costs $5 and $6.",
                               "clears_when": "x"}]}
    (b,) = gcs.held_blocks(g)
    assert "\\$5" in b["lines"][0] and "\\$6" in b["lines"][0]


def test_pick_hold_items_lists_picks_and_other_list_safely():
    assert gcs.pick_hold_items({"group_held_picks": [{"ticker": "A"}],
                                "group_held_other": [{"ticker": "B"}]}) == [
        {"ticker": "A"}, {"ticker": "B"}]
    assert gcs.pick_hold_items({"group_held_picks": None}) == []
    assert gcs.pick_hold_items(None) == []

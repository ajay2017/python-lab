"""A6 C6 (lead, failing first; spec c:/tmp/a6_handoff/a6_c6_spec.md, Opus planner 2026-12-24): 🥧 Portfolio
Overview states the calls that still stand after a trade. The drill-down's sell / add buttons go through
`stale_withhold.drill_sell` (a kept name-level sale on an untouched name keeps its button; everything else reads
No decision, never "the sell check couldn't run"); 📈 Opportunity Signals states a decision (`opp_reduce`), never
the "clean add signal" disclaimer; the ⚖️ Rebalancer withholds its whole add side off a current book
(`rebalance_add`, `build_rebalance_plan(add_withheld=)`, so no G-02 row is written from a pre-trade risk set)
and relays each row through `single_name_decision.decide_read`; 🧭 Sector Gaps gets the book leg.
Owner OQ1-OQ4 as recommended; golden rule (app decides, never informs)."""
import pathlib
import re

import pandas as pd
import pytest

from stock_analyzer import act_sell_cover, analysis_verdict_line as avl, decision_bucket
from stock_analyzer import gate_ledger
from stock_analyzer import rebalancer as reb
from stock_analyzer import single_name_decision as snd
from stock_analyzer import stale_withhold as sw
from tests.test_a6_c5_signals import _changed, _cur, _view
from tests.test_rebalancer import _drift_row
from tests.test_stale_withhold_c1b import _WATCH_BT, _act, _book, _breach, _rev  # noqa: F401

_DIGIT = re.compile(r"\d")
_FLOOR = "At least this sale; the rest of today's call on {t}: No decision. 🔄 Refresh from Home."
_OPP_CURRENT = "No add from this news: an add is 🏠 Home → Grow Today's call."
_TOTAL = 100_000.0


def _unread():
    return {"view": None, "why": "stale", "book": _book(sw.UNREAD, None, None), "partial": None}


def _offline():
    return {"view": None, "why": "offline", "book": _book(sw.OFFLINE, None, None), "partial": None}


_CUR_BOOK = _book(sw.CURRENT, frozenset(), frozenset())


# ── 1-6 drill_sell ───────────────────────────────────────────────────────────

def test_drill_sell_current_is_head():
    v = _view(_act("deterioration_exit", "AAA"))
    out = sw.drill_sell(_cur(v), "aaa", held_shares=7)
    assert out["cover"] == act_sell_cover.view_sell_cover(v)
    assert out["act_sold"] is True and out["held_shares"] == 7
    assert (out["sell_text"], out["add_text"], out["rider"], out["refresh"]) == (None, None, None, False)
    assert sw.drill_sell(_cur(v), "ZZZ", held_shares=7)["act_sold"] is False
    for bad in (_cur(None, why="offline"), _cur({"state": "offline"})):
        o = sw.drill_sell(bad, "AAA", held_shares=7)
        assert o["cover"] is None and o["act_sold"] is None


def test_drill_sell_unread_names_home():
    out = sw.drill_sell(_unread(), "aaa", held_shares=7)
    assert out["cover"] is None and out["act_sold"] is None and out["held_shares"] == 7
    assert out["sell_text"] == sw.text("unread", ticker="AAA")
    assert out["add_text"] == sw.text("unread", noun="add")
    assert out["refresh"] is True and out["rider"] is None


@pytest.mark.parametrize("read", [_offline(), None, "garbage", {"book": {"state": "?"}}])
def test_drill_sell_offline_keeps_head_captions(read):
    out = sw.drill_sell(read, "AAA", held_shares=7)
    assert out["cover"] is None and out["act_sold"] is None
    assert out["sell_text"] is None and out["add_text"] is None
    assert out["rider"] is None and out["refresh"] is False


def test_drill_sell_changed_kept_exit():
    out = sw.drill_sell(_changed(), "AAA", held_shares=7)
    assert out["cover"] == {"AAA": {"exit": True, "shares": None}}
    assert out["act_sold"] is True and out["held_shares"] == 7
    assert out["sell_text"] is None and out["add_text"] is None
    touched = sw.drill_sell(_changed(), "BBB", held_shares=7)
    assert touched["act_sold"] is True and touched["held_shares"] is None


def test_drill_sell_changed_floor():
    out = sw.drill_sell(_changed(), "EEE", held_shares=100)
    assert out["act_sold"] is True
    assert act_sell_cover.cover_for(out["cover"], "EEE")["shares"] == 2
    assert out["rider"] == _FLOOR.format(t="EEE")
    assert not _DIGIT.search(out["rider"])
    assert out["refresh"] is True


@pytest.mark.parametrize("t", ["AAA", "BBB", "CCC", "DDD", "EEE", "ZZZ", "SSS"])
def test_drill_sell_changed_never_doesnt_sell(t):
    read = _changed(sold=frozenset({"SSS"}), touched=frozenset({"BBB", "SSS"}))
    out = sw.drill_sell(read, t, held_shares=5)
    assert out["act_sold"] in (True, None)
    if isinstance(out["cover"], dict):
        assert act_sell_cover.cover_for(out["cover"], t) is not None
    else:
        assert out["sell_text"] and out["add_text"] == sw.text("changed", noun="add")
        assert out["refresh"] is True and out["held_shares"] is None
    if t == "SSS":
        assert "sold since" in out["sell_text"]
    for k in ("sell_text", "add_text", "rider"):
        assert out[k] is None or not _DIGIT.search(out[k])


def test_drill_sell_never_raises(monkeypatch):
    monkeypatch.setattr(sw, "relay_input", lambda *a, **k: 1 / 0)
    out = sw.drill_sell(_changed(), "AAA", held_shares=5)
    assert out["cover"] is None and out["act_sold"] is None and out["held_shares"] is None


# ── 7-8 the button helpers' unread_text ──────────────────────────────────────

def test_sell_button_unread_text():
    t = "No decision on AAA: x."
    assert avl.sell_button("AAA", None, unread_text=t)["caption"] == t
    assert avl.sell_button("AAA", None, breached=True, unread_text=t)["caption"] == \
        "Log the sale from 📒 Trade Journal."
    assert avl.sell_button("AAA", None, unread_text=None) == avl.sell_button("AAA", None)
    assert avl.sell_button("AAA", None, unread_text="") == avl.sell_button("AAA", None)
    cov = {"AAA": {"exit": True, "shares": None}}
    assert avl.sell_button("AAA", cov, held_shares=4, unread_text=t) == \
        avl.sell_button("AAA", cov, held_shares=4)


def test_add_button_unread_text_order():
    t = "No add decision: x."
    add = {"state": "add", "item": {"sizing": {"shares": 3}}}
    assert avl.add_button("AAA", add, None, breached=True, unread_text=t) == \
        avl.add_button("AAA", add, None, breached=True)
    assert avl.add_button("AAA", add, True, unread_text=t) == avl.add_button("AAA", add, True)
    assert avl.add_button("AAA", add, None, unread_text=t) == \
        {"show": False, "shares": None, "caption": t}
    assert avl.add_button("AAA", add, None, unread_text=None) == avl.add_button("AAA", add, None)
    for tk in ("AAA", "CCC", "DDD", "EEE", "ZZZ"):
        ds = sw.drill_sell(_changed(), tk, held_shares=5)
        assert avl.add_button(tk, add, ds["act_sold"], unread_text=ds["add_text"])["show"] is False


# ── 9 opp_reduce ─────────────────────────────────────────────────────────────

_RC = {"aaa": _act("deterioration_exit", "AAA"), "BBB": _breach("BBB"), "CCC": _act("risk", "CCC")}


def test_opp_reduce_states():
    cur = sw.opp_reduce(_RC, _CUR_BOOK)
    assert cur == {"tickers": {"AAA", "BBB", "CCC"}, "line": _OPP_CURRENT, "info": False,
                   "refresh": False}
    ch = sw.opp_reduce(_RC, _book())                      # BBB touched, CCC book-level
    assert ch["tickers"] == {"AAA"}
    assert ch["line"] == sw.text("changed", noun="add") and ch["info"] is True and ch["refresh"] is True
    un = sw.opp_reduce(_RC, _book(sw.UNREAD, None, None))
    assert un == {"tickers": set(), "line": sw.text("unread", noun="add"), "info": True, "refresh": True}
    off = {"tickers": set(), "line": sw.text("offline", noun="add"), "info": True, "refresh": False}
    assert sw.opp_reduce(_RC, _book(sw.OFFLINE, None, None)) == off
    assert sw.opp_reduce(None, _CUR_BOOK) == off
    assert sw.opp_reduce(_RC, None) == off
    assert sw.opp_reduce({}, _CUR_BOOK)["tickers"] == set()
    for book in (_CUR_BOOK, _book(), _book(sw.UNREAD, None, None), None):
        o = sw.opp_reduce(_RC, book)
        assert (o["info"] is False) == (book is _CUR_BOOK)


# ── 10 rebalance_add ─────────────────────────────────────────────────────────

def test_rebalance_add_states():
    v = _view(_act("deterioration_exit", "AAA"), _breach("DDD", bt=_WATCH_BT))
    cur = sw.rebalance_add(_cur(v), risk_recs=[])
    assert cur["add_withheld"] is None and cur["refresh"] is False
    assert cur["reduce_call_set"] == set(act_sell_cover.view_sell_cover(v))
    assert "DDD" not in cur["reduce_call_set"]            # a watch-the-close breach sells nothing today
    assert cur["risk_caption"] is False
    assert sw.rebalance_add(_cur(v), risk_recs=None)["risk_caption"] is True
    off = {"add_withheld": sw.text("offline", noun="add"), "reduce_call_set": set(),
           "refresh": False, "risk_caption": False}
    for bad in (_cur(None, why="offline"), _offline(), None, "x"):
        assert sw.rebalance_add(bad, risk_recs=None) == off
    assert sw.rebalance_add(_changed(), risk_recs=None) == {
        "add_withheld": sw.text("changed", noun="add"), "reduce_call_set": set(),
        "refresh": True, "risk_caption": False}
    assert sw.rebalance_add(_unread(), risk_recs=None) == {
        "add_withheld": sw.text("unread", noun="add"), "reduce_call_set": set(),
        "refresh": True, "risk_caption": False}


# ── 11-12 single_name_decision.decide_read ───────────────────────────────────

def _head_decide(t, w, s, read, ed):
    v = read.get("view") if isinstance(read, dict) else None
    return snd.decide(t, w, s, act_sell_cover.view_sell_cover(v), earnings_days=ed, n_positions=10,
                      conditional=act_sell_cover.conditional_trim_tickers(v),
                      unread=isinstance(read, dict) and read.get("why") == "stale",
                      surface="rebalancer")


_READS = [_cur(_view(_act("deterioration_exit", "AAA"))),
          _cur(_view(_act("deterioration_trim", "AAA", trim_shares=3))), _cur(_view()),
          _unread(), _offline(), None]


@pytest.mark.parametrize("read", _READS)
@pytest.mark.parametrize("w", [5.0, 16.0, 19.0, 40.0])
@pytest.mark.parametrize("ed", [0, 3, None])
def test_decide_read_head_identical(read, w, ed):
    got = snd.decide_read("aaa", w, 100, read, earnings_days=ed, n_positions=10, surface="rebalancer")
    assert got == _head_decide("AAA", w, 100, read, ed)


@pytest.mark.parametrize("t", ["AAA", "BBB", "CCC", "DDD", "EEE", "ZZZ"])
@pytest.mark.parametrize("w", [5.0, 16.0, 19.0, 40.0])
@pytest.mark.parametrize("ed", [0, 3, None])
def test_decide_read_changed_never_states_none(t, w, ed):
    d = snd.decide_read(t, w, 100, _changed(), earnings_days=ed, n_positions=10, surface="rebalancer")
    assert d["state"] in (snd.STATE_ACT_SELLS, snd.STATE_UNREAD)
    assert d["hold_line"] is None
    if d["state"] == snd.STATE_ACT_SELLS:
        assert d["reason"] == "exit"
    else:
        assert d["refresh"] is True and d["reason"] == "changed"
    if t == "EEE":                                         # a kept partial sale is book-scope here
        assert d["state"] == snd.STATE_UNREAD


def test_decide_read_imports_stale_withhold_at_top():
    assert snd.stale_withhold is sw


# ── 13-15 build_rebalance_plan(act_read=, add_withheld=) ─────────────────────

def _port(*rows):
    return pd.DataFrame([{"Ticker": t, "Weight (%)": w, "Shares": s, "Shares Exact": s}
                         for t, w, s in rows])


_ROWS = [_drift_row("AAA", "OVERWEIGHT", 8.0, 8_000.0, current=18.0, target=10.0),
         _drift_row("CCC", "OK", 0.5, 500.0, current=10.5, target=10.0),
         _drift_row("UUU", "UNDERWEIGHT", -6.0, -6_000.0, current=4.0, target=10.0, score=80.0,
                    signal="Buy"),
         _drift_row("VVV", "UNDERWEIGHT", -6.0, -6_000.0, current=4.0, target=10.0),
         _drift_row("WWW", "UNDERWEIGHT", -6.0, -6_000.0, current=4.0, target=10.0),
         _drift_row("XXX", "UNDERWEIGHT", -6.0, -6_000.0, current=4.0, target=10.0)]
_PORT = _port(("AAA", 18.0, 180), ("CCC", 10.5, 105), ("UUU", 4.0, 40), ("VVV", 4.0, 40),
              ("WWW", 4.0, 40), ("XXX", 4.0, 40))


def _plan(**kw):
    return reb.build_rebalance_plan(pd.DataFrame(_ROWS), _TOTAL, port_df=_PORT, **kw)


@pytest.mark.parametrize("read", _READS)
def test_plan_act_read_head_identical(read):
    v = read.get("view") if isinstance(read, dict) else None
    legacy = _plan(act_sell_cover=act_sell_cover.view_sell_cover(v),
                   conditional=act_sell_cover.conditional_trim_tickers(v),
                   act_unread=isinstance(read, dict) and read.get("why") == "stale")
    assert _plan(act_read=read) == legacy


def test_plan_changed_kept_exit_under_target_relays():
    rows = [_drift_row("AAA", "UNDERWEIGHT", -6.0, -6_000.0, current=4.0, target=10.0)]
    plan = reb.build_rebalance_plan(pd.DataFrame(rows), _TOTAL, port_df=_port(("AAA", 4.0, 40)),
                                    act_read=_changed())
    (row,) = plan["overweight"]
    assert row["ticker"] == "AAA" and row["decision"]["state"] == snd.STATE_ACT_SELLS
    assert plan["adds"] == []


def test_add_withheld_routes_every_underweight_row():
    txt = sw.text("changed", noun="add")
    kw = dict(reduce_call_set={"VVV"}, risk_trim_set={"WWW"},
              add_verdicts={"XXX": {"state": "paused", "reason": "r", "gate_id": "G-24"},
                            "UUU": {"state": "add", "item": {}}},
              news_flags={"UUU": {"level": "warning", "headline": "h", "compound": -0.4}})
    plan = _plan(act_read=_changed(), add_withheld=txt, **kw)
    assert plan["reduce_blocked_adds"] == [] and plan["risk_blocked_adds"] == []
    assert plan["grow_paused_adds"] == []
    assert {a["ticker"] for a in plan["adds"]} == {"UUU", "VVV", "WWW", "XXX"}
    for a in plan["adds"]:
        assert a["grow_call"] == "withheld" and a["grow_call_text"] == txt
        assert txt in a["action_detail"] and "Grow Today is calling an add" not in a["action_detail"]
    assert [a for a in plan["adds"] if a["ticker"] == "UUU"][0]["news_warning"] is not None
    assert gate_ledger.build_rebalance_suppression_rows(
        plan["risk_blocked_adds"], rec_date="2026-12-24", source="app") == []
    for none_like in (None, ""):
        assert _plan(add_withheld=none_like, act_sell_cover={}, **kw) == _plan(act_sell_cover={}, **kw)


# ── 16 narrowing the reduce set to cover keys unblocks no add ─────────────────

def test_raw_only_reduce_names_stay_add_paused_through_grow():
    act = [_breach("A1"), _breach("A2", bt=_WATCH_BT), _act("sell_signal", "A3"), _act("risk", "A4"),
           _act("deterioration_exit", "A5"), _act("deterioration_trim", "A6", trim_shares=1),
           _act("risk_off_derisk", "A7"), _act("sell_signal_exit", "A8")]
    review = [_rev("TRIM_AND_TIGHTEN", "R1"), _rev("TRIM_TO_TARGET", "R2"), _rev("PROTECTIVE_TRIM", "R3")]
    keys = set(decision_bucket.reduce_call_items(act, review))
    assert keys, "the fixture must produce reduce calls"
    blocked = set(decision_bucket.add_blocking_cards(act, review))
    assert keys <= blocked, keys - blocked
    held = decision_bucket.add_blocking_cards([], [], held={"H1"}, trim_held={"H2"}, sold_today={"H3"})
    assert {"H1", "H2", "H3"} <= set(held)
    db_src = (pathlib.Path(__file__).resolve().parents[1] / "stock_analyzer" / "daily_briefing.py"
              ).read_text(encoding="utf-8")
    assert "act_today, review_list, sold_today, held=risk_off_held, trim_held=trim_held)" in db_src


# ── 17 app.py wiring ─────────────────────────────────────────────────────────

def _src():
    return (pathlib.Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")


def _seg(src, start, end):
    i = src.index(start)
    return src[i:src.index(end, i)]


def test_drill_down_wiring():
    src = _src()
    seg = _seg(src, "# ── Trade actions ──", "with _trc2:")
    assert "_ps_read = _verified_act_today_read()" in seg
    assert "_ps_ds = stale_withhold.drill_sell(_ps_read, sel, held_shares=_ps_shares)" in seg
    assert 'unread_text=_ps_ds["sell_text"]' in seg and 'unread_text=_ps_ds["add_text"]' in seg
    assert 'held_shares=_ps_ds["held_shares"]' in seg
    assert '_ps_ds["act_sold"]' in seg
    assert "_verified_act_today_sell_cover()" not in seg
    assert '_render_stale_refresh("pa_drill")' in seg


def test_opportunity_wiring():
    src = _src()
    seg = _seg(src, "# ── News Intelligence ──", "#### 📈 Opportunity Signals")
    assert "_opp = stale_withhold.opp_reduce(_opp_raw, _pa_book)" in seg
    assert '_opp_reduce_tickers = _opp["tickers"]' in seg
    assert '.get("_reduce_calls") or {}' not in seg
    for gone in ("clean add signal", "may support adding"):
        assert gone not in src, gone
    page = _seg(src, "# ── News Intelligence ──", "### ⚖️ Rebalancing Advisor")
    assert "Reduce/Exit cross-check unavailable this session" not in page   # 📈 Analysis keeps its own (C7)
    assert '(st.info if _opp["info"] else st.caption)(_opp["line"])' in src
    assert '_render_stale_refresh("pa_opps")' in src


def test_rebalancer_wiring():
    src = _src()
    seg = _seg(src, "### ⚖️ Rebalancing Advisor", "# ── Sentiment Velocity")
    assert "Reduce/Exit cross-check unavailable" not in seg
    assert '.get("_reduce_calls") or {}' not in seg
    assert seg.count("_rb_read = _verified_act_today_read()") == 1
    i_read = seg.index("_rb_read = _verified_act_today_read()")
    i_add = seg.index("_rb_add = stale_withhold.rebalance_add(_rb_read, risk_recs=_risk_advisor_recs_raw)")
    assert i_read < i_add
    assert 'if _rb_add["risk_caption"]:' in seg
    assert '_rb_reduce_set = _rb_add["reduce_call_set"]' in seg
    for kw in ("act_read=_rb_read", 'add_withheld=_rb_add["add_withheld"]', "port_df=port_df",
               "earnings_days=_rb_earn_days"):
        assert kw in seg, kw
    for gone in ("act_sell_cover=_rb_sells", "act_unread=_rb_unread", "conditional=_rb_cond"):
        assert gone not in seg, gone
    assert '_rb_plan.get("risk_blocked_adds")' in seg
    assert '_render_stale_refresh("rb_add")' in seg


def test_sector_gaps_book_leg_before_the_cache_check():
    src = _src()
    i_book = src.index('_pa_book = _current_book_state(_get_or_offline(st.session_state, "_home_synth_cache"))')
    i_leg = src.index('"_div_recs_cache"), noun="diversification")', i_book)
    i_chk = src.index('_coord_cache_state("_div_recs_cache")', i_book)
    assert i_book < i_leg < i_chk
    assert '_render_stale_refresh("pa_div")' in src

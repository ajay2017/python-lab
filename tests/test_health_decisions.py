"""HealthOtherDimensionCopy C1 (docs/plans/health-decision-lines.md, owner 2026-12-25):
`health_decisions` words the app's DECISION on each 🏆 Health improvement line.

State plus key phrases; the sentences this module owns are pinned. The group-cap line and the
`sector_no_trim` text other lanes re-word are never pinned verbatim: the line is compared with
`cluster_watch.group_line(...)`'s own output.
"""
from __future__ import annotations

import itertools
import re
from datetime import date

import pandas as pd
import pytest

from stock_analyzer import (
    act_name_collapse,
    act_sell_cover,
    cluster_watch,
    corr_add_unread,
    group_cap_surfaces,
    sector_cap_cover as scc,
    sell_signal_trim,
    stale_withhold as sw,
    tuneup_decision,
)
from stock_analyzer import health_decisions as hd
from stock_analyzer import portfolio, portfolio_health as ph
from stock_analyzer import risk_card_decision as rcd
from stock_analyzer.budget_view import HOME_NOT_LOADED_WHY
from stock_analyzer.constants import (
    ADD_WINNER_MIN_GAP_PCT,
    COMPOSITE_BUY,
    COMPOSITE_BUY_FLAT_DAY,
    COMPOSITE_HOLD,
    DIVERSIFY_ADD_SKIP_PCT,
)
from tests.conftest import make_port_df
from tests.test_held_sell_relay import _changed, _cur, _cur_no_view, _outs, _unread
from tests.test_brief_consolidation_c1b import _flag, _legacy_flag
from tests.test_stale_withhold_c1b import _WATCH_BT, _act, _breach

pytestmark = pytest.mark.fast

TODAY = date(2026, 12, 25)
EPOCH = 4
_BANNED = ("exit advisor", "review the", "consider", "avoid adding", "favour", "prioritise")


def _df(rows):
    return make_port_df(rows)


def _row(t, score, signal="Hold", **kw):
    return dict(ticker=t, score=score, signal=signal, **kw)


def _text(d):
    assert set(d) == {"text", "refresh"}
    assert isinstance(d["text"], str) and d["text"].strip()
    assert d["refresh"] in (True, False)
    return d["text"]


def _no_banned(text):
    low = text.lower()
    assert not [p for p in _BANNED if p in low], text


# ═════════════════ 1. beta_line ════════════════════════════════════════════════════════════
_VIEW = {"state": "ok", "active": [], "resolved": [], "collapsed": []}
_HIGH = {"type": "beta", "priority": "HIGH", "title": "Beta Above Ceiling",
         "root_tickers": [{"ticker": "MU"}, {"ticker": "AVGO"}],
         "beta_levers": {"trim": {"ticker": "SPCX"}}}
_MED = {**_HIGH, "priority": "MEDIUM"}


def _dec(view=_VIEW, **kw):
    kw.setdefault("risk_off_done", [])
    kw.setdefault("risk_off_held", [])
    return tuneup_decision.decide(view, **kw)


@pytest.mark.parametrize("rec", [_HIGH, _MED], ids=["high", "medium"])
@pytest.mark.parametrize("make_dec", [
    lambda: _dec(),
    lambda: _dec({"state": "ok", "collapsed": [],
                  "active": [{"kind": act_name_collapse.RISK_OFF_KIND, "ticker": "MU"}]}),
    lambda: _dec(risk_off_done=["MU"]),
    lambda: _dec(risk_off_held=["MU"]),
    lambda: _dec({"state": "ok", "collapsed": [],
                  "active": [{"kind": "deterioration_exit", "ticker": "SPCX", "priority": "high"}]},
                 subject="SPCX"),
    lambda: _dec(risk_off_unchecked={"x": 1}),
], ids=["no_trim", "risk_off_act", "risk_off_done", "risk_off_held", "act_sells_subject",
        "unchecked_risk_off"])
def test_f1_relays_what_risk_analysis_states_with_the_hold_line(rec, make_dec):
    dec = make_dec()
    line = hd.beta_line([rec], dec)
    view = tuneup_decision.beta_card_view(rec, dec)
    want = view["decision"] + (" " + view["hold_line"] if view["hold_line"] else "")
    assert line == {"text": want, "refresh": False}
    # parity with the Risk Analysis banner, which prints the same words for this rec
    banner = rcd.banner_view([rec], {}, beta_view=view,
                             port_risk={"beta": 1.5, "ann_volatility": 1, "sharpe": 1,
                                        "max_drawdown": -1, "var_95_pct": 1, "cvar_95_pct": 1})
    assert line["text"] in banner["text"]
    if dec["state"] != "unchecked" or dec["reason"] == "risk_off_check":
        assert "Adds held: 📈 Grow Today adds nothing to MU, AVGO and SPCX" in line["text"]


def test_f1_never_carries_the_margin_call_line():
    d = hd.beta_line([_HIGH], _dec())
    assert "margin call" not in d["text"].lower() and "Net capital" not in d["text"]


def test_f1_unread_is_the_stale_text_alone_with_refresh():
    dec = _dec(unread="changed")
    d = hd.beta_line([_HIGH], dec)
    assert d == {"text": sw.text("changed", noun="beta"), "refresh": True}
    assert "Adds held" not in d["text"]


def test_f2_ok_beta_is_ok_caption_verbatim():
    ok = {"type": "ok_beta", "priority": "OK"}
    for dec in (_dec(), _dec(unread="unread"), _dec(risk_off_unchecked={"x": 1})):
        d = hd.beta_line([{"type": "sharpe"}, ok], dec)
        assert d["text"] == rcd.ok_caption(ok, beta_decision=dec)
        assert d["refresh"] is (dec["state"] == tuneup_decision.STATE_UNREAD)


def test_f3_f4_never_claim_no_adds_are_held_and_state_the_cause():
    dec = _dec()
    f3 = hd.beta_line([{"type": "sharpe", "priority": "HIGH"}], dec)
    assert f3["text"] == dec["text"] + hd.BETA_F3_TAIL and f3["refresh"] is False
    f4 = hd.beta_line(None, dec)
    assert f4["text"] == dec["text"] + hd.BETA_F4_TAIL
    for t in (f3["text"], f4["text"]):
        assert "no beta add decision here" in t
        assert "no adds" not in t.lower() and "holds no adds" not in t.lower()


def test_f3_f4_unread_decision_stands_alone():
    dec = _dec(unread="unread")
    for recs in ([], None):
        d = hd.beta_line(recs, dec)
        assert d == {"text": sw.text("unread", noun="beta"), "refresh": True}


@pytest.mark.parametrize("recs", [None, [], [None, 5, "x", {}], "junk", 7,
                                  [{"type": "beta", "priority": "HIGH"}], [{"type": "ok_beta"}]])
@pytest.mark.parametrize("dec", [None, {}, "x", {"text": 5}, {"text": " "},
                                 {"state": "bogus", "text": "t"}])
def test_beta_line_junk_never_raises(recs, dec):
    assert _text(hd.beta_line(recs, dec))


# ═════════════════ 2. correlation_line ════════════════════════════════════════════════════
def _group_ok(top_lo=None):
    if top_lo is None:
        return {"state": "ok", "components": [], "groups": [], "unmeasured": [],
                "cap": 35.0, "need": 20}
    return {"state": "ok", "components": [{"tickers": ["AAA", "BBB"], "lo": top_lo}],
            "groups": [0], "unmeasured": [], "cap": 35.0, "need": 20}


def _view(cm, pm, left_out=(), *, epoch=EPOCH):
    cov = {"left_out": list(left_out)}
    e = cluster_watch.add_blocks_cache_entry(cm, pm, day=TODAY, epoch=epoch, corr_coverage=cov)
    return cluster_watch.add_blocks_from_cache(e, TODAY, epoch)


def _ent(sample="trusted"):
    return {"sample": sample, "partners": [("ZZZ", 0.9)]}


@pytest.mark.parametrize("read", [_group_ok(), _group_ok(20.0), _group_ok(40.0)],
                         ids=["no_group", "under_cap", "at_cap"])
def test_group_part_starts_with_group_lines_own_output(read):
    line = hd.correlation_line(read, _view({}, {}), None, TODAY)
    assert line["refresh"] is False
    assert line["text"].startswith(cluster_watch.group_line(read, None, TODAY) + " ")


def test_group_line_is_the_published_text_not_a_second_voice():
    read = _group_ok(40.0)
    t = hd.correlation_line(read, _view({}, {}), None, TODAY)["text"]
    assert cluster_watch.group_line(read, None, TODAY) in t


def test_p1_unread_group_and_pause_use_home_not_loaded_why_without_the_waits_tail():
    read = group_cap_surfaces.read_from_cache(None, TODAY, EPOCH)
    view = cluster_watch.add_blocks_from_cache(None, TODAY, EPOCH)
    t = hd.correlation_line(read, view, None, TODAY)["text"]
    assert t == (f"No group-cap decision here: {HOME_NOT_LOADED_WHY}. "
                 f"No correlation add-pause decision today: {HOME_NOT_LOADED_WHY}.")
    assert "Every buy and add waits" not in t


def test_p1_old_epoch_or_other_day_cache_is_unread():
    e = cluster_watch.add_blocks_cache_entry({}, {}, day=TODAY, epoch=EPOCH, corr_coverage={})
    for today, epoch in ((TODAY, EPOCH + 1), (date(2026, 12, 26), EPOCH), (TODAY, None)):
        view = cluster_watch.add_blocks_from_cache(e, today, epoch)
        assert view["state"] == "unread"
        t = hd.correlation_line(_group_ok(), view, None, today)["text"]
        assert t.endswith(f"No correlation add-pause decision today: {HOME_NOT_LOADED_WHY}.")


def test_p2_either_map_none_holds_every_add():
    for cm, pm in ((None, {}), ({}, None), (None, None), ({"AAA": _ent()}, None)):
        t = hd.correlation_line(_group_ok(), _view(cm, pm), None, TODAY)["text"]
        assert t.endswith(hd.PAUSE_P2_TEXT), t
        assert hd.PAUSE_P2_TEXT == "📈 Grow Today holds every add until the correlation check can run."


def test_p2_rests_on_the_decision_home_passes_the_wiring_flag_to():
    assert corr_add_unread.decide(None, {}, True) is not None
    assert corr_add_unread.decide({}, None, True) is not None
    assert corr_add_unread.decide({}, {}, True) is None


def test_p3_both_maps_clean_and_nothing_left_out_is_no_add_paused():
    t = hd.correlation_line(_group_ok(), _view({}, {}), None, TODAY)["text"]
    assert t.endswith(" No add is paused for correlation today.")


def test_p3_a_left_out_young_holding_with_both_maps_clean_is_named_held():
    lo = [{"ticker": "newco", "reason": "short_history", "n_returns": 5}]
    t = hd.correlation_line(_group_ok(), _view({}, {}, lo), None, TODAY)["text"]
    assert t.endswith("📈 Grow Today holds adds on NEWCO until its correlation with your other "
                      "holdings can be measured; no other add is paused for correlation today.")
    two = [{"ticker": "BBB"}, {"ticker": "AAA", "reason": "no_prices"}]
    t2 = hd.correlation_line(_group_ok(), _view({}, {}, two), None, TODAY)["text"]
    assert "holds adds on AAA and BBB until their correlation" in t2


def test_left_out_with_an_unreadable_count_is_still_held():
    lo = [{"ticker": "NEWCO", "reason": "short_history", "n_returns": None}]
    assert "NEWCO" in hd.correlation_line(_group_ok(), _view({}, {}, lo), None, TODAY)["text"]


def test_p4_names_every_entry_deduped_sorted_thin_included_plus_left_out():
    cm = {"ccc": _ent(), "AAA": _ent()}
    pm = {"AAA": _ent("thin"), "BBB": _ent("thin")}
    t = hd.correlation_line(_group_ok(), _view(cm, pm, [{"ticker": "ddd"}, {"ticker": "AAA"}]),
                            None, TODAY)["text"]
    assert t.endswith("📈 Grow Today pauses adds on AAA, BBB, CCC and DDD for correlation today.")


@pytest.mark.parametrize("view", [
    None, 5, "x", {}, {"state": "weird"}, {"state": "ok"},
    {"state": "ok", "cluster": "x", "pair": {}, "left_out": []},
    {"state": "ok", "cluster": {"AAA": "notadict"}, "pair": {}, "left_out": []},
    {"state": "ok", "cluster": {}, "pair": {}},                     # an old-shape entry: left_out unknown
    {"state": "ok", "cluster": {}, "pair": {}, "left_out": "x"},
])
def test_p5_malformed_or_unknown_is_didnt_complete_never_none_paused(view):
    t = hd.correlation_line(_group_ok(), view, None, TODAY)["text"]
    assert t.endswith(hd.PAUSE_P5_TEXT), t
    assert "No add is paused" not in t


def test_old_shape_cache_with_entries_states_them_without_a_no_other_claim():
    view = {"state": "ok", "cluster": {"AAA": _ent()}, "pair": {"bbb": _ent("thin")}}   # no left_out
    t = hd.correlation_line(_group_ok(), view, None, TODAY)["text"]
    assert t.endswith("📈 Grow Today pauses adds on AAA and BBB for correlation today.")
    assert "no other" not in t and "No add is paused" not in t


def test_group_read_home_could_not_run_is_relayed_verbatim_but_a_stale_cache_is_not():
    own = {"state": "unread", "reason": "the correlation matrix couldn't be built"}
    t = hd.correlation_line(own, _view({}, {}), None, TODAY)["text"]
    assert t.startswith(cluster_watch.group_line(own, None, TODAY) + " ")
    assert "Every buy and add waits" in t          # Home's own unread read: Grow Today holds them
    stale = group_cap_surfaces.read_from_cache(None, TODAY, EPOCH)
    t2 = hd.correlation_line(stale, _view({}, {}), None, TODAY)["text"]
    assert t2.startswith("No group-cap decision here:") and "Every buy and add waits" not in t2
    blank = {"state": "unread"}
    assert hd.correlation_line(blank, _view({}, {}), None, TODAY)["text"].startswith(
        "No group-cap decision here: the group check didn't complete.")


def test_old_shape_cache_has_no_left_out_key_and_reads_as_unknown():
    old = {"day": TODAY.isoformat(), "epoch": EPOCH, "cluster": {}, "pair": {}}
    v = cluster_watch.add_blocks_from_cache(old, TODAY, EPOCH)
    assert v == {"state": "ok", "cluster": {}, "pair": {}}
    assert hd.correlation_line(_group_ok(), v, None, TODAY)["text"].endswith(hd.PAUSE_P5_TEXT)


def test_cache_entry_carries_the_raw_left_out_list_checked_like_the_maps():
    lo = [{"ticker": "NEWCO", "reason": "short_history", "n_returns": None}, "junk", {"x": 1}]
    e = cluster_watch.add_blocks_cache_entry({}, {}, day=TODAY, epoch=EPOCH,
                                             corr_coverage={"left_out": lo})
    assert e["left_out"] == [{"ticker": "NEWCO", "reason": "short_history", "n_returns": None}]
    assert e["left_out"][0] is not lo[0]
    assert cluster_watch.add_blocks_from_cache(e, TODAY, EPOCH)["left_out"] == e["left_out"]
    assert cluster_watch.add_blocks_from_cache(e, TODAY, EPOCH + 1)["state"] == "unread"
    assert "left_out" not in cluster_watch.add_blocks_from_cache(e, TODAY, EPOCH + 1)
    for cov in (None, {}, 5, {"left_out": None}):
        assert cluster_watch.add_blocks_cache_entry({}, {}, day=TODAY, epoch=1,
                                                    corr_coverage=cov)["left_out"] == []
    # not given at all: the key is absent (unknown), and the old shape is unchanged
    bare = cluster_watch.add_blocks_cache_entry({}, {}, day=TODAY, epoch=1)
    assert "left_out" not in bare


@pytest.mark.parametrize("read", [None, 5, "x", {}, {"state": "ok"}, {"state": "unread"},
                                  {"state": "unread", "reason": 7}, _group_ok(float("nan"))])
@pytest.mark.parametrize("view", [None, {"state": "ok"}, _view({}, {})])
def test_correlation_junk_never_raises(read, view):
    d = hd.correlation_line(read, view, "junk", object())
    assert _text(d)


# ═════════════════ 3. score_line ══════════════════════════════════════════════════════════
def _frame(*rows):
    return _df(list(rows))


def _line(df, read):
    d = hd.score_line(df, read)
    _text(d)
    _no_banned(d["text"])
    return d


ADD_SENT = lambda under, uns=None: (  # noqa: E731
    f"📈 Grow Today adds nothing to {under}" + (f" or to {uns} (no score)" if uns else "")
    + f": it adds only to a holding scored {COMPOSITE_BUY} or higher.")


def test_boundary_score_at_composite_buy_is_not_listed_just_below_is_nan_is_unscored():
    df = _frame(_row("AT", COMPOSITE_BUY), _row("BELOW", COMPOSITE_BUY - 0.01),
                _row("NAN", float("nan")), _row("HI", 90.0))
    assert ph.below_buy_lists(df) == (["BELOW"], ["NAN"])
    d = _line(df, _cur())
    assert ADD_SENT("BELOW", "NAN") in d["text"]
    assert "AT" not in re.findall(r"\b[A-Z]{2,}\b", d["text"].replace("NAN", ""))


def test_below_buy_lists_orders_lowest_first_dedupes_and_reads_junk_as_none():
    df = _frame(_row("ccc", 60.0), _row("aaa", 40.0), _row("AAA", 10.0), _row("bbb", 60.0))
    assert ph.below_buy_lists(df) == (["AAA", "BBB", "CCC"], [])
    for bad in (None, pd.DataFrame(), pd.DataFrame({"Ticker": ["A"]}), pd.DataFrame({"Score": [1]}),
                5, "x"):
        assert ph.below_buy_lists(bad) is None


def test_the_sub_score_and_the_lists_share_one_buy_comparison():
    df = _frame(_row("A", COMPOSITE_BUY, weight=60.0), _row("B", COMPOSITE_BUY - 0.01, weight=40.0))
    r = ph._signal_integrity_score(df)
    assert r["score"] == 60.0
    assert r["detail"]["below_buy"] == ["B"] and r["detail"]["unscored"] == []
    assert ph.below_buy_lists(df)[0] == r["detail"]["below_buy"]


def test_s0_lists_unreadable():
    d = _line(pd.DataFrame({"Ticker": ["A"]}), _cur())
    assert d == {"text": hd.SCORE_S0_TEXT, "refresh": False}
    assert hd.SCORE_S0_TEXT == "No score decision here: your holdings' scores couldn't be read."


def test_s1_only_when_nothing_below_nothing_unscored_and_the_book_current():
    df = _frame(_row("A", COMPOSITE_BUY), _row("B", 90.0))
    s1 = (f"No sale for score today: every holding scores {COMPOSITE_BUY} or higher, the score "
          "📈 Grow Today's adds need.")
    assert _line(df, _cur()) == {"text": s1, "refresh": False}
    uns = _frame(_row("A", COMPOSITE_BUY), _row("N", float("nan")))
    t = _line(uns, _cur())["text"]
    assert s1 not in t and "every holding scores" not in t
    assert ("📈 Grow Today adds nothing to N (no score): it adds only to a holding scored "
            f"{COMPOSITE_BUY} or higher.") in t
    chg = _line(df, _changed())
    assert s1 not in chg["text"] and chg["refresh"] is True


def test_changed_and_unread_books_are_the_stale_text_alone_with_refresh():
    df = _frame(_row("LOW", 40.0), _row("HI", 80.0))
    d = _line(df, _changed())
    assert d == {"text": sw.text("changed", noun="sale"), "refresh": True}
    u = _line(df, _unread())
    assert u == {"text": sw.text("unread", noun="sale"), "refresh": True}
    for d in (_line(df, _changed()), u):
        assert "Grow Today adds" not in d["text"] and "sells none" not in d["text"]


def test_offline_reads_are_the_offline_text_alone_no_refresh():
    df = _frame(_row("LOW", 40.0))
    for read in (None, _cur_no_view(), {"book": {"state": sw.OFFLINE}}, "junk", {}):
        d = _line(df, read)
        assert d == {"text": sw.text("offline", noun="sale"), "refresh": False}, read


def test_a_full_exit_reads_exits_never_sells_none():
    df = _frame(_row("LOW", 40.0, "⬇ Sell"), _row("MID", 50.0), _row("HI", 80.0))
    d = _line(df, _cur(_act("deterioration_exit", "LOW")))
    assert "🏠 Act Today exits LOW today." in d["text"]
    assert "sells none" not in d["text"]
    assert "No sale for score on MID: it scores from" in d["text"]


def test_a_25_percent_trim_reads_trims_never_a_full_sale():
    df = _frame(_row("LOW", 40.0, "⬇ Sell"), _row("RO", 55.0), _row("HI", 80.0))
    items = (_act("sell_signal", "LOW", trim_shares=2), _act("risk_off_derisk", "RO"))
    d = _line(df, _cur(*items))
    assert "🏠 Act Today trims LOW and RO today." in d["text"]
    assert "exits" not in d["text"] and "sells LOW" not in d["text"] and "sells RO" not in d["text"]


def test_exits_and_trims_are_worded_apart_in_one_sentence():
    df = _frame(_row("EX", 20.0, "⬇ Sell"), _row("TR", 40.0, "⬇ Sell"), _row("HI", 80.0))
    d = _line(df, _cur(_act("deterioration_exit", "EX"), _act("deterioration_trim", "TR",
                                                                 trim_shares=1)))
    assert "🏠 Act Today exits EX and trims TR today." in d["text"]


def test_every_name_said_sold_is_a_view_sell_cover_key():
    df = _frame(_row("EX", 20.0), _row("TR", 40.0), _row("RO", 50.0), _row("HZ", 60.0),
                _row("CD", 45.0), _row("HI", 80.0))
    read = _cur(_act("deterioration_exit", "EX"), _act("deterioration_trim", "TR", trim_shares=2),
                _act("risk_off_derisk", "RO"), _breach("CD", bt=_WATCH_BT), _act("risk", "HI"))
    cover = act_sell_cover.view_sell_cover(read["view"])
    d = _line(df, read)
    sale = re.search(r"🏠 Act Today (?:exits|trims) [^.]*? today\.", d["text"]).group(0)
    said = set(re.findall(r"\b[A-Z]{2}\b", sale))
    assert said == {"EX", "TR", "RO"} and said <= set(cover)
    assert "CD" not in cover and "HZ" not in cover


def test_watch_the_close_and_report_day_maybe_are_conditional_never_sold():
    df = _frame(_row("CD", 40.0), _row("RD", 45.0), _row("HI", 80.0))
    read = _cur(_breach("CD", bt=_WATCH_BT),
                _act("sell_signal_exit", "RD", report_conditional=True))
    t = _line(df, read)["text"]
    assert "🏠 Act Today has a conditional sale on CD and RD (🏠 Home states the condition)." in t
    assert "exits" not in t and "trims" not in t and "sells none" not in t


def test_an_above_buy_name_sold_does_not_make_the_below_buy_name_sold():
    df = _frame(_row("HIGH", 90.0), _row("MID", 50.0))
    t = _line(df, _cur(_act("deterioration_exit", "HIGH")))["text"]
    assert "🏠 Act Today sells none of MID today." in t
    assert "exits" not in t and "trims" not in t
    hold = (f"No sale for score on MID: it scores from {COMPOSITE_HOLD} to under {COMPOSITE_BUY}, "
            f"above the {COMPOSITE_HOLD} line where 🏠 Act Today's Sell-signal trim starts.")
    assert hold in t
    assert t.endswith(ADD_SENT("MID"))


def test_hold_zone_sentence_is_plural_for_several_names():
    df = _frame(_row("AA", 50.0), _row("BB", 60.0))
    t = _line(df, _cur())["text"]
    assert f"No sale for score on AA and BB: they score from {COMPOSITE_HOLD} to under" in t


def _plan_read(flag, *items):
    return _cur(_act("risk", "TOP", risk_flags=[flag]), *items)


_SIZED = ("🏠 Act Today's Tech trim plan sells part or all of {names} today, lowest score first "
          "(the 🔎 Rebalance plan on 🏠 Home sizes each).")


def test_a_below_buy_name_in_the_sized_plan_is_stated_not_none():
    df = _frame(_row("AAA", 40.0), _row("TOP", 90.0))
    t = _line(df, _plan_read(_flag()))["text"]
    assert _SIZED.format(names="AAA") in t
    assert "sells none" not in t and "No sale for score on AAA" not in t


def test_a_second_candidate_past_the_met_target_is_not_in_the_plan_and_reads_its_own_state():
    f = _flag()                                    # X = 20,000: AAA alone meets it
    df = _frame(_row("AAA", 40.0), _row("BBB", 50.0), _row("TOP", 90.0))
    t = _line(df, _plan_read(f))["text"]
    assert _SIZED.format(names="AAA") in t
    assert "BBB" not in t.split("trim plan")[1].split("lowest score first")[0]
    assert f"No sale for score on BBB: it scores from {COMPOSITE_HOLD} to under {COMPOSITE_BUY}" in t


def test_plan_names_equal_the_rebalance_plan_rows_for_the_same_flag():
    from stock_analyzer.portfolio import trim_allocation
    for sv in (33_000.0, 40_000.0, 50_000.0):
        f = _flag(sector_value=sv)
        d = scc.decide(f, {})
        rows = [r["ticker"] for r in trim_allocation(d["candidates"], d["net_target_dollar"],
                                                      f["trim_target_denom"])["rows"]]
        df = _frame(_row("AAA", 40.0), _row("BBB", 50.0), _row("TOP", 90.0))
        t = _line(df, _plan_read(f))["text"]
        if len(rows) == 1:
            assert _SIZED.format(names="AAA") in t
        else:
            assert _SIZED.format(names="AAA and BBB") in t


def test_a_plan_covered_by_exits_has_no_plan_sentence_and_a_leftover_candidate_reads_its_state():
    df = _frame(_row("AAA", 40.0, "⬇ Sell"), _row("BBB", 50.0), _row("TOP", 90.0))
    read = _plan_read(_flag(), _act("deterioration_exit", "AAA"))
    assert scc.decide(_flag(), act_sell_cover.view_sell_cover(read["view"]))["covered"] is True
    t = _line(df, read)["text"]
    assert "trim plan" not in t
    assert "🏠 Act Today exits AAA today." in t
    assert f"No sale for score on BBB: it scores from {COMPOSITE_HOLD}" in t


def test_a_legacy_flag_with_no_size_is_the_unsized_sentence():
    df = _frame(_row("AAA", 40.0), _row("BBB", 50.0), _row("TOP", 90.0))
    t = _line(df, _plan_read(_legacy_flag()))["text"]
    assert ("🏠 Act Today's Tech trim plan lists AAA and BBB to trim first, lowest score first; "
            "its size couldn't be computed.") in t
    assert "sells part or all" not in t


def test_a_legacy_flag_with_a_member_both_exited_and_a_candidate_reads_only_exits_for_it():
    df = _frame(_row("AAA", 40.0, "⬇ Sell"), _row("BBB", 50.0), _row("TOP", 90.0))
    t = _line(df, _plan_read(_legacy_flag(), _act("deterioration_exit", "AAA")))["text"]
    assert "🏠 Act Today exits AAA today." in t
    assert "lists BBB to trim first" in t
    plan = t.split("trim plan")[1].split("lowest score first")[0]
    assert "AAA" not in plan


def test_a_name_with_its_own_trim_and_a_plan_row_says_sell_the_larger_amount():
    df = _frame(_row("AAA", 40.0, "⬇ Sell"), _row("TOP", 90.0))
    read = _plan_read(_flag(), _act("deterioration_trim", "AAA", trim_shares=3))
    t = _line(df, read)["text"]
    assert "🏠 Act Today trims AAA today." in t
    assert _SIZED.format(names="AAA") + (" For AAA, which also has its own sale above, sell the "
                                         "larger of the two amounts, not the two added together.") in t


def test_the_double_sale_sentence_is_plural_for_several_names():
    df = _frame(_row("AAA", 40.0, "⬇ Sell"), _row("BBB", 50.0), _row("TOP", 90.0))
    read = _plan_read(_legacy_flag(), _act("deterioration_trim", "AAA", trim_shares=3),
                      _act("deterioration_trim", "BBB", trim_shares=2))
    t = _line(df, read)["text"]
    assert ("For AAA and BBB, which also have their own sales above, sell the larger of the two "
            "amounts, not the two added together.") in t
    assert "which also has its own sale" not in t


def test_an_unreadable_sector_flag_states_no_decision_never_none_for_the_sector_names():
    bad = dict(_flag(), trim_candidates="x")
    df = _frame(_row("AAA", 50.0), _row("ZZZ", 55.0), _row("TOP", 90.0))
    t = _line(df, _plan_read(bad))["text"]
    assert ("No decision on whether 🏠 Act Today's Tech trim plan trims AAA: the plan couldn't be "
            "read.") in t                          # only the sector's own members are named
    assert "sells none of AAA" not in t and "No sale for score on AAA" not in t
    assert "No sale for score on ZZZ" in t
    nomembers = dict(bad, sector_members=None)
    t2 = _line(df, _plan_read(nomembers))["text"]
    assert "trims AAA and ZZZ: the plan couldn't be read" in t2


def test_an_unscored_name_act_today_exits_is_stated():
    from stock_analyzer.portfolio import WITHHELD_SIGNAL
    df = _frame(_row("NN", float("nan"), WITHHELD_SIGNAL), _row("HI", 80.0))
    t = _line(df, _cur(_act("deterioration_exit", "NN")))["text"]
    assert "🏠 Act Today exits NN today." in t
    assert t.endswith("📈 Grow Today adds nothing to NN (no score): it adds only to a holding "
                      f"scored {COMPOSITE_BUY} or higher.")
    # nothing sold: the withheld score states its own no-decision text
    t2 = _line(df, _cur())["text"]
    assert "No decision on NN: its composite score is withheld" in t2
    # an unscored name with no sale and an ordinary signal adds no sale sentence of its own
    t3 = _line(_frame(_row("NN", float("nan"), "Hold"), _row("HI", 80.0)), _cur())["text"]
    assert "exits" not in t3 and "No decision" not in t3
    assert "No sale for score on a scored holding" in t3


def test_sell_signal_mode_unread_is_no_decision_never_none():
    line = "No decision on LOW's Sell signal: its share count couldn't be read."
    o = {"mode": sell_signal_trim.MODE_UNREAD, "card": None, "cond": None, "line": line}
    df = _frame(_row("LOW", 40.0, "⬇ Sell"))
    t = _line(df, _cur(brief=_outs(LOW=o)))["text"]
    assert line in t and "sells none" not in t and "No sale for score on LOW" not in t


def test_sell_signal_with_no_card_is_the_nocard_line():
    o = {"mode": sell_signal_trim.MODE_EXIT, "card": None, "cond": None, "line": None}
    df = _frame(_row("LOW", 40.0, "⬇ Sell"))
    t = _line(df, _cur(brief=_outs(LOW=o)))["text"]
    assert sell_signal_trim.nocard_line("LOW") in t and "sells none" not in t


def test_sell_signal_with_outcomes_unreadable_is_no_decision():
    df = _frame(_row("LOW", 40.0, "⬇ Sell"))
    t = _line(df, _cur(brief=None))["text"]
    assert "No decision on LOW's Sell signal" in t and "sells none" not in t


def test_sell_signal_already_done_is_relayed_not_called_hold_zone():
    o = {"mode": sell_signal_trim.MODE_DONE, "card": None, "cond": None, "line": None}
    df = _frame(_row("LOW", 40.0, "⬇ Sell"))
    t = _line(df, _cur(brief=_outs(LOW=o)))["text"]
    assert "scores from" not in t
    assert sell_signal_trim.playbook_relay("LOW", "Sell", {}, None, {"LOW": o})["text"] in t


def test_add_sentence_lists_below_and_unscored_and_comes_last_only_on_a_current_book():
    df = _frame(_row("BB", 60.0), _row("AA", 50.0), _row("NN", float("nan")), _row("HI", 80.0))
    t = _line(df, _cur())["text"]
    assert t.endswith(ADD_SENT("AA and BB", "NN"))
    only_unscored = _frame(_row("NN", float("nan")), _row("HI", 80.0))
    t2 = _line(only_unscored, _cur())["text"]
    assert t2.endswith("📈 Grow Today adds nothing to NN (no score): it adds only to a holding "
                       f"scored {COMPOSITE_BUY} or higher.")


@pytest.mark.parametrize("df", [None, 5, "x", pd.DataFrame(), pd.DataFrame({"Ticker": [None],
                                                                          "Score": [None]})])
@pytest.mark.parametrize("read", [None, 5, {}, {"book": 5}, {"book": {"state": "current"}},
                                  {"view": 5, "book": {"state": sw.CURRENT}}, _cur()])
def test_score_line_junk_never_raises(df, read):
    assert _text(hd.score_line(df, read))


def test_a_crash_inside_reads_offline(monkeypatch):
    monkeypatch.setattr(hd.held_sell_relay, "decide",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    d = hd.score_line(_frame(_row("LOW", 40.0)), _cur())
    assert d == hd.offline_line("signal_integrity")


# ═════════════════ 4. spread, offline, concentration ═══════════════════════════════════════
def test_spread_line_is_the_no_rule_decision_with_no_number():
    d = hd.spread_line()
    assert d == {"text": ("No sector-spread trade: neither 📈 Grow Today (the app's buys) nor 🏠 Act "
                          "Today (its sales) has a rule on how many sectors you hold."),
                 "refresh": False}
    assert not re.search(r"\d|%", d["text"])
    _no_banned(d["text"])


def test_offline_line_per_dimension_and_unknown():
    for key, noun in (("concentration", "concentration"), ("sector_balance", "sector-spread"),
                      ("diversification", "correlation"), ("factor_exposure", "beta"),
                      ("signal_integrity", "score")):
        assert hd.offline_line(key) == {
            "text": f"No {noun} decision here: this check couldn't run.", "refresh": False}
    for junk in ("nope", None, 5, ["x"]):
        assert hd.offline_line(junk) == {"text": "No decision here: this check couldn't run.",
                                         "refresh": False}


def test_concentration_withheld_is_the_stale_text_with_refresh():
    assert hd.concentration_withheld("changed") == {
        "text": sw.text("changed", noun="concentration"), "refresh": True}
    assert hd.concentration_withheld("unread")["text"] == sw.text("unread", noun="concentration")
    assert hd.concentration_withheld("weird")["text"] == sw.text("changed", noun="concentration")


# ═════════════════ 5. build ═══════════════════════════════════════════════════════════════
def _build(read, df=None, **over):
    kw = dict(recs=[_HIGH], beta_decision=_dec(), group_read=_group_ok(20.0),
              add_view=_view({}, {}), budget=None, today=TODAY, read=read,
              port_df=df if df is not None else _frame(_row("LOW", 50.0), _row("HI", 80.0)))
    kw.update(over)
    return hd.build(**kw)


def test_build_current_has_the_four_dimensions_and_no_concentration_override():
    out = _build(_cur())
    assert set(out) == {"sector_balance", "diversification", "factor_exposure", "signal_integrity"}
    for key, v in out.items():
        _text(v)
        _no_banned(v["text"])
    assert not any(v["refresh"] for v in out.values())
    assert out["sector_balance"] == hd.spread_line()
    assert out["factor_exposure"] == hd.beta_line([_HIGH], _dec())


@pytest.mark.parametrize("read,reason", [(_changed(), "changed"), (_unread(), "unread")])
def test_build_on_a_changed_or_unread_book_withholds_everything_that_reads_homes_frame(read, reason):
    out = _build(read)
    assert out["concentration"] == hd.concentration_withheld(reason)
    assert out["concentration"]["text"] == sw.text(reason, noun="concentration")
    assert out["signal_integrity"] == {"text": sw.text(reason, noun="sale"), "refresh": True}
    assert out["factor_exposure"] == {"text": sw.text(reason, noun="beta"), "refresh": True}
    assert out["diversification"] == {"text": sw.text(reason, noun="correlation"), "refresh": True}
    assert out["sector_balance"] == hd.spread_line()          # no book change alters it


def test_build_offline_read_does_not_withhold_concentration():
    out = _build(None)
    assert "concentration" not in out
    assert out["signal_integrity"]["text"] == sw.text("offline", noun="sale")


def test_build_never_raises_and_falls_back_per_dimension():
    junk = [None, 5, "x", {}, [], object()]
    for combo in itertools.product(junk, repeat=3):
        out = hd.build(recs=combo[0], beta_decision=combo[1], group_read=combo[2], add_view=combo[0],
                       budget=combo[1], today=combo[2], read=combo[0], port_df=combo[1])
        assert {"sector_balance", "diversification", "factor_exposure",
                "signal_integrity"} <= set(out)
        for v in out.values():
            _text(v)


def test_build_one_dimension_raising_reads_offline_for_that_one_only(monkeypatch):
    monkeypatch.setattr(hd, "beta_line", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    out = _build(_cur())
    assert out["factor_exposure"] == hd.offline_line("factor_exposure")
    assert out["sector_balance"] == hd.spread_line()


# ═════════════════ 6. through compute_health_score ═════════════════════════════════════════
def _health_frame():
    return _df([
        dict(ticker="AAA", weight=40.0, score=70.0, signal="Strong Buy", sector="Tech",
             market_value=4000.0),
        dict(ticker="BBB", weight=35.0, score=50.0, sector="Tech", market_value=3500.0),
        dict(ticker="CCC", weight=25.0, score=30.0, signal="⬇ Sell", sector="Energy",
             market_value=2500.0),
    ])


def _score(**kw):
    return ph.compute_health_score(_health_frame(), 50.0, 0.5, 30.0, {"severity": "caution"},
                                   {"beta": 1.2}, {"n_obs": 100}, [], **kw)


def test_grade_score_and_sub_scores_are_identical_with_and_without_decision_lines():
    lines = _build(_cur(), _health_frame())
    a, b = _score(), _score(decision_lines=lines)
    for k in ("overall", "grade", "grade_label", "sub_scores", "n_available"):
        assert a[k] == b[k], k
    assert [i["dimension"] for i in a["improvements"]] == [i["dimension"] for i in b["improvements"]]


def test_improvement_actions_are_the_decision_lines_at_every_score():
    lines = {k: {"text": f"LINE-{k}", "refresh": k == "signal_integrity"}
             for k in ("sector_balance", "diversification", "factor_exposure", "signal_integrity")}
    r = _score(decision_lines=lines)
    for imp in r["improvements"]:
        if imp["dimension"] != "concentration":
            assert imp["action"] == f"LINE-{imp['dimension']}"
            assert imp["refresh"] is (imp["dimension"] == "signal_integrity")
    # the same text whatever the score: scores 10 and 90 give the one line
    (lo,) = ph._build_improvements([("factor_exposure", 10.0)],
                                   {"factor_exposure": {"detail": {}}}, lines)
    (hi,) = ph._build_improvements([("factor_exposure", 90.0)],
                                   {"factor_exposure": {"detail": {}}}, lines)
    assert lo["action"] == hi["action"] == "LINE-factor_exposure"


def test_no_decision_lines_reads_every_other_dimension_as_offline_and_never_the_old_copy():
    r = _score()
    for imp in r["improvements"]:
        if imp["dimension"] != "concentration":
            assert imp["action"] == hd.offline_line(imp["dimension"])["text"]
        _no_banned(imp["action"])


def test_concentration_is_withheld_through_compute_health_score_on_a_changed_book():
    df = _health_frame()
    lines = _build(_changed(), df)
    r = ph.compute_health_score(df, 50.0, 0.5, 30.0, {"severity": "caution"}, {"beta": 1.2},
                                {"n_obs": 100}, [], decision_lines=lines)
    conc = [i for i in r["improvements"] if i["dimension"] == "concentration"]
    for i in conc:
        assert i["action"] == sw.text("changed", noun="concentration") and i["refresh"] is True


def test_specific_callout_formats_the_thresholds_from_the_detail_and_constants(monkeypatch):
    detail = {"pct_buy_weight": 30.0, "n_below_hold": 2}
    t = ph._build_specific("signal_integrity", detail)
    assert f"(≥{COMPOSITE_BUY:g})" in t and f"(&lt;{COMPOSITE_HOLD:g})" in t
    t2 = ph._build_specific("signal_integrity", {**detail, "buy_threshold": 71, "hold_floor": 33})
    assert "(≥71)" in t2 and "(&lt;33)" in t2 and "≥65" not in t2 and "&lt;44" not in t2
    monkeypatch.setattr(ph, "COMPOSITE_BUY", 61)
    monkeypatch.setattr(ph, "COMPOSITE_HOLD", 41)
    t3 = ph._build_specific("signal_integrity", detail)
    assert "(≥61)" in t3 and "(&lt;41)" in t3


# ═════════════════ 7. HealthUnreadableAllOther ═════════════════════════════════════════════
def _all_other(weight=12.0):
    return _df([dict(ticker="AAA", weight=weight, sector="Other", market_value=1200.0),
                dict(ticker="BBB", weight=8.0, sector="Other", market_value=800.0)])


def test_all_other_frame_is_flagged_no_real_sector_and_states_the_no_sector_decision():
    from stock_analyzer import sector_no_trim
    d = ph._concentration_score(_all_other())["detail"]
    assert d["sector_no_real"] is True and d["sector_raw_pct"] is None
    t = sector_no_trim.health_line(d)
    assert t.startswith("No sector or single-name trim or hold: none of your holdings has a "
                        "sector set yet, so the 35% sector cap has nothing to measure, and your "
                        "largest name (AAA, 12.0%) is under the 15% single-name cap.")
    assert "couldn't be read" not in t


def test_all_other_with_a_name_over_the_cap_keeps_the_name_sentence_and_adds_the_no_sector_clause():
    from stock_analyzer import sector_no_trim
    d = ph._concentration_score(_all_other(16.0))["detail"]
    t = sector_no_trim.health_line(d)
    assert "AAA is 16.0% of your book, at or above the 15% single-name cap" in t
    assert t.endswith("No sector trim or hold: none of your holdings has a sector set yet, and a "
                      "holding without one is outside the 35% sector cap.")
    d2 = ph._concentration_score(_all_other(19.0))["detail"]
    t2 = sector_no_trim.health_line(d2)
    assert "over the 18% single-name trim trigger" in t2 and "No sector trim or hold:" in t2


def test_an_unreadable_frame_stays_unreadable_not_no_real_sector():
    from stock_analyzer import sector_no_trim
    df = _all_other().drop(columns=["Market Value"])
    d = ph._concentration_score(df)["detail"]
    assert d["sector_no_real"] is False
    assert sector_no_trim.health_line(d) == sector_no_trim._UNREADABLE
    real = ph._concentration_score(_df([dict(ticker="A", weight=10.0, sector="Tech")]))["detail"]
    assert real["sector_no_real"] is False


# ═════════════════ 8. claim pins (the facts the lines rest on) ═════════════════════════════
def _add_row(score, signal="Strong Buy", **kw):
    r = {"Signal": signal, "Score": score, "Gap to Stop (%)": ADD_WINNER_MIN_GAP_PCT + 5}
    r.update(kw)
    return r


def test_pin_grow_today_adds_only_at_composite_buy_or_higher():
    from stock_analyzer.daily_briefing import _add_entry_ok
    assert _add_entry_ok(_add_row(COMPOSITE_BUY - 0.01)) is False
    assert _add_entry_ok(_add_row(COMPOSITE_BUY)) is True
    assert _add_entry_ok(_add_row(float("nan"))) is False
    assert _add_entry_ok(_add_row(None)) is False
    # an ETF row goes through the same rule
    assert _add_entry_ok(_add_row(COMPOSITE_BUY - 0.01, **{"Asset Type": "ETF"})) is False
    assert _add_entry_ok(_add_row(COMPOSITE_BUY, **{"Asset Type": "ETF"})) is True


def test_pin_the_flat_day_bar_never_sits_below_the_buy_bar():
    assert COMPOSITE_BUY_FLAT_DAY >= COMPOSITE_BUY


def _div_df(pct):
    return _df([dict(ticker="TEC", weight=100.0 - pct, sector="Technology",
                     market_value=(100.0 - pct) * 100),
                dict(ticker="HLT", weight=pct, sector="Healthcare", market_value=pct * 100)])


def _adds(pct):
    recs = portfolio.diversification_recommendations(
        _div_df(pct), pd.DataFrame(), {"risk_pairs": []},
        sector_candidates={"Healthcare": ["JNJ"]}, discovery_universe={}, corr_coverage=None)
    return [r for r in recs if r["type"] == "ADD" and r["sector"] == "Healthcare"]


def test_pin_diversification_add_skips_at_exactly_the_skip_pct_and_adds_just_below():
    assert _adds(DIVERSIFY_ADD_SKIP_PCT) == []
    assert len(_adds(DIVERSIFY_ADD_SKIP_PCT - 0.1)) == 1


def test_pin_no_hold_over_the_add_pool_names_held_tickers():
    # the ADD pool excludes held names, so a diversifying ADD never proposes a held holding
    recs = portfolio.diversification_recommendations(
        _div_df(2.0), pd.DataFrame(), {"risk_pairs": []},
        sector_candidates={"Healthcare": ["HLT", "JNJ"]}, discovery_universe={}, corr_coverage=None)
    (add,) = [r for r in recs if r["type"] == "ADD" and r["sector"] == "Healthcare"]
    assert "HLT" not in add["candidates"]


# ═════════════════ 9. surface registration ════════════════════════════════════════════════
def test_ph_is_a_decision_surface_and_publishes_no_coordination_key():
    from stock_analyzer import coord_freshness
    assert "ph" in sw.DECISION_SURFACES and "ph" not in sw._FIGURE_SURFACES
    assert "ph" in coord_freshness.SURFACE_KEYS          # it reads Home keys, as before
    assert "health" not in {v["producer"] for v in coord_freshness.PORTFOLIO_DEPENDENT_KEYS.values()}


def test_health_decisions_is_a_gate_file_and_the_phrase_guard_exists():
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(root / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/health_decisions.py" in p._GATE_FILES
    src = (root / "scripts" / "check_antipatterns.py").read_text(encoding="utf-8")
    assert '"the exit advisor for"' in src

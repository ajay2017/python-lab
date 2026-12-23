"""A6 StaleAfterTradeShowsDecisions C1b: which calls stand after a trade.

Lead-written, tests first. Owner 2026-12-23 (as recommended after the adversarial check):
OQ2 narrow sibling rule, OQ4 no "none" / no ADD under a changed book and a kept partial sale
reads "at least N". `filtered_brief`, `build_partial` / `PartialRead`, `name_sell`,
`reduce_read` / `blocks_add`, and the `covers_book` / `under_reduce` build flags (set by the
producers in C1c) as `call_scope` / sibling inputs.
"""
import copy
import dataclasses
import math

import pytest

from stock_analyzer import stale_withhold as sw
from stock_analyzer import stop_breach_timing as sbt
from stock_analyzer import trim_sizing
from stock_analyzer import act_sell_cover
from stock_analyzer.act_today_view import act_today_view

_REFRESH = "🔄 Refresh from Home."


# ── fixtures ────────────────────────────────────────────────────────────────
def _book(state=sw.CHANGED, touched=frozenset({"BBB"}), sold=frozenset()):
    return {"state": state, "touched": touched, "sold": sold, "built_at": "10:05"}


_BT = {}   # an unparsed timing: directive() words the legacy line, deterministically


def _breach(t, shares=10.0, bt=_BT):
    return {"kind": "stop_breach", "ticker": t, "shares": shares, "breach_timing": bt,
            "directive": sbt.directive(bt, trim_sizing.fmt_shares(shares)),
            "priority": "critical"}


def _act(kind, t, **kw):
    it = {"kind": kind, "ticker": t, "priority": "high"}
    it.update(kw)
    return it


def _rev(typ, t, **akw):
    a = {"type": typ}
    a.update(akw)
    return {"ticker": t, "action": a, "priority": "medium"}


def _brief(act=(), review=(), alts=None, **extra):
    b = {"act_today": list(act), "review_list": list(review), "grow_today": {}}
    if alts is not None:
        b["breach_alternates"] = alts
    b.update(extra)
    return b


def _fb(brief, book=None, rows=None, current=True):
    return sw.filtered_brief(brief, _book() if book is None else book,
                             frame_rows={} if rows is None else rows, frame_current=current)


def _kinds(lst):
    out = []
    for it in lst:
        if "kind" in it:
            out.append((it.get("ticker"), it["kind"]))
        else:
            out.append((it.get("ticker"), it["action"]["type"]))
    return out


def _view(brief):
    return act_today_view(daily_brief=brief, brief_offline=False, port_df_enriched=None,
                          live_prices=None, margin_pct=1.0)


# ── filtered_brief: states ──────────────────────────────────────────────────
def test_current_returns_the_same_brief_object():
    b = _brief(act=[_act("risk", "AAA")])
    out, withheld = _fb(b, _book(sw.CURRENT, frozenset(), frozenset()))
    assert out is b and withheld == []


@pytest.mark.parametrize("state", [sw.UNREAD, sw.OFFLINE, "weird", None])
def test_a_book_that_is_not_current_or_changed_keeps_nothing(state):
    out, withheld = _fb(_brief(act=[_act("sell_signal", "AAA")]), _book(state, None, None))
    assert out is None and withheld is None


@pytest.mark.parametrize("brief", [None, "x", [], {"act_today": "nope"}])
def test_a_bad_brief_keeps_nothing(brief):
    out, withheld = _fb(brief)
    assert out is None and withheld is None


def test_inputs_are_never_mutated():
    b = _brief(act=[_breach("BBB"), _act("risk_off_derisk", "AAA"), _act("sell_signal", "AAA")],
               review=[_rev("TRIM_TO_TARGET", "AAA", trim_shares=3)],
               alts={"BBB": {"act": [_act("sell_signal", "BBB")], "review": []}})
    bk = _book()
    rows = {"BBB": {"Gap to Stop (%)": -2.0, "Shares": 6.0}}
    snap = copy.deepcopy((b, bk, rows))
    _fb(b, bk, rows)
    assert (b, bk, rows) == snap


# ── filtered_brief: the book rule ───────────────────────────────────────────
def test_untouched_name_level_calls_stand_and_book_level_calls_are_withheld():
    b = _brief(
        act=[_act("sell_signal", "AAA", trim_shares=4), _act("deterioration_exit", "CCC"),
             _act("critical_news", "AAA"), _act("risk", "AAA"), _act("risk_off_derisk", "CCC"),
             _act("macro", None)],
        review=[_rev("TRIM_TO_TARGET", "AAA", trim_shares=3), _rev("TIGHTEN_ONLY", "CCC"),
                {"ticker": "AAA", "watch_kind": "news", "action": {"type": "WATCH"}},
                _rev("WATCH", "CCC")])
    out, withheld = _fb(b)
    assert _kinds(out["act_today"]) == [("AAA", "sell_signal"), ("CCC", "deterioration_exit"),
                                        ("AAA", "critical_news"), (None, "macro")]
    assert _kinds(out["review_list"]) == [("CCC", "TIGHTEN_ONLY"), ("AAA", "WATCH")]
    assert sorted((w["ticker"], w["kind"]) for w in withheld) == [
        ("AAA", "TRIM_TO_TARGET"), ("AAA", "risk"), ("CCC", "WATCH"), ("CCC", "risk_off_derisk")]


def test_a_touched_names_name_level_calls_are_withheld():
    b = _brief(act=[_act("sell_signal", "BBB"), _act("deterioration_trim", "BBB")],
               review=[_rev("TIGHTEN_ONLY", "BBB")])
    out, withheld = _fb(b)
    assert out["act_today"] == [] and out["review_list"] == []
    assert {w["ticker"] for w in withheld} == {"BBB"}
    for w in withheld:
        assert w["text"] == sw.text("changed", ticker="BBB")


def test_a_sold_names_withheld_text_says_sold():
    b = _brief(act=[_act("sell_signal", "BBB")])
    _, withheld = _fb(b, _book(touched=frozenset({"BBB"}), sold=frozenset({"BBB"})))
    assert withheld[0]["text"] == sw.text("changed", ticker="BBB", sold=True)


def test_book_level_withheld_text_names_the_subject():
    _, withheld = _fb(_brief(review=[_rev("TRIM_TO_TARGET", "AAA", trim_shares=3)]))
    assert withheld[0]["text"] == sw.text("changed", ticker="AAA")


def test_a_subjectless_withheld_call_uses_the_plain_text():
    _, withheld = _fb(_brief(act=[_act("risk", None)]))
    assert withheld[0]["ticker"] == "" and withheld[0]["text"] == sw.text("changed")


def test_all_names_touched_withholds_every_name_level_call_but_keeps_macro():
    b = _brief(act=[_act("sell_signal", "AAA"), _act("macro", None)],
               review=[_rev("TIGHTEN_ONLY", "CCC")])
    out, withheld = _fb(b, _book(touched=None, sold=None))
    assert _kinds(out["act_today"]) == [(None, "macro")]
    assert out["review_list"] == []
    assert len(withheld) == 2


@pytest.mark.parametrize("junk", [None, "x", 3, ["a"]])
def test_garbage_items_are_withheld(junk):
    out, withheld = _fb(_brief(act=[junk], review=[junk]))
    assert out["act_today"] == [] and out["review_list"] == []
    assert len(withheld) == 2 and all(w["ticker"] == "" for w in withheld)


def test_other_brief_keys_pass_through_on_a_new_dict():
    b = _brief(act=[], grow_today={"x": 1})
    b["risk_off_done"] = "line"
    out, _ = _fb(b)
    assert out is not b
    assert out["grow_today"] == {"x": 1} and out["risk_off_done"] == "line"


# ── the touched stop breach (re-decided from the republished frame) ─────────
def _row(gap=-2.0, shares=6.0, **kw):
    r = {"Gap to Stop (%)": gap, "Shares": shares}
    r.update(kw)
    return r


def test_a_touched_breach_is_kept_and_resized_from_the_republished_row():
    card = _breach("BBB", shares=10.0)
    out, withheld = _fb(_brief(act=[card]), rows={"BBB": _row(shares=6.0)})
    (kept,) = out["act_today"]
    assert kept["shares"] == 6.0
    assert kept["directive"] == sbt.directive(_BT, trim_sizing.fmt_shares(6.0))
    assert kept is not card and card["shares"] == 10.0
    assert withheld == []


def test_shares_exact_wins_for_the_resize():
    out, _ = _fb(_brief(act=[_breach("BBB")]),
                 rows={"BBB": _row(shares=6.0, **{"Shares Exact": 6.5})})
    assert out["act_today"][0]["shares"] == 6.5


def test_a_lowercase_frame_key_still_matches():
    out, _ = _fb(_brief(act=[_breach("BBB")]), rows={"bbb": _row()})
    assert len(out["act_today"]) == 1


def test_a_touched_breach_on_a_frame_that_is_not_current_is_withheld():
    out, withheld = _fb(_brief(act=[_breach("BBB")]), rows={"BBB": _row()}, current=False)
    assert out["act_today"] == [] and withheld[0]["ticker"] == "BBB"


@pytest.mark.parametrize("gap", [None, float("nan"), "x"])
def test_a_touched_breach_with_an_unread_gap_is_withheld(gap):
    out, withheld = _fb(_brief(act=[_breach("BBB")]), rows={"BBB": _row(gap=gap)})
    assert out["act_today"] == []
    assert withheld[0]["text"] == sw.text("changed", ticker="BBB")


def test_a_touched_breach_not_in_the_frame_is_withheld_as_sold():
    out, withheld = _fb(_brief(act=[_breach("BBB")]),
                        _book(touched=frozenset({"BBB"}), sold=frozenset({"BBB"})), rows={})
    assert out["act_today"] == []
    assert withheld[0]["text"] == sw.text("changed", ticker="BBB", sold=True)


@pytest.mark.parametrize("sold", [frozenset(), None])
def test_a_touched_breach_missing_from_the_frame_but_not_known_sold_says_no_sold(sold):
    # Review r1 #5: a held name can drop out of the frame on a price failure; "sold" is said
    # only when the book's sold set names it.
    out, withheld = _fb(_brief(act=[_breach("BBB")]),
                        _book(touched=frozenset({"BBB"}), sold=sold), rows={})
    assert out["act_today"] == []
    assert withheld[0]["text"] == sw.text("changed", ticker="BBB")


@pytest.mark.parametrize("shares", [0, 0.0, -1])
def test_a_touched_breach_with_no_shares_left_is_withheld_as_sold(shares):
    out, withheld = _fb(_brief(act=[_breach("BBB")]), rows={"BBB": _row(shares=shares)})
    assert out["act_today"] == []
    assert withheld[0]["text"] == sw.text("changed", ticker="BBB", sold=True)


def test_a_touched_breach_whose_directive_was_rewritten_is_withheld():
    card = _breach("BBB")
    card["directive"] = card["directive"] + " Also covers the trim."
    out, withheld = _fb(_brief(act=[card]), rows={"BBB": _row()})
    assert out["act_today"] == [] and withheld[0]["ticker"] == "BBB"


def test_an_untouched_breach_stands_as_built():
    card = _breach("AAA", shares=10.0)
    out, _ = _fb(_brief(act=[card]), rows={"AAA": _row(shares=4.0)})
    assert out["act_today"] == [card]


def test_all_names_touched_still_re_decides_the_breach():
    out, _ = _fb(_brief(act=[_breach("AAA")]), _book(touched=None, sold=None),
                 rows={"AAA": _row(shares=3.0)})
    assert out["act_today"][0]["shares"] == 3.0


# ── narrow sibling rule (OQ2, owner 2026-12-23) ──────────────────────────────
def test_an_under_reduce_tighten_is_withheld_without_a_standing_full_exit():
    b = _brief(act=[_act("risk_off_derisk", "AAA")],
               review=[_rev("TIGHTEN_ONLY", "AAA", under_reduce=True)])
    out, withheld = _fb(b)
    assert out["review_list"] == []
    assert ("AAA", "TIGHTEN_ONLY") in {(w["ticker"], w["kind"]) for w in withheld}


@pytest.mark.parametrize("exit_kind", ["deterioration_exit", "sell_signal_exit"])
def test_an_under_reduce_tighten_stands_beside_a_standing_full_exit(exit_kind):
    b = _brief(act=[_act(exit_kind, "AAA")],
               review=[_rev("TIGHTEN_ONLY", "AAA", under_reduce=True)])
    out, _ = _fb(b)
    assert _kinds(out["review_list"]) == [("AAA", "TIGHTEN_ONLY")]


def test_an_under_reduce_tighten_stands_beside_a_standing_breach():
    b = _brief(act=[_breach("AAA")], review=[_rev("TIGHTEN_ONLY", "AAA", under_reduce=True)])
    out, _ = _fb(b)
    assert _kinds(out["review_list"]) == [("AAA", "TIGHTEN_ONLY")]


def test_a_plain_tighten_stands_beside_a_withheld_book_card():
    b = _brief(act=[_act("risk_off_derisk", "AAA")], review=[_rev("TIGHTEN_ONLY", "AAA")])
    out, _ = _fb(b)
    assert _kinds(out["review_list"]) == [("AAA", "TIGHTEN_ONLY")]


@pytest.mark.parametrize("flag", [True, "yes", 1])
def test_a_card_that_covers_a_book_rule_is_book_level(flag):
    # Only `is True` marks it; a sloppy truthy value must not slip a card through either
    # way, so any truthy value fails closed too.
    b = _brief(act=[_act("deterioration_trim", "AAA", trim_shares=3, covers_book=flag)])
    out, withheld = _fb(b)
    assert out["act_today"] == [] and withheld[0]["ticker"] == "AAA"


def test_covers_book_on_a_review_card_is_book_level():
    it = _rev("TRIM_AND_TIGHTEN", "AAA", trim_shares=2)
    it["covers_book"] = True
    assert sw.call_scope(it, "review") == sw.BOOK


def test_a_name_level_sale_beside_a_withheld_book_card_stands():
    # OQ2: a risk-off day; the owner logs an unrelated sale. AAA's own deterioration trim stands.
    b = _brief(act=[_act("risk_off_derisk", "AAA"),
                    _act("deterioration_trim", "AAA", trim_shares=5)])
    out, _ = _fb(b)
    assert _kinds(out["act_today"]) == [("AAA", "deterioration_trim")]


def test_a_withheld_risk_off_leaves_no_rider_on_the_kept_sale():
    b = _brief(act=[_act("risk_off_derisk", "AAA"),
                    _act("deterioration_trim", "AAA", trim_shares=5)])
    out, _ = _fb(b)
    view = _view(out)
    for it in view["active"]:
        assert "risk_off_rider" not in it


def test_critical_news_stands_beside_a_withheld_book_reducer():
    # Q1.2: the news card is not folded into a reducer that no longer stands.
    b = _brief(act=[_act("critical_news", "AAA", risk_flags=["x"])],
               review=[_rev("TRIM_TO_TARGET", "AAA", trim_shares=3)])
    out, _ = _fb(b)
    view = _view(out)
    kinds = [(it.get("ticker"), it.get("kind")) for it in view["active"] + view["aware"]]
    assert ("AAA", "critical_news") in kinds


# ── breach alternates ───────────────────────────────────────────────────────
def test_a_touched_names_alternates_are_dropped():
    alts = {"BBB": {"act": [_act("sell_signal", "BBB")], "review": []},
            "AAA": {"act": [_act("sell_signal", "AAA"), _act("risk_off_derisk", "AAA")],
                    "review": [_rev("TRIM_TO_TARGET", "AAA", trim_shares=1)]}}
    out, _ = _fb(_brief(alts=alts))
    assert "BBB" not in out["breach_alternates"]
    assert _kinds(out["breach_alternates"]["AAA"]["act"]) == [("AAA", "sell_signal")]
    assert out["breach_alternates"]["AAA"]["review"] == []


def test_all_touched_drops_every_alternate():
    alts = {"AAA": {"act": [_act("sell_signal", "AAA")], "review": []}}
    out, _ = _fb(_brief(alts=alts), _book(touched=None, sold=None))
    assert out["breach_alternates"] == {}


@pytest.mark.parametrize("alts", ["x", None, {"AAA": "bad"}])
def test_bad_alternates_do_not_raise(alts):
    out, _ = _fb(_brief(alts=alts))
    assert isinstance(out, dict)


def test_kept_touched_breach_then_recovery_restores_no_alternates():
    # "Re-arms nothing": a touched name's breach is kept and re-sized, its alternates are
    # dropped, so a live recovery cannot bring its pre-trade calls back.
    alts = {"BBB": {"act": [_act("sell_signal", "BBB")], "review": []}}
    out, _ = _fb(_brief(act=[_breach("BBB")], alts=alts), rows={"BBB": _row()})
    assert "BBB" not in out["breach_alternates"]


# ── build_partial / PartialRead ─────────────────────────────────────────────
_VK = {"port_df_enriched": None, "live_prices": None, "margin_pct": 1.0}


def test_partial_read_is_a_frozen_dataclass_not_a_dict():
    b = _brief(act=[_act("deterioration_exit", "AAA"), _act("risk", "CCC")])
    pr = sw.build_partial(b, _book(), frame_rows={}, frame_current=True, view_kwargs=_VK)
    assert isinstance(pr, sw.PartialRead) and not isinstance(pr, dict)
    assert dataclasses.is_dataclass(pr)
    with pytest.raises(dataclasses.FrozenInstanceError):
        pr.n_kept = 9
    assert pr.n_kept == 1 and pr.n_withheld == 1
    assert pr.book["state"] == sw.CHANGED
    assert [w["ticker"] for w in pr.withheld] == ["CCC"]


def test_a_partial_read_never_reads_as_a_checked_view():
    b = _brief(act=[_act("deterioration_exit", "AAA")])
    pr = sw.build_partial(b, _book(), frame_rows={}, frame_current=True, view_kwargs=_VK)
    assert act_sell_cover.view_sell_cover(pr) is None


@pytest.mark.parametrize("state", [sw.CURRENT, sw.UNREAD, sw.OFFLINE])
def test_build_partial_only_for_a_changed_book(state):
    assert sw.build_partial(_brief(), _book(state, frozenset(), frozenset()), frame_rows={},
                            frame_current=True, view_kwargs=_VK) is None


def test_build_partial_never_raises():
    assert sw.build_partial(_brief(), _book(), frame_rows={}, frame_current=True,
                            view_kwargs={"bogus": 1}) is None


# ── name_sell ───────────────────────────────────────────────────────────────
def _read(state=sw.CHANGED, act=(), review=(), touched=frozenset({"BBB"}),
          sold=frozenset()):
    bk = _book(state, touched, sold)
    b = _brief(act=act, review=review)
    if state == sw.CURRENT:
        return {"view": _view(b), "book": bk, "partial": None}
    pr = (sw.build_partial(b, bk, frame_rows={}, frame_current=True, view_kwargs=_VK)
          if state == sw.CHANGED else None)
    return {"view": None, "book": bk, "partial": pr}


def test_current_sells_and_none():
    r = _read(sw.CURRENT, act=[_act("deterioration_exit", "AAA")],
              touched=frozenset(), sold=frozenset())
    s = sw.name_sell(r, "aaa")
    assert s["state"] == "sells" and s["entry"]["exit"] is True and s["refresh"] is False
    n = sw.name_sell(r, "CCC")
    assert n["state"] == "none" and n["entry"] is None and n["text"] is None


def test_changed_untouched_full_exit_sells_with_no_floor():
    s = sw.name_sell(_read(act=[_act("deterioration_exit", "AAA")]), "AAA")
    assert s["state"] == "sells" and s["entry"]["exit"] is True
    assert s["entry"].get("floor") is not True and s["text"] is None


def test_changed_untouched_partial_sale_is_a_floor():
    s = sw.name_sell(_read(act=[_act("deterioration_trim", "AAA", trim_shares=5)]), "AAA")
    assert s["state"] == "sells" and s["entry"]["floor"] is True and s["entry"]["shares"] == 5
    assert s["text"] == ("🏠 Act Today sells at least 5 shares of AAA; the rest of today's "
                         "call on AAA: No decision. " + _REFRESH)
    assert s["refresh"] is True


def test_a_one_share_floor_is_singular():
    s = sw.name_sell(_read(act=[_act("deterioration_trim", "AAA", trim_shares=1)]), "AAA")
    assert "at least 1 share of AAA;" in s["text"]


def test_a_floor_of_unknown_size():
    s = sw.name_sell(_read(act=[_act("deterioration_trim", "AAA")]), "AAA")
    assert s["entry"]["shares"] is None
    assert s["text"] == ("🏠 Act Today sells part of AAA; the rest of today's call on AAA: "
                         "No decision. " + _REFRESH)


def test_changed_untouched_with_no_kept_sale_is_withheld_never_none():
    s = sw.name_sell(_read(act=[_act("risk", "AAA")]), "AAA")
    assert s["state"] == "withheld" and s["refresh"] is True
    assert s["text"] == sw.text("changed", ticker="AAA")


def test_changed_touched_name_is_withheld_even_with_a_card():
    s = sw.name_sell(_read(act=[_act("deterioration_exit", "BBB")]), "BBB")
    assert s["state"] == "withheld"


def test_changed_sold_name_text():
    s = sw.name_sell(_read(touched=frozenset({"BBB"}), sold=frozenset({"BBB"})), "BBB")
    assert s["text"] == sw.text("changed", ticker="BBB", sold=True)


@pytest.mark.parametrize("ticker", ["AAA", "BBB", "CCC", "ZZZ", "", None])
def test_no_ticker_ever_reads_none_while_the_book_changed(ticker):
    r = _read(act=[_act("deterioration_exit", "AAA"), _act("risk", "CCC")],
              review=[_rev("TRIM_TO_TARGET", "CCC", trim_shares=2)])
    assert sw.name_sell(r, ticker)["state"] != "none"


def test_changed_with_no_partial_read_is_withheld():
    r = {"view": None, "book": _book(), "partial": None}
    assert sw.name_sell(r, "AAA")["state"] == "withheld"


def test_changed_with_a_dict_posing_as_the_partial_is_withheld():
    r = {"view": None, "book": _book(), "partial": {"kept": {"active": []}}}
    assert sw.name_sell(r, "AAA")["state"] == "withheld"


def test_unread_and_offline():
    u = sw.name_sell({"view": None, "book": _book(sw.UNREAD, None, None), "partial": None}, "AAA")
    assert u["state"] == "unread" and u["refresh"] is True
    assert u["text"] == sw.text("unread", ticker="AAA")
    o = sw.name_sell({"view": None, "book": _book(sw.OFFLINE, None, None), "partial": None}, "AAA")
    assert o["state"] == "offline" and o["refresh"] is False
    assert o["text"] == sw.text("offline")


@pytest.mark.parametrize("read", [None, "x", {}, {"book": None}, {"book": {"state": "?"}}])
def test_a_bad_read_is_offline(read):
    assert sw.name_sell(read, "AAA")["state"] == "offline"


def test_current_with_an_offline_view_is_offline():
    r = {"view": {"state": "offline"}, "book": _book(sw.CURRENT, frozenset(), frozenset()),
         "partial": None}
    assert sw.name_sell(r, "AAA")["state"] == "offline"


# ── reduce_read / blocks_add ────────────────────────────────────────────────
_RC = {"AAA": _act("deterioration_exit", "AAA"),
       "CCC": _rev("TRIM_TO_TARGET", "CCC", trim_shares=2),
       "DDD": {"kind": "fixed_trim_done", "ticker": "DDD"},
       "EEE": {"kind": "risk_off_done", "ticker": "EEE"}}


@pytest.mark.parametrize("t, want", [("AAA", "call"), ("ccc", "call"), ("DDD", "hold"),
                                     ("EEE", "hold"), ("ZZZ", "none")])
def test_reduce_read_current(t, want):
    r = sw.reduce_read(_RC, _book(sw.CURRENT, frozenset(), frozenset()), t)
    assert r["state"] == want
    assert sw.blocks_add(r) is (want != "none")


@pytest.mark.parametrize("t, want", [
    ("AAA", "call"),       # untouched, name-level: stands
    ("DDD", "hold"),       # untouched, name-level hold: stands
    ("CCC", "withheld"),   # book-level
    ("EEE", "withheld"),   # risk-off hold is book-level
    ("ZZZ", "withheld"),   # no entry: never "none" while the book changed
    ("BBB", "withheld"),   # touched
])
def test_reduce_read_changed(t, want):
    r = sw.reduce_read(_RC, _book(), t)
    assert r["state"] == want
    assert sw.blocks_add(r) is True


def test_reduce_read_withheld_text():
    assert sw.reduce_read(_RC, _book(), "ZZZ")["text"] == sw.text("changed", ticker="ZZZ")


def test_reduce_read_offline_and_unread():
    assert sw.reduce_read(None, _book(sw.CURRENT, frozenset(), frozenset()), "AAA")["state"] == "offline"
    assert sw.reduce_read(_RC, _book(sw.OFFLINE, None, None), "AAA")["state"] == "offline"
    assert sw.reduce_read(_RC, _book(sw.UNREAD, None, None), "AAA")["state"] == "unread"


@pytest.mark.parametrize("bad", [None, "x", {}, {"state": "none"}, {"state": "weird"}])
def test_blocks_add_fails_closed(bad):
    want = isinstance(bad, dict) and bad.get("state") == "none"
    assert sw.blocks_add(bad) is (not want)


def test_reduce_read_never_raises():
    assert sw.reduce_read({"AAA": object()}, _book(), "AAA")["state"] == "withheld"


# ── review r1 (Opus FIX-FIRST, 2026-12-23) ──────────────────────────────────
from stock_analyzer import breach_recovery  # noqa: E402

_WATCH_BT = {"when": "watch_close"}


def _read_rows(act=(), review=(), touched=frozenset({"BBB"}), sold=frozenset(), rows=None,
               current=True, book_touched=None):
    """A CHANGED read built on a frame; `book_touched` (when given) is the read's book, so a
    PartialRead built on an older book can be paired with a newer one."""
    bk = _book(sw.CHANGED, touched, sold)
    pr = sw.build_partial(_brief(act=act, review=review), bk,
                          frame_rows={} if rows is None else rows, frame_current=current,
                          view_kwargs=_VK)
    rb = bk if book_touched is None else _book(sw.CHANGED, book_touched, sold)
    return {"view": None, "book": rb, "partial": pr}


# #1 (blocking): a re-decided breach on a touched name reads the same on every surface.
def test_name_sell_touched_breach_re_decided_on_a_current_frame_sells():
    r = _read_rows(act=[_breach("BBB")], rows={"BBB": _row(shares=6.0)})
    s = sw.name_sell(r, "BBB")
    assert s["state"] == "sells" and s["entry"]["exit"] is True
    assert s["text"] is None and s["refresh"] is False


def test_name_sell_touched_watch_the_close_breach_is_withheld():
    r = _read_rows(act=[_breach("BBB", bt=_WATCH_BT)], rows={"BBB": _row(shares=6.0)})
    assert sw.name_sell(r, "BBB")["state"] == "withheld"


def test_name_sell_touched_breach_on_a_frame_that_is_not_current_is_withheld():
    r = _read_rows(act=[_breach("BBB")], rows={"BBB": _row(shares=6.0)}, current=False)
    assert sw.name_sell(r, "BBB")["state"] == "withheld"


def test_name_sell_all_touched_with_a_re_decided_breach_sells_and_others_withheld():
    r = _read_rows(act=[_breach("BBB"), _act("deterioration_exit", "AAA")], touched=None,
                   sold=None, rows={"BBB": _row(shares=6.0)})
    assert sw.name_sell(r, "BBB")["state"] == "sells"
    assert sw.name_sell(r, "AAA")["state"] == "withheld"


def test_name_sell_touched_name_level_trim_is_still_withheld():
    r = _read_rows(act=[_act("deterioration_trim", "BBB", trim_shares=3)],
                   rows={"BBB": _row(shares=6.0)})
    assert sw.name_sell(r, "BBB")["state"] == "withheld"


@pytest.mark.parametrize("touched", [frozenset({"BBB"}), None])
def test_name_sell_agrees_with_the_partial_reads_own_cover(touched):
    r = _read_rows(act=[_breach("BBB"), _breach("DDD", bt=_WATCH_BT),
                        _act("deterioration_exit", "AAA"),
                        _act("deterioration_trim", "EEE", trim_shares=2), _act("risk", "CCC")],
                   touched=touched, sold=None if touched is None else frozenset(),
                   rows={"BBB": _row(shares=6.0), "DDD": _row(shares=4.0)})
    cover = act_sell_cover.view_sell_cover(r["partial"].kept)
    for t in ("AAA", "BBB", "CCC", "DDD", "EEE", "ZZZ"):
        s = sw.name_sell(r, t)
        assert s["state"] != "none"
        if s["state"] == "sells":
            assert act_sell_cover.cover_for(cover, t) is not None


# #2 (blocking): a malformed alternate keeps reading "unchecked" after the filter.
@pytest.mark.parametrize("entry", [{"act": "garbage", "review": []},
                                   {"act": [None], "review": []},
                                   {"act": [], "review": "x"},
                                   {"act": [_act("sell_signal", "AAA")], "review": [3]}])
def test_a_malformed_alternate_stays_unchecked_after_the_filter(entry):
    b = _brief(act=[_breach("AAA")], alts={"AAA": entry})
    assert breach_recovery.augment(b, {"AAA"})["unchecked"] == ["AAA"]
    out, _ = _fb(b)
    assert out["breach_alternates"]["AAA"] == entry
    assert breach_recovery.augment(out, {"AAA"})["unchecked"] == ["AAA"]


def test_a_touched_names_dropped_alternate_reads_unchecked_on_recovery():
    alts = {"BBB": {"act": [_act("sell_signal", "BBB")], "review": []}}
    out, _ = _fb(_brief(act=[_breach("BBB")], alts=alts), rows={"BBB": _row()})
    assert breach_recovery.augment(out, {"BBB"})["unchecked"] == ["BBB"]


# #4: a string touched / sold set never reads as a set of letters.
@pytest.mark.parametrize("bad", ["BBB", b"BBB", 7])
def test_a_non_set_touched_reads_every_name_touched(bad):
    b = _brief(act=[_act("sell_signal", "BBB", trim_shares=2),
                    _act("sell_signal", "AAA", trim_shares=2)])
    out, withheld = _fb(b, _book(touched=bad, sold=frozenset()))
    assert out["act_today"] == []
    assert sorted(w["ticker"] for w in withheld) == ["AAA", "BBB"]
    r = {"view": None, "book": _book(touched=bad, sold=frozenset()),
         "partial": sw.build_partial(b, _book(touched=frozenset(), sold=frozenset()),
                                     frame_rows={}, frame_current=True, view_kwargs=_VK)}
    assert sw.name_sell(r, "AAA")["state"] == "withheld"


# #5: a frame that is not a ticker -> row mapping is unread, never "sold".
def test_a_frame_that_is_not_a_mapping_withholds_a_touched_breach_without_sold():
    out, withheld = _fb(_brief(act=[_breach("BBB")]), rows=[("BBB", _row())])
    assert out["act_today"] == []
    assert withheld[0]["text"] == sw.text("changed", ticker="BBB")


# #6: a PartialRead built on another book is never read against this one.
def test_name_sell_withholds_when_the_partial_was_built_on_another_book():
    r = _read_rows(act=[_act("deterioration_exit", "AAA")], touched=frozenset({"BBB"}),
                   book_touched=frozenset({"BBB", "AAA"}))
    assert sw.name_sell(r, "AAA")["state"] == "withheld"
    same = _read_rows(act=[_act("deterioration_exit", "AAA")], touched=frozenset({"BBB"}),
                      book_touched=frozenset({"bbb"}))
    assert sw.name_sell(same, "AAA")["state"] == "sells"


# #9: a touched breach is re-decided only while the new frame still shows the breach.
@pytest.mark.parametrize("gap,kept", [(-2.0, True), (0.0, True), (0.5, False), (3.0, False)])
def test_a_touched_breach_is_kept_only_while_the_new_gap_is_at_or_below_zero(gap, kept):
    out, withheld = _fb(_brief(act=[_breach("BBB")]), rows={"BBB": _row(gap=gap)})
    assert (len(out["act_today"]) == 1) is kept
    if not kept:
        assert withheld[0]["text"] == sw.text("changed", ticker="BBB")

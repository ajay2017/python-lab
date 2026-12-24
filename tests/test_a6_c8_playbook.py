"""A6 C8a (lead, failing first; spec c:/tmp/a6_handoff/a6_c8_spec.md, Opus planner + adversarial pass
2026-12-24, owner Q1 / Q2 as recommended): the 🔔 Catalyst Pre-Earnings Playbook states the calls that stand
after a trade.

`stale_withhold.playbook_card(read, ticker, action, *, watch_reason=None, frame_ok=False)` decides each card
from the one verified Act Today read (`name_sell`) and whether the page's frame is the live book:
- the HEAD row (a CURRENT book whose Act Today view was read) is byte-identical to the page before C8;
- a self-built REDUCE / EXIT stands only on a current frame, with "The rest of today's call on T: No decision."
  unless Act Today's full exit stands (owner Q1);
- a protective stop Watch stands on a current frame or an untouched name of a known CHANGED book (adversarial A);
- Hold guidance stands only beside a kept full exit (OQ4); a kept partial sale reads count-free;
- a Sell-signal (ACT_TODAY) row relays the sale that stands, else the withheld sentence;
- no text it produces carries a count, a dollar sign or markdown bold."""
import pathlib
import re

import pytest

from stock_analyzer import act_sell_cover, act_sell_mention
from stock_analyzer import sell_signal_trim as sst
from stock_analyzer import stale_withhold as sw
from tests.test_a6_c5_signals import _changed, _cur, _view
from tests.test_stale_withhold_c1b import _act, _book

_APP = pathlib.Path(__file__).resolve().parent.parent / "app.py"
_REFRESH = "🔄 Refresh from Home."
_KEYS = {"own", "label", "icon", "detail", "tag_sells", "line_sells", "rider", "relay_cover",
         "relay_text", "count_reduce", "refresh"}
_BAD = re.compile(r"\$|\*\*|\d")
_REST = "The rest of today's call on {t}: No decision. 🔄 Refresh from Home."
_REST_OFF = "The rest of today's call on {t}: No decision. 🏠 Act Today couldn't be built today."
_FLOOR_DETAIL = ("🏠 Act Today sells part of {t}; the rest of today's call on {t}: No decision. "
                 "🔄 Refresh from Home.")
_FLOOR_RIDER = "At least this sale; the rest of today's call on {t}: No decision. 🔄 Refresh from Home."
_HOLDISH = [("HOLD", None), ("HOLD_OR_ADD", None), ("MONITOR", None), ("MONITOR", "flag")]
_ACTIONS = ["REDUCE", "EXIT", "HOLD", "HOLD_OR_ADD", "MONITOR", "ACT_TODAY"]


def pc(read, t, action, **kw):
    return sw.playbook_card(read, t, action, **kw)


def _cur_read():
    return _cur(_view(_act("deterioration_exit", "AAA"),
                      _act("deterioration_trim", "EEE", trim_shares=2)))


def _unread():
    return {"view": None, "why": "stale", "book": _book(sw.UNREAD, None, None), "partial": None}


def _offline():
    return {"view": None, "why": "offline", "book": _book(sw.OFFLINE, None, None), "partial": None}


def _cur_no_view():
    return _cur(None, why="offline")


def _texts(c):
    return [c[k] for k in ("label", "detail", "rider", "relay_text") if isinstance(c[k], str)]


def _off_head_reads():
    return [_changed(), _changed(touched=None, sold=None), _unread(), _offline(), _cur_no_view()]


# ── shape ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("read", [_cur_read()] + _off_head_reads())
@pytest.mark.parametrize("action", _ACTIONS)
@pytest.mark.parametrize("t", ["AAA", "EEE", "ZZZ", "CCC", "BBB"])
@pytest.mark.parametrize("frame_ok", [True, False])
def test_every_card_has_every_key(read, action, t, frame_ok):
    assert set(pc(read, t, action, frame_ok=frame_ok)) == _KEYS


# ── 1 the HEAD row is HEAD ─────────────────────────────────────────────────

@pytest.mark.parametrize("action", _ACTIONS)
@pytest.mark.parametrize("t", ["AAA", "EEE", "ZZZ"])
@pytest.mark.parametrize("frame_ok", [True, False])
def test_1_current_with_a_view_is_head(action, t, frame_ok):
    read = _cur_read()
    full_cover = act_sell_cover.view_sell_cover(read["view"])
    full_sells = set(full_cover)
    c = pc(read, t, action, frame_ok=frame_ok)
    assert act_sell_mention.card_tag(t, c["tag_sells"]) == act_sell_mention.card_tag(t, full_sells)
    assert act_sell_mention.catalyst_line(t, action, c["line_sells"]) == \
        act_sell_mention.catalyst_line(t, action, full_sells)
    assert sst.playbook_relay(t, "Sell", c["relay_cover"], None, {}, withheld_text=c["relay_text"]) == \
        sst.playbook_relay(t, "Sell", full_cover, None, {})
    assert c["own"] is True and c["label"] is None and c["icon"] is None and c["detail"] is None
    assert c["rider"] is None and c["refresh"] is False
    assert c["count_reduce"] is (action == "REDUCE")


# ── 2-4 Hold guidance on a CHANGED book (OQ4) ───────────────────────────────

@pytest.mark.parametrize("action,why", _HOLDISH)
def test_2_kept_full_exit_keeps_the_hold_card_with_the_head_line(action, why):
    c = pc(_changed(), "AAA", action, watch_reason=why, frame_ok=True)
    assert c["own"] is True and c["label"] is None and c["detail"] is None and c["rider"] is None
    assert c["tag_sells"] == {"AAA"} and c["line_sells"] == {"AAA"}
    assert act_sell_mention.catalyst_line("AAA", action, c["line_sells"])


@pytest.mark.parametrize("action,why", _HOLDISH)
@pytest.mark.parametrize("frame_ok", [True, False])
def test_3_kept_partial_sale_reads_count_free(action, why, frame_ok):
    c = pc(_changed(), "EEE", action, watch_reason=why, frame_ok=frame_ok)
    assert c["own"] is False and c["label"] == "Act Today" and c["icon"] == "🏠"
    assert c["detail"] == _FLOOR_DETAIL.format(t="EEE")
    assert c["tag_sells"] == {"EEE"} and c["refresh"] is True
    assert not _BAD.search(c["detail"])


@pytest.mark.parametrize("action,why", _HOLDISH)
@pytest.mark.parametrize("t", ["CCC", "ZZZ"])
def test_4_withheld_hold_card_states_the_name_sell_text(action, why, t):
    read = _changed()
    c = pc(read, t, action, watch_reason=why, frame_ok=True)
    assert c["own"] is False and c["label"] == "No decision" and c["icon"] == "⚪"
    assert c["detail"] == sw.name_sell(read, t)["text"] and c["refresh"] is True
    assert c["tag_sells"] in (None, set()) and c["line_sells"] in (None, set())


def test_4_sold_name_reads_sold_since_home():
    read = _changed(touched=frozenset({"BBB", "ZZZ"}), sold=frozenset({"ZZZ"}))
    c = pc(read, "ZZZ", "HOLD", frame_ok=True)
    assert "ZZZ sold since 🏠 Home's last check" in c["detail"]


# ── 5 UNREAD / OFFLINE / CURRENT with no view (adversarial C) ──────────────

@pytest.mark.parametrize("action,why", _HOLDISH)
def test_5_unread_offline_and_current_no_view_hold_cards(action, why):
    u = pc(_unread(), "AAA", action, watch_reason=why, frame_ok=True)
    assert u["own"] is False and u["label"] == "No decision"
    assert u["detail"] == sw.text("unread", ticker="AAA") and u["refresh"] is True
    for read in (_offline(), _cur_no_view()):
        o = pc(read, "AAA", action, watch_reason=why, frame_ok=True)
        assert o["own"] is False and o["label"] == "No decision" and o["icon"] == "⚪"
        assert o["detail"] == sw.text("offline", ticker="AAA") and o["refresh"] is False


def test_5_current_no_view_never_reads_as_head():
    for action in _ACTIONS:
        c = pc(_cur_no_view(), "AAA", action, frame_ok=False)
        assert c["relay_cover"] is None
        if action != "ACT_TODAY":
            assert c["tag_sells"] is None and c["line_sells"] is None
        if action != "ACT_TODAY":
            assert c["own"] is False


# ── 6-7 the self-built REDUCE (owner Q1) ────────────────────────────────────

def test_6_reduce_on_a_current_frame_stands_with_the_rider():
    c = pc(_changed(), "ZZZ", "REDUCE", frame_ok=True)
    assert c["own"] is True and c["label"] is None and c["detail"] is None
    assert c["rider"] == _REST.format(t="ZZZ") and c["count_reduce"] is True and c["refresh"] is True
    u = pc(_unread(), "ZZZ", "REDUCE", frame_ok=True)
    assert u["own"] is True and u["rider"] == _REST.format(t="ZZZ") and u["refresh"] is True
    o = pc(_offline(), "ZZZ", "REDUCE", frame_ok=True)
    assert o["own"] is True and o["rider"] == _REST_OFF.format(t="ZZZ") and o["refresh"] is False


def test_6_reduce_beside_a_kept_exit_has_no_rider():
    c = pc(_changed(), "AAA", "REDUCE", frame_ok=True)
    assert c["own"] is True and c["rider"] is None
    assert c["tag_sells"] == {"AAA"} and c["line_sells"] == {"AAA"} and c["count_reduce"] is True


def test_6_reduce_beside_a_kept_partial_sale_keeps_the_rider():
    c = pc(_changed(), "EEE", "REDUCE", frame_ok=True)
    assert c["own"] is True and c["rider"] == _REST.format(t="EEE") and c["tag_sells"] == {"EEE"}


def test_7_reduce_on_a_frame_that_is_not_current_is_withheld():
    z = pc(_changed(), "ZZZ", "REDUCE", frame_ok=False)
    assert z["own"] is False and z["label"] == "No decision" and z["icon"] == "⚪"
    assert z["detail"] == sw.text("changed", ticker="ZZZ") and z["refresh"] is True
    assert z["count_reduce"] is False
    a = pc(_changed(), "AAA", "REDUCE", frame_ok=False)
    assert a["own"] is False and a["label"] == "Act Today" and a["icon"] == "🏠"
    assert a["detail"] == sw.text("changed", noun="trim") and a["rider"] is None
    assert a["tag_sells"] == {"AAA"} and a["line_sells"] == {"AAA"}
    e = pc(_changed(), "EEE", "REDUCE", frame_ok=False)
    assert e["own"] is False and e["rider"] == _REST.format(t="EEE")


def test_7_withheld_reduce_states_its_own_reason():
    u = pc(_unread(), "ZZZ", "REDUCE", frame_ok=False)
    assert u["own"] is False and u["detail"] == sw.text("unread", ticker="ZZZ") and u["refresh"] is True
    o = pc(_offline(), "ZZZ", "REDUCE", frame_ok=False)
    assert o["own"] is False and o["detail"] == sw.text("offline", ticker="ZZZ") and o["refresh"] is False


def test_7_sold_none_never_crashes_into_the_wrong_reason():   # adversarial B
    read = _changed(touched=None, sold=None)
    for action in ("REDUCE", "HOLD"):
        c = pc(read, "ZZZ", action, frame_ok=False)
        assert c["detail"] == sw.text("changed", ticker="ZZZ")
        assert "couldn't be built" not in c["detail"] and c["refresh"] is True


@pytest.mark.parametrize("read", _off_head_reads())
@pytest.mark.parametrize("action", ["REDUCE", "EXIT"])
@pytest.mark.parametrize("t", ["AAA", "EEE", "ZZZ", "CCC", "BBB"])
def test_7_invariant_no_sized_card_stands_off_head_without_a_current_frame(read, action, t):
    assert pc(read, t, action, frame_ok=False)["own"] is False


# ── 8 protective stop Watch (adversarial A) ─────────────────────────────────

def test_8_stop_watch_on_an_untouched_name_of_a_known_book_stands():
    c = pc(_changed(), "CCC", "MONITOR", watch_reason="stop", frame_ok=False)
    assert c["own"] is True and c["rider"] == _REST.format(t="CCC") and c["refresh"] is True
    a = pc(_changed(), "AAA", "MONITOR", watch_reason="stop", frame_ok=False)
    assert a["own"] is True and a["rider"] is None and a["line_sells"] == {"AAA"}


def test_8_stop_watch_on_a_touched_or_sold_or_unknown_name_needs_a_current_frame():
    touched = _changed(touched=frozenset({"BBB", "ZZZ"}))
    c = pc(touched, "ZZZ", "MONITOR", watch_reason="stop", frame_ok=False)
    assert c["own"] is False and c["label"] == "No decision"
    assert c["detail"] == sw.text("changed", ticker="ZZZ") and c["refresh"] is True
    sold = _changed(touched=frozenset({"BBB", "ZZZ"}), sold=frozenset({"ZZZ"}))
    assert "ZZZ sold since" in pc(sold, "ZZZ", "MONITOR", watch_reason="stop",
                                  frame_ok=False)["detail"]
    unknown = _changed(touched=None, sold=None)
    assert pc(unknown, "ZZZ", "MONITOR", watch_reason="stop", frame_ok=False)["own"] is False
    assert pc(touched, "ZZZ", "MONITOR", watch_reason="stop", frame_ok=True)["own"] is True


def test_8_stop_watch_off_frame_on_a_touched_kept_exit_stands_with_the_exit_line():
    # implementer deviation accepted in review: a non-standing stop Watch routes through the Hold
    # logic, so a touched name whose re-decided breach exit stands keeps its card, tag and line
    c = pc(_changed(), "BBB", "MONITOR", watch_reason="stop", frame_ok=False)
    assert c["own"] is True and c["tag_sells"] == {"BBB"} and c["line_sells"] == {"BBB"}
    assert c["rider"] is None and c["detail"] is None


def test_8_stop_watch_unread_offline_off_frame():
    u = pc(_unread(), "ZZZ", "MONITOR", watch_reason="stop", frame_ok=False)
    assert u["own"] is False and u["detail"] == sw.text("unread", ticker="ZZZ") and u["refresh"]
    o = pc(_offline(), "ZZZ", "MONITOR", watch_reason="stop", frame_ok=False)
    assert o["own"] is False and o["detail"] == sw.text("offline", ticker="ZZZ") and not o["refresh"]
    assert pc(_offline(), "ZZZ", "MONITOR", watch_reason="stop", frame_ok=True)["own"] is True


# ── 9 Sell-signal (ACT_TODAY) rows ──────────────────────────────────────────

def test_9_act_today_rows_relay_the_sale_that_stands():
    read = _changed()
    a = pc(read, "AAA", "ACT_TODAY")
    assert a["own"] is True and a["tag_sells"] == {"AAA"} and a["rider"] is None and not a["refresh"]
    assert a["relay_cover"]["AAA"]["exit"] is True and "floor" not in a["relay_cover"]["AAA"]
    assert sst.playbook_relay("AAA", "Sell", a["relay_cover"], None, {})["kind"] == "exit"
    e = pc(read, "EEE", "ACT_TODAY")
    assert "floor" not in e["relay_cover"]["EEE"] and e["rider"] == _FLOOR_RIDER.format(t="EEE")
    assert e["refresh"] is True
    z = pc(read, "ZZZ", "ACT_TODAY")
    assert z["relay_cover"] is None and z["relay_text"] == sw.name_sell(read, "ZZZ")["text"]
    assert z["refresh"] is True
    assert sst.playbook_relay("ZZZ", "Sell", None, None, None, withheld_text=z["relay_text"]) == \
        {"kind": "withheld", "shares": None, "text": z["relay_text"]}
    u = pc(_unread(), "ZZZ", "ACT_TODAY")
    assert u["relay_text"] == sw.text("unread", ticker="ZZZ") and u["refresh"] is True
    o = pc(_offline(), "ZZZ", "ACT_TODAY")
    assert o["relay_text"] is None and o["relay_cover"] is None and o["refresh"] is False
    assert "couldn't be read" in sst.playbook_relay("ZZZ", "Sell", None, None, None)["text"]


# ── 10-13 invariants ────────────────────────────────────────────────────────

@pytest.mark.parametrize("read", _off_head_reads())
@pytest.mark.parametrize("action,why", _HOLDISH)
@pytest.mark.parametrize("t", ["AAA", "EEE", "ZZZ", "CCC", "BBB"])
@pytest.mark.parametrize("frame_ok", [True, False])
def test_10_oq4_hold_stands_off_head_only_beside_a_full_exit(read, action, why, t, frame_ok):
    c = pc(read, t, action, watch_reason=why, frame_ok=frame_ok)
    if c["own"]:
        ns = sw.name_sell(read, t)
        assert ns["state"] == "sells" and ns["entry"]["exit"] is True


@pytest.mark.parametrize("read", [_cur_read()] + _off_head_reads())
@pytest.mark.parametrize("action", _ACTIONS + [None, "BOGUS"])
@pytest.mark.parametrize("t", ["AAA", "EEE", "ZZZ", "CCC", "BBB"])
@pytest.mark.parametrize("why", [None, "stop", "flag"])
@pytest.mark.parametrize("frame_ok", [True, False])
def test_11_12_texts_are_count_free_and_refresh_matches(read, action, t, why, frame_ok):
    c = pc(read, t, action, watch_reason=why, frame_ok=frame_ok)
    for s in _texts(c):
        assert not _BAD.search(s), s
    if c["own"] is False:
        assert isinstance(c["detail"], str) and c["detail"].strip()
    assert c["refresh"] is any(_REFRESH in s for s in _texts(c))


@pytest.mark.parametrize("read", [None, "x", {}, {"book": "x"}, {"book": {"state": "weird"}}, 7])
@pytest.mark.parametrize("t", [None, "", "aaa", 5])
@pytest.mark.parametrize("action", [None, "HOLD", "REDUCE", "ACT_TODAY", 3])
def test_13_never_raises(read, t, action):
    c = pc(read, t, action, watch_reason=object(), frame_ok="yes")
    assert set(c) == _KEYS


# ── 14 playbook_relay(withheld_text=) ───────────────────────────────────────

@pytest.mark.parametrize("cover", [None, {}, {"AAA": {"exit": True, "shares": None}},
                                   {"AAA": {"exit": False, "shares": 3}}])
@pytest.mark.parametrize("outcomes", [None, {}])
def test_14_relay_default_is_head(cover, outcomes):
    assert sst.playbook_relay("AAA", "Sell", cover, None, outcomes, withheld_text=None) == \
        sst.playbook_relay("AAA", "Sell", cover, None, outcomes)
    assert sst.playbook_relay("AAA", "Sell", cover, None, outcomes, withheld_text="") == \
        sst.playbook_relay("AAA", "Sell", cover, None, outcomes)


def test_14_withheld_composite_beats_withheld_text():
    from stock_analyzer.portfolio import WITHHELD_SIGNAL
    r = sst.playbook_relay("AAA", WITHHELD_SIGNAL, None, None, None, withheld_text="No decision on AAA: x")
    assert "composite score is withheld" in r["text"]


# ── 15-16 wiring ────────────────────────────────────────────────────────────

def _fn():
    src = _APP.read_text(encoding="utf-8")
    a = src.index("def _render_holdings_earnings(")
    return src[a:src.index('\nif st.session_state.get("_readonly"):', a)]


def test_15_one_read_no_legacy_sells_no_unverified_caption():
    seg = _fn()
    assert seg.count("_verified_act_today_read()") == 1
    assert "_verified_act_today_sells()" not in seg
    assert 'unverified_caption("catalyst")' not in seg
    assert "stale_withhold.playbook_card(" in seg and "frame_ok=_pb_fc" in seg
    assert "_pb_fc = _frame_current()" in seg
    head = seg.index("#### 📋 Pre-Earnings Playbook")
    btn = seg.index('_render_stale_refresh("cw_playbook")')
    loop = seg.index("for _pb in _playbook:")
    assert head < btn < loop


def test_16_card_wiring_order_and_own_gates():
    seg = _fn()
    assert "act_sell_mention.card_tag(_pb['ticker'], _pbc['tag_sells'])" in seg
    assert '_pb["ticker"], _action, _pbc["line_sells"])' in seg
    info = seg.index("st.info(_pb_sell_line)")
    rider = seg.index('if _pbc["rider"]:')
    assert info < rider
    assert 'withheld_text=_pb_cards[p["ticker"]]["relay_text"]' in seg
    assert '_pb_cards[p["ticker"]]["relay_cover"]' in seg
    assert '_pb_cards[p["ticker"]]["count_reduce"]' in seg
    assert '(_action in ("REDUCE", "EXIT") and _pbc["own"]) or (' in seg
    # the withheld card's text replaces the playbook's own detail (which quotes a size), still masked
    assert '_act_icon = _pbc["icon"] or _act_icon' in seg
    assert '_act_label = _pbc["label"] or _act_label' in seg
    assert 'if not _pbc["own"]:' in seg and '_bclr = "#888"' in seg
    assert 'st.caption(_pbc["rider"])' in seg
    assert '_action == "REDUCE" and _pbc["own"]' in seg
    # review blocking #1: the "Why this matters" lens argues for the card's own call, so it
    # never renders beside a withheld card; the MONITOR exit-at-the-open info likewise
    assert 'if _pb.get("institutional_lens") and _pbc["own"]:' in seg
    mon = seg.index("Re-evaluate after earnings")
    assert '_pbc["own"]' in seg[seg.rindex("if ", 0, mon):mon]
    # `_frame_current()` raising never takes the section down: it fails closed
    fc = seg.index("_pb_fc = _frame_current()")
    assert "try:" in seg[seg.rindex("\n", 0, fc - 20):fc] and "_pb_fc = False" in seg[fc:fc + 160]
    d = seg.index('_pbc["detail"] if _pbc["detail"] is not None else _pb["detail"]')
    m = seg.index("_pb_detail = _mask_plain_usd(_pb_detail)")
    assert d < m

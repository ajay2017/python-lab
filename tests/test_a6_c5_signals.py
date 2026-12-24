"""A6 C5 (lead, failing first; spec c:/tmp/a6_handoff/a6_c5_spec.md, Opus planner 2026-12-24): 📡 Signals
states the calls that still stand after a trade. Card decisions go through one pure wrapper
(`signals_card_decision.decide_read`) over `stale_withhold.relay_input`; the Home-built alert list is filtered
(`signals_page`); no green headline on a changed or unchecked book (`signals_head`); the 🧩 Diversification tab and
the ➕ Add section get a current-book leg (`book_leg`, OQ2 / OQ3); `unverified_caption(..., why=)`.
Owner OQ1-OQ4 as recommended; 12-24 "or on anything else" kept."""
import re

import pytest

from stock_analyzer import act_sell_cover, act_sell_mention, conditional_exit
from stock_analyzer import coord_freshness as cf
from stock_analyzer import signals_card_decision as scd
from stock_analyzer import single_name_decision as snd
from stock_analyzer import stale_withhold as sw
from tests.test_stale_withhold_c1b import (_WATCH_BT, _act, _book, _breach, _read_rows,  # noqa: F401
                                           _row)

_NO_SIZE = re.compile(r"\$|\*\*|\d")
_FLOOR = ("At least this sale; the rest of today's call on {t}: No decision. "
          "🔄 Refresh from Home.")
_REST = "The rest of today's call on {t}: No decision. 🔄 Refresh from Home."


def _card(kind, t, shares=100, weight=19.0):
    return {"type": kind, "ticker": t, "weight": weight, "shares": shares,
            "earnings_days": None, "n_positions": 10, "price": 100.0}


def _view(*items):
    return {"state": "ok", "active": list(items), "resolved": [], "n_active": len(items)}


def _cur(view, why=None):
    return {"view": view, "why": why, "book": _book(sw.CURRENT, frozenset(), frozenset()),
            "partial": None}


def _head_inputs(read):
    v = read.get("view") if isinstance(read, dict) else None
    act = v.get("active") if isinstance(v, dict) else None
    return dict(cover=act_sell_cover.view_sell_cover(v),
                conditional=act_sell_cover.conditional_trim_tickers(v),
                watch_close=conditional_exit.conditional_tickers(act) if isinstance(act, list) else None,
                unread=isinstance(read, dict) and read.get("why") == "stale")


# The CHANGED world used below: BBB touched; AAA exit, EEE partial trim, DDD watch-the-close (untouched);
# BBB a re-decided breach on the republished row; CCC a book-level risk card.
def _changed(touched=frozenset({"BBB"}), sold=frozenset(), extra=()):
    return _read_rows(act=[_act("deterioration_exit", "AAA"), _breach("BBB"),
                           _breach("DDD", bt=_WATCH_BT),
                           _act("deterioration_trim", "EEE", trim_shares=2), _act("risk", "CCC"),
                           *extra],
                      touched=touched, sold=sold,
                      rows={"BBB": _row(shares=6.0), "DDD": _row(shares=4.0)})


# ── decide_read: not CHANGED is byte-identical to HEAD ──────────────────────

_VIEWS = [_view(_act("deterioration_exit", "AAA")),
          _view(_act("deterioration_trim", "AAA", trim_shares=3)),
          _view(),
          _view(_breach("AAA", bt=_WATCH_BT))]


@pytest.mark.parametrize("read", [_cur(v) for v in _VIEWS]
                         + [_cur(None, why="offline"), None, "x",
                            {"view": None, "why": "stale", "book": _book(sw.UNREAD, None, None),
                             "partial": None},
                            {"view": None, "why": "offline", "book": _book(sw.OFFLINE, None, None),
                             "partial": None}])
@pytest.mark.parametrize("kind", ["trim", "review"])
def test_decide_read_off_changed_equals_heads_decide(read, kind):
    act = _card(kind, "AAA")
    assert scd.decide_read(act, read) == scd.decide(act, **_head_inputs(read))


@pytest.mark.parametrize("bad", [None, "x", {"type": "add", "ticker": "AAA"}])
def test_decide_read_ignores_other_cards(bad):
    assert scd.decide_read(bad, _changed()) is None


# ── decide_read on a CHANGED book ────────────────────────────────────────────

@pytest.mark.parametrize("t", ["AAA", "BBB", "CCC", "DDD", "EEE", "ZZZ"])
@pytest.mark.parametrize("kind", ["trim", "review"])
def test_changed_never_reads_none(kind, t):
    d = scd.decide_read(_card(kind, t), _changed())
    assert isinstance(d, dict) and d["state"] != snd.STATE_NONE


def test_changed_relay_with_an_empty_cover_still_never_reads_none(monkeypatch):
    monkeypatch.setattr(sw, "relay_input", lambda read, t, scope: {
        "cover": {}, "conditional": frozenset(), "watch_close": frozenset(), "unread": False,
        "text": None, "rider": None, "held_shares_ok": True, "changed": True})
    for kind in ("trim", "review"):
        d = scd.decide_read(_card(kind, "AAA"), _changed())
        assert d["state"] == snd.STATE_UNREAD and d["refresh"] is True
        assert d["text"] == sw.text("changed", ticker="AAA")
        assert d["sell_button"]["show"] is False


def test_untouched_exit_review_card_sells_with_the_held_shares():
    d = scd.decide_read(_card("review", "AAA", shares=100), _changed())
    assert d["state"] == snd.STATE_ACT_SELLS and d["hold_line"] is None and d["refresh"] is False
    assert d["sell_button"]["show"] is True and d["sell_button"]["shares"] == 100


def test_touched_re_decided_exit_never_prefills_the_pre_trade_shares():
    d = scd.decide_read(_card("review", "BBB", shares=100), _changed())
    assert d["state"] == snd.STATE_ACT_SELLS
    assert d["sell_button"]["shares"] != 100


def test_kept_partial_sale_reads_at_least_with_homes_count_on_the_button():
    d = scd.decide_read(_card("review", "EEE", shares=100), _changed())
    assert d["state"] == snd.STATE_ACT_SELLS
    assert d["hold_line"] == _FLOOR.format(t="EEE") and d["refresh"] is True
    assert d["sell_button"]["shares"] == 2
    assert not _NO_SIZE.search(d["hold_line"])


def test_untouched_watch_the_close_relays_with_the_rest_rider():
    d = scd.decide_read(_card("review", "DDD"), _changed())
    assert d["state"] == snd.STATE_CONDITIONAL
    assert d["hold_line"] == _REST.format(t="DDD") and d["refresh"] is True
    assert d["sell_button"]["show"] is False


def test_touched_watch_the_close_is_no_decision():
    r = _read_rows(act=[_breach("BBB", bt=_WATCH_BT)], rows={"BBB": _row(shares=6.0)})
    d = scd.decide_read(_card("review", "BBB"), r)
    assert d["state"] == snd.STATE_UNREAD and d["refresh"] is True


def test_any_conditional_when_every_name_is_touched_is_no_decision():
    d = scd.decide_read(_card("review", "DDD"), _changed(touched=None, sold=None))
    assert d["state"] == snd.STATE_UNREAD


def test_trim_card_with_only_a_floor_is_no_decision():
    d = scd.decide_read(_card("trim", "EEE"), _changed())
    assert d["state"] == snd.STATE_UNREAD and d["sell_button"]["show"] is False


def test_trim_card_on_an_exit_says_no_separate_trim_and_no_adds_held_line():
    d = scd.decide_read(_card("trim", "AAA", weight=40.0), _changed())
    assert d["state"] == snd.STATE_ACT_SELLS and d["hold_line"] is None


def test_a_sold_name_reads_the_sold_text():
    # EEE was sold since the memo: its pre-trade trim is withheld, so the card reads the sold text.
    r = _changed(touched=frozenset({"BBB", "EEE"}), sold=frozenset({"EEE"}))
    d = scd.decide_read(_card("trim", "EEE"), r)
    assert d["state"] == snd.STATE_UNREAD
    assert "EEE sold since 🏠 Home's last check" in d["text"]


def test_a_partly_sold_name_keeps_its_re_decided_exit():
    # A partial sale counts as "sold"; the exit re-decided on the republished row still stands
    # (hiding it would hide a sell).
    r = _changed(sold=frozenset({"BBB"}))
    d = scd.decide_read(_card("trim", "BBB"), r)
    assert d["state"] == snd.STATE_ACT_SELLS


def test_no_partial_or_a_partial_on_another_book_withholds_every_card():
    r = _changed()
    for read in ({**r, "partial": None}, {**r, "book": _book(sw.CHANGED, frozenset({"QQQ"}))}):
        for t in ("AAA", "EEE", "DDD"):
            assert scd.decide_read(_card("review", t), read)["state"] == snd.STATE_UNREAD


def test_relay_input_never_raises():
    out = sw.relay_input({"book": {"state": sw.CHANGED}, "partial": object()}, object(), "name")
    assert out["changed"] is True and out["unread"] is True and out["cover"] is None
    assert scd.decide_read(_card("review", "AAA"), {"book": 5, "view": object()}) is not None


# ── signals_page ─────────────────────────────────────────────────────────────

def test_signals_page_current_keeps_the_same_alerts_object():
    v = _view(_act("deterioration_exit", "AAA"))
    alerts = [{"ticker": "AAA", "category": "stop"}]
    p = sw.signals_page(_cur(v), alerts)
    assert p["mode"] == "normal" and p["alerts"] is alerts and p["why"] is None
    assert p["sells"] == {"AAA"} and p["line"] is None and p["view"] is v
    off = sw.signals_page(_cur(None, why="offline"), alerts)
    assert off["sells"] is None and off["why"] == "offline" and off["alerts"] is alerts


def test_signals_page_unread_and_offline():
    alerts = [{"ticker": "AAA"}]
    u = sw.signals_page({"view": None, "why": "stale", "book": _book(sw.UNREAD, None, None)}, alerts)
    assert (u["mode"], u["why"], u["sells"], u["alerts"]) == ("unread", "unread", None, alerts)
    for bad in (None, "x", {"book": None}):
        o = sw.signals_page(bad, alerts)
        assert (o["mode"], o["why"], o["sells"]) == ("offline", "offline", None)
        assert o["alerts"] is alerts


def test_signals_page_changed_filters_the_alerts():
    r = _changed()
    alerts = [
        {"ticker": "AAA", "category": "signal"},                    # untouched: stands
        {"ticker": "BBB", "category": "signal"},                    # touched: withheld
        {"ticker": "BBB", "category": "stop", "breached": True},    # touched, definite kept breach: stands
        {"ticker": "DDD", "category": "stop", "breached": True},    # untouched, kept breach: stands
        {"ticker": "EEE", "category": "stop", "breached": True},    # untouched, no kept breach: withheld
        {"ticker": "AAA", "category": "concentration"},             # book-level: withheld
        {"category": "concentration"},                              # withheld
        {"category": "earnings", "text": "x"},                      # ticker-less, touched known: stands
        "junk",                                                     # withheld
    ]
    p = sw.signals_page(r, alerts)
    assert p["mode"] == "changed" and p["why"] == "changed" and p["view"] is r["partial"].kept
    assert p["alerts"] == [alerts[0], alerts[2], alerts[3], alerts[7]]
    assert p["n_alerts_withheld"] == 5
    assert p["sells"] == set(act_sell_cover.view_sell_cover(r["partial"].kept))
    assert p["line"] == sw.summary_act(r)["line"] and "or on anything else" in p["line"]


def test_signals_page_changed_touched_breach_not_definite_is_withheld():
    r = _read_rows(act=[_breach("BBB", bt=_WATCH_BT)], rows={"BBB": _row(shares=6.0)})
    p = sw.signals_page(r, [{"ticker": "BBB", "category": "stop", "breached": True}])
    assert p["alerts"] == [] and p["n_alerts_withheld"] == 1


def test_signals_page_changed_every_name_touched_withholds_tickerless_alerts():
    p = sw.signals_page(_changed(touched=None, sold=None), [{"category": "earnings"}])
    assert p["alerts"] == []


def test_signals_page_changed_without_a_partial():
    r = {**_changed(), "partial": None}
    p = sw.signals_page(r, [{"ticker": "AAA"}, {"ticker": "ZZZ"}])
    assert (p["mode"], p["view"], p["sells"], p["alerts"]) == ("changed", None, None, [])
    assert p["n_alerts_withheld"] == 2 and p["line"] == sw.text("changed")
    assert sw.signals_page(r, "x")["alerts"] == []


# ── signals_head / book_leg / unverified_caption ────────────────────────────

def test_signals_head_steps_down_every_non_act_head_on_a_changed_or_unchecked_page():
    changed = {"mode": "changed", "sells": {"AAA"}}
    unchecked = {"mode": "unread", "sells": None}
    for page in (changed, unchecked):
        for kind in ("clear", "unchecked", "act_elsewhere", "offline"):
            h = {"kind": kind, "text": "t", "note": "n"}
            assert sw.signals_head(h, page) == {"kind": "none", "text": None, "note": "n"}
        for kind in ("act", "attention"):
            h = {"kind": kind, "text": "t", "note": None}
            assert sw.signals_head(h, page) is h
    h = {"kind": "clear", "text": "t", "note": None}
    assert sw.signals_head(h, {"mode": "normal", "sells": set()}) is h
    assert sw.signals_head(object(), changed) == {"kind": "none", "text": None, "note": None}


def test_book_leg():
    n = "diversification"
    assert sw.book_leg(_book(), cf.FRESH, noun=n) == sw.text("changed", noun=n)
    assert sw.book_leg(_book(sw.UNREAD, None, None), cf.FRESH, noun=n) == sw.text("unread", noun=n)
    cur = _book(sw.CURRENT, frozenset(), frozenset())
    assert sw.book_leg(cur, cf.STALE, noun=n) == sw.text("changed", noun=n)
    assert sw.book_leg(cur, cf.FRESH, noun=n) is None
    assert sw.book_leg(cur, "absent", noun=n) is None
    assert sw.book_leg(None, cf.FRESH, noun=n) is None
    assert sw.book_leg(None, cf.STALE, noun=n) == sw.text("changed", noun=n)


def test_unverified_caption_why():
    for surface in ("signals", "catalyst", "risk", "risk_sector", "rebalancer", "analysis"):
        assert act_sell_mention.unverified_caption(surface) == \
            act_sell_mention.unverified_caption(surface, why=None)
    assert act_sell_mention.unverified_caption("signals", why="unread") == \
        "No sell decision: 🏠 Home hasn't checked today's holdings yet. 🔄 Refresh from Home."
    assert act_sell_mention.unverified_caption("signals", why="offline") == sw.text("offline", noun="sell")
    assert act_sell_mention.unverified_caption("signals", why="changed") == sw.text("changed", noun="sell")
    assert act_sell_mention.unverified_caption("risk", "aaa", why="changed") == \
        sw.text("changed", ticker="aaa")


# ── app.py wiring ────────────────────────────────────────────────────────────

def _src():
    import pathlib
    return (pathlib.Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")


def test_app_wiring_pins():
    src = _src()
    i_read = src.index("_sa_read = _verified_act_today_read()")
    i_page = src.index("_sa_page = stale_withhold.signals_page(_sa_read, alert_list)")
    i_off = src.index("if _sa_offline:", i_read)
    assert i_read < i_page < i_off
    assert src.index('alert_list = _sa_page["alerts"]') < src.index("split_alert_levels(", i_page)
    i_dec = src.index("_sa_head = signals_headline.decide(", i_page)
    i_sh = src.index("_sa_head = stale_withhold.signals_head(_sa_head, _sa_page)", i_page)
    assert i_dec < i_sh < src.index("act_sell_mention.signals_headline(", i_page)
    assert 'st.warning(_sa_page["line"])' in src
    # No green "no alerts" beside the withheld line, nor beside "No sell decision" (sells unread).
    i_ch = src.index('elif not alert_list and (_sa_page["mode"] == "changed" or _sa_sells is None):')
    assert i_ch < src.index("elif not alert_list:", i_ch)
    assert 'unverified_caption("signals")' not in src
    assert src.count("signals_card_decision.decide_read(act, _sa_read)") == 1
    assert "signals_card_decision.decide(" not in src
    for gone in ("_sa_cover", "_sa_unread", "_sa_wclose"):
        assert gone not in src, gone
    assert '"_div_recs_cache"), noun="diversification")' in src
    assert '"_port_risk_cache"), noun="buy")' in src
    for name in ("_sa_memo_state", "_sa_div_memo_state"):
        i = src.index(f"{name} = home_currency.memo_state(")
        assert "live_sig=_live_book_sig()" in src[i:i + 300], name

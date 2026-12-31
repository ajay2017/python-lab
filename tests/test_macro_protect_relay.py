"""Q8 (owner 2026-12-30): the 📅 Pre-Event Playbook sizes no sale; each position's line relays
🏠 Act Today's call on that name, or states "No decision" when Act Today can't be read.

Spec: c:/tmp/lane_c/dc_phase1/q8_protect_spec.md (v1.1 FOLD wins over sections 1-8).
Pure module under test: `stock_analyzer.macro_protect_relay` (`line`, `relay_playbooks`).
app.py is never imported (no test does); its wiring is pinned by source / AST at the bottom.
"""
from __future__ import annotations

import ast
import copy
import re
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import constants as C
from stock_analyzer import macro_playbook as mp
from stock_analyzer import macro_protect_relay as mpr
from stock_analyzer import stale_withhold as sw
from stock_analyzer import stop_breach_timing as sbt
from stock_analyzer.macro_release import released_text
from stock_analyzer.market_time import ET

pytestmark = pytest.mark.fast

_REFRESH = "🔄 Refresh from Home."
_SELL_RE = re.compile(r"(?i)\bsell\s+(?:\d|all\b)")
_PRODUCER = "PRODUCER DETAIL"
_ACTIONS = ("PROTECT", "WATCH", "HOLD", "OPPORTUNITY")


# ── fixtures ─────────────────────────────────────────────────────────────────
def _book(state=sw.CURRENT, touched=frozenset(), sold=frozenset()):
    return {"state": state, "touched": touched, "sold": sold, "built_at": "10:05"}


def _cur(*items, state=sw.CURRENT, touched=frozenset(), sold=frozenset()):
    return {"view": {"state": "act", "active": list(items), "aware": []},
            "book": _book(state, touched, sold), "partial": None}


_VK = {"port_df_enriched": None, "live_prices": None, "margin_pct": 1.0}


def _brief(act=(), review=()):
    return {"act_today": list(act), "review_list": list(review), "grow_today": {}}


def _changed(act=(), review=(), touched=frozenset({"BBB"}), sold=frozenset()):
    bk = _book(sw.CHANGED, touched, sold)
    pr = sw.build_partial(_brief(act, review), bk, frame_rows={}, frame_current=True,
                          view_kwargs=_VK)
    return {"view": None, "book": bk, "partial": pr}


def _unread():
    return {"view": None, "book": _book(sw.UNREAD, None, None), "partial": None}


def _offline_book():
    return {"view": None, "book": _book(sw.OFFLINE, None, None), "partial": None}


def _trim(t, n=3):
    return {"kind": "deterioration_trim", "ticker": t, "priority": "high", "trim_shares": n}


def _trim_nocount(t):
    return {"kind": "deterioration_trim", "ticker": t, "priority": "high"}


def _exit(t):
    return {"kind": "deterioration_exit", "ticker": t, "priority": "high"}


def _macro_trim(t, n=3):
    return {"ticker": None, "priority": "medium",
            "action": {"type": "PROTECTIVE_TRIM", "trim_ticker": t, "trim_shares": n}}


def _broad_macro_watch():
    return {"kind": "macro", "ticker": None, "priority": "medium",
            "action": "Hold through the print"}


def _decide(now, *, last_close, last_session, stop=100.0):
    return sbt.decide(now, stop=stop, last_close=last_close, last_session=last_session,
                      stop_type="Auto", auto_stop=stop, stop_since="2026-01-05")


_WATCH_TIMING = _decide(datetime(2026, 12, 15, 10, 30, tzinfo=ET), last_close=105.0,
                        last_session="2026-12-14")


def _watch_close(t):
    return {"kind": "stop_breach", "ticker": t, "shares": 10, "priority": "critical",
            "breach_timing": _WATCH_TIMING}


def _cond_sell_exit(t):
    return {"kind": "sell_signal_exit", "ticker": t, "action": "SELL — before earnings",
            "report_conditional": True, "priority": "high"}


def _cond_sell_trim(t):
    return {"kind": "sell_signal", "ticker": t, "report_conditional": True,
            "trim_shares": 0, "priority": "high"}


def _cond_earnings(t):
    return {"ticker": t, "priority": "medium",
            "action": {"type": "TRIM_TO_TARGET", "trim_shares": 2, "report_conditional": True}}


def _pos(t, action="PROTECT", detail=_PRODUCER):
    return {"ticker": t, "action": action, "detail": detail}


def _pb(*positions, released=False, event="Non-Farm Payrolls"):
    return {"event": event, "released": released, "positions": [dict(p) for p in positions]}


def _one(read, t, action="PROTECT", released=False, detail=_PRODUCER):
    out = mpr.relay_playbooks([_pb(_pos(t, action, detail), released=released)], read)
    return out["playbooks"][0]["positions"][0]["detail"], out["refresh"]


def _sale(t, n):
    return f"🏠 Act Today: sell {n} {'share' if n == 1 else 'shares'} of {t}; see its card on 🏠 Home."


def _none(t):
    return f"🏠 Act Today has no sale of {t}: any sale before the release is its call."


def _close(t):
    return f"🏠 Act Today: watch the close on {t}; see its card on 🏠 Home."


def _report(t):
    return (f"🏠 Act Today: a sale of {t} that applies only if it hasn't reported yet; "
            "see its card on 🏠 Home.")


# ── R1-R3 the SALE relay ──────────────────────────────────────────────────────
def test_r1_protect_sold_partial_is_a_sale_relay():
    d, refresh = _one(_cur(_trim("NVDA", 3)), "NVDA")
    assert d == _sale("NVDA", 3)
    assert refresh is False
    assert "50%" not in d and "Reduce" not in d and "today" not in d


def test_r1_one_share_is_singular():
    assert _one(_cur(_trim("NVDA", 1)), "NVDA")[0] == _sale("NVDA", 1)


def test_r2_protect_exit_reads_sell_all():
    d, _ = _one(_cur(_exit("NVDA")), "NVDA")
    assert d == "🏠 Act Today: sell all of NVDA; see its card on 🏠 Home."


def test_r3_unknown_size_reads_sells_part():
    d, _ = _one(_cur(_trim_nocount("NVDA")), "NVDA")
    assert d == "🏠 Act Today sells part of NVDA; see its card on 🏠 Home for the size."


# ── R4 macro PROTECTIVE_TRIM, R5 none, R6 close ───────────────────────────────
def test_r4_macro_protective_trim_relays_for_its_trim_ticker_only():
    read = _cur(_macro_trim("NVDA", 3))
    assert _one(read, "NVDA")[0] == _sale("NVDA", 3)
    assert _one(read, "AMD")[0] == _none("AMD")


def test_r5_protect_current_not_sold_is_the_none_relay():
    d, refresh = _one(_cur(), "NVDA")
    assert d == _none("NVDA") and refresh is False


def test_r6_conditional_stop_breach_reads_watch_the_close():
    d, refresh = _one(_cur(_watch_close("NVDA")), "NVDA")
    assert d == _close("NVDA") and refresh is False


@pytest.mark.parametrize("make", [_cond_sell_exit, _cond_sell_trim, _cond_earnings])
@pytest.mark.parametrize("action", _ACTIONS)
def test_r6b_report_day_conditional_reads_the_report_day_line(make, action):
    d, refresh = _one(_cur(make("NVDA")), "NVDA", action)
    assert d == _report("NVDA") and refresh is False
    assert "Hold current position" not in d and "no sale of" not in d


@pytest.mark.parametrize("action", _ACTIONS)
def test_r6_watch_the_close_applies_to_every_action(action):
    assert _one(_cur(_watch_close("NVDA")), "NVDA", action)[0] == _close("NVDA")


def test_r6b_watch_the_close_wins_over_the_report_day_line():
    read = _cur(_cond_earnings("NVDA"), _watch_close("NVDA"))
    assert _one(read, "NVDA")[0] == _close("NVDA")


@pytest.mark.parametrize("cond", [_watch_close, _cond_sell_exit, _cond_sell_trim, _cond_earnings])
def test_r6c_a_definite_sale_beats_a_conditional_item_on_the_same_name(cond):
    read = _cur(cond("NVDA"), _trim("NVDA", 4))
    assert _one(read, "NVDA")[0] == _sale("NVDA", 4)


def test_conditional_on_another_name_does_not_leak():
    assert _one(_cur(_watch_close("AMD")), "NVDA")[0] == _none("NVDA")


# ── R7 every no-decision state ────────────────────────────────────────────────
def _expect_nd(read, t):
    a = sw.name_sell(read, t)
    return a["text"], (_REFRESH in a["text"])


@pytest.mark.parametrize("name,read,state", [
    ("none-read", None, "offline"),
    ("non-dict", "x", "offline"),
    ("offline", _offline_book(), "offline"),
    ("unread", _unread(), "unread"),
    ("changed-touched", _changed(act=[_exit("BBB")], touched=frozenset({"NVDA"})), "withheld"),
    ("changed-untouched-none", _changed(), "withheld"),
])
def test_r7_no_decision_states_read_the_house_text(name, read, state):
    d, refresh = _one(read, "NVDA")
    if state == "offline":
        assert d == sw.text("offline", ticker="NVDA")
        assert refresh is False
    elif state == "unread":
        assert d == sw.text("unread", ticker="NVDA")
        assert refresh is True
    else:
        assert d == sw.text("changed", ticker="NVDA")
        assert refresh is True
    assert (_REFRESH in d) is refresh


def test_r7_changed_and_sold_names_the_sale():
    read = _changed(touched=frozenset({"NVDA"}), sold=frozenset({"NVDA"}))
    d, refresh = _one(read, "NVDA")
    assert "NVDA sold since" in d and refresh is True


def test_r7_changed_untouched_kept_sale_reads_the_floor_text_verbatim():
    read = _changed(act=[_trim("NVDA", 5)])
    ans = sw.name_sell(read, "NVDA")
    assert ans["state"] == "sells" and ans["entry"].get("floor") is True
    d, refresh = _one(read, "NVDA")
    assert d == ans["text"] and refresh is True
    assert "sells at least 5 shares of NVDA" in d


def test_r7_changed_untouched_kept_exit_is_a_sale_relay():
    read = _changed(act=[_exit("NVDA")])
    assert _one(read, "NVDA")[0] == "🏠 Act Today: sell all of NVDA; see its card on 🏠 Home."


def test_offline_text_names_the_ticker_not_the_ticker_less_text():
    d, _ = _one(None, "NVDA")
    assert d.startswith("No decision on NVDA today:")
    assert d != sw.text("offline")


# ── R8 WATCH / HOLD ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("action", ["WATCH", "HOLD"])
def test_r8_watch_hold_beside_a_sale_relays_the_sale(action):
    d, _ = _one(_cur(_trim("NVDA", 3)), "NVDA", action, detail="Hold current position.")
    assert d == _sale("NVDA", 3) and "Hold current position" not in d


@pytest.mark.parametrize("action", ["WATCH", "HOLD"])
def test_r8_watch_hold_with_no_sale_keeps_the_producer_detail(action):
    assert _one(_cur(), "NVDA", action, detail="Hold current position.")[0] == "Hold current position."


@pytest.mark.parametrize("action", ["WATCH", "HOLD"])
@pytest.mark.parametrize("read,reason", [
    (None, "offline"), (_offline_book(), "offline"), (_unread(), "unread"), (_changed(), "changed"),
])
def test_r8_watch_hold_never_say_hold_without_a_read(action, read, reason):
    d, _ = _one(read, "NVDA", action, detail="Hold current position.")
    assert d == sw.text(reason, ticker="NVDA")
    assert "Hold current position" not in d


# ── R9 OPPORTUNITY ────────────────────────────────────────────────────────────
def test_r9_opportunity_beside_a_sale_relays_it():
    assert _one(_cur(_trim("NVDA", 2)), "NVDA", "OPPORTUNITY")[0] == _sale("NVDA", 2)


@pytest.mark.parametrize("read", [_cur(), None, _offline_book(), _unread(), _changed()])
def test_r9_opportunity_otherwise_keeps_the_producer_detail(read):
    d, refresh = _one(read, "NVDA", "OPPORTUNITY")
    assert d == _PRODUCER and refresh is False


# ── R10 released ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("action", _ACTIONS)
@pytest.mark.parametrize("read", [
    _cur(_trim("NVDA", 3)), _cur(), _cur(_watch_close("NVDA")), None, _offline_book(),
    _unread(), _changed(act=[_trim("NVDA", 5)]), _changed(),
])
def test_r10_released_keeps_the_producer_detail(action, read):
    d, refresh = _one(read, "NVDA", action, released=True)
    assert d == _PRODUCER and refresh is False


# ── R11 ticker normalization ──────────────────────────────────────────────────
def test_r11_position_ticker_is_stripped_and_upper_cased():
    assert _one(_cur(_trim("NVDA", 3)), " nvda ")[0] == _sale("NVDA", 3)


def test_r11_lower_case_item_ticker_still_matches_the_conditional_branch():
    assert _one(_cur(_watch_close("nvda")), " NVDA ")[0] == _close("NVDA")
    assert _one(_cur(_cond_earnings("nvda")), " NVDA ")[0] == _report("NVDA")


# ── R12 never raises, fails closed ────────────────────────────────────────────
@pytest.mark.parametrize("read", [
    "x", 5, [], {}, {"book": "x"}, {"book": _book(), "view": "x"},
    {"book": _book(), "view": {"state": "act"}, "partial": None},
    {"book": {"state": "weird"}, "view": None},
])
def test_r12_a_bad_read_never_raises(read):
    out = mpr.relay_playbooks([_pb(_pos("NVDA"), _pos("AMD", "WATCH"))], read)
    assert isinstance(out["playbooks"][0]["positions"][0]["detail"], str)
    assert isinstance(out["refresh"], bool)


def test_r12_a_non_dict_position_or_playbook_is_kept_and_nothing_raises():
    pbs = [_pb(_pos("NVDA")), "junk", None]
    pbs[0]["positions"].extend(["bad", None, 7])
    out = mpr.relay_playbooks(pbs, _cur())
    assert out["playbooks"][1:] == ["junk", None]
    assert out["playbooks"][0]["positions"][1:] == ["bad", None, 7]


@pytest.mark.parametrize("action", ["PROTECT", "WATCH", "HOLD"])
def test_r12_ticker_none_or_empty_fails_closed(action):
    for t in (None, "", "   "):
        out = mpr.relay_playbooks([_pb({"ticker": t, "action": action, "detail": _PRODUCER})],
                                  _cur())
        d = out["playbooks"][0]["positions"][0]["detail"]
        assert d == sw.text("offline", ticker=None)
        assert not _SELL_RE.search(d)


def test_r12_a_non_list_playbooks_input_never_raises():
    for bad in (None, "x", 5, {}):
        out = mpr.relay_playbooks(bad, _cur())
        assert out["refresh"] is False


@pytest.mark.parametrize("action,expect_offline", [
    ("PROTECT", True), ("WATCH", True), ("HOLD", True), ("OPPORTUNITY", False)])
def test_r12_name_sell_raising_fails_closed_for_protect_watch_hold(monkeypatch, action,
                                                                    expect_offline):
    def _boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(mpr.stale_withhold, "name_sell", _boom)
    d, refresh = _one(_cur(_trim("NVDA", 3)), "NVDA", action, detail="Hold current position.")
    if expect_offline:
        assert d == sw.text("offline", ticker="NVDA") and "Hold current position" not in d
    else:
        assert d == "Hold current position."
    assert refresh is False


def test_r12_line_never_raises_on_garbage():
    for ans in (None, "x", {}, {"state": "sells", "entry": "bad"}, {"state": None}):
        out = mpr.line(ans, "PROTECT", released=False, producer_detail=_PRODUCER,
                       ticker="NVDA", view_active="nope")
        assert set(out) == {"detail", "state", "refresh"} and isinstance(out["detail"], str)
        assert not _SELL_RE.search(out["detail"])


# ── R13 one name_sell call per ticker, no mutation ────────────────────────────
def test_r13_one_name_sell_per_distinct_ticker_across_events(monkeypatch):
    calls = []
    real = mpr.stale_withhold.name_sell

    def _count(read, t):
        calls.append(t)
        return real(read, t)
    monkeypatch.setattr(mpr.stale_withhold, "name_sell", _count)
    pbs = [_pb(_pos("NVDA"), _pos("AMD", "WATCH")), _pb(_pos(" nvda "), _pos("AMD", "HOLD"))]
    mpr.relay_playbooks(pbs, _cur(_trim("NVDA", 3)))
    assert sorted(calls) == ["AMD", "NVDA"]


def test_r13_the_input_is_not_mutated():
    pbs = [_pb(_pos("NVDA"), _pos("AMD", "WATCH")), _pb(_pos("NVDA"), released=True)]
    snap = copy.deepcopy(pbs)
    out = mpr.relay_playbooks(pbs, _cur(_trim("NVDA", 3)))
    assert pbs == snap
    assert out["playbooks"][0] is not pbs[0]
    assert out["playbooks"][0]["positions"][0]["detail"] == _sale("NVDA", 3)


# ── invariants I1-I3 ──────────────────────────────────────────────────────────
_READS = {
    "sold": _cur(_trim("NVDA", 3)), "exit": _cur(_exit("NVDA")),
    "nocount": _cur(_trim_nocount("NVDA")), "none": _cur(), "close": _cur(_watch_close("NVDA")),
    "report": _cur(_cond_earnings("NVDA")), "macro": _cur(_macro_trim("NVDA", 2)),
    "unread": _unread(), "offline": _offline_book(), "none-read": None,
    "changed": _changed(), "floor": _changed(act=[_trim("NVDA", 5)]),
    "changed-exit": _changed(act=[_exit("NVDA")]),
    "touched-sold": _changed(touched=frozenset({"NVDA"}), sold=frozenset({"NVDA"})),
}


@pytest.mark.parametrize("key", sorted(_READS))
@pytest.mark.parametrize("action", _ACTIONS)
def test_invariants_i1_i2_i3(key, action):
    read = _READS[key]
    state = sw.name_sell(read, "NVDA")["state"]
    d, refresh = _one(read, "NVDA", action)
    if state != "sells":
        assert not _SELL_RE.search(d), (key, action, d)        # I1
    assert not any(ch in d for ch in "$<>") and "**" not in d  # I2
    assert refresh is (_REFRESH in d)                          # I3


# ── time-context matrix T1-T10 (spec section 3) ───────────────────────────────
_NFP = "Non-Farm Payrolls"
_CPI = "CPI Inflation"


def _port():
    rows = []
    for t, sig in (("XYZ", "Sell"), ("UVW", "Sell"), ("HLD", "Hold")):
        rows.append({"Ticker": t, "Sector": "Semiconductors", "Weight (%)": 5.0, "Score": 60.0,
                     "Signal": sig, "P&L (%)": 0.0, "Shares": 100, "Price": 50.0,
                     "Market Value": 5000.0})
    return pd.DataFrame(rows)


def _build(monkeypatch, today, now, ev_date, name=_NFP, time_et="08:30"):
    monkeypatch.setattr(mp, "today_et", lambda: today)
    ev = {"event": name, "date": ev_date, "impact": "HIGH", "time_et": time_et}
    return mp.build_event_playbooks([ev], _port(), 15000.0, now=now)


def _et(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=ET)


def _details(pbs):
    return {p["ticker"]: p["detail"] for p in pbs["playbooks"][0]["positions"]}


def _prot(pbs):
    return [p for p in pbs["playbooks"][0]["positions"] if p["action"] == "PROTECT"]


@pytest.mark.parametrize("today,now", [
    (date(2027, 1, 1), _et(2027, 1, 1, 10, 0)),    # T1 holiday, expander auto-opens
    (date(2027, 1, 2), _et(2027, 1, 2, 12, 0)),    # T2 Saturday
    (date(2027, 1, 3), _et(2027, 1, 3, 12, 0)),    # T2 Sunday
    (date(2027, 1, 7), _et(2027, 1, 7, 17, 0)),    # T4 after hours
    (date(2027, 1, 8), _et(2027, 1, 8, 8, 29)),    # T5 before the release
])
def test_t1_t2_t4_t5_current_not_sold_reads_none(monkeypatch, today, now):
    pbs = _build(monkeypatch, today, now, date(2027, 1, 8))
    out = mpr.relay_playbooks(pbs, _cur())
    assert len(_prot(out)) == 2
    for p in _prot(out):
        assert p["detail"] == _none(p["ticker"])
        assert not _SELL_RE.search(p["detail"])
    assert out["refresh"] is False


def test_t1_a_memo_from_yesterday_reads_unread_with_refresh(monkeypatch):
    pbs = _build(monkeypatch, date(2027, 1, 1), _et(2027, 1, 1, 10, 0), date(2027, 1, 8))
    out = mpr.relay_playbooks(pbs, _unread())
    for p in _prot(out):
        assert p["detail"] == sw.text("unread", ticker=p["ticker"])
        assert not _SELL_RE.search(p["detail"])
    assert out["refresh"] is True


@pytest.mark.parametrize("today,now,ev_date,ev", [
    (date(2027, 1, 5), _et(2027, 1, 5, 9, 45), date(2027, 1, 8), _NFP),     # T3
    (date(2027, 1, 7), _et(2027, 1, 7, 17, 0), date(2027, 1, 8), _NFP),     # T4
    (date(2027, 1, 10), _et(2027, 1, 10, 12, 0), date(2027, 1, 13), _CPI),  # T7 Sunday
])
def test_t3_t4_t7_a_macro_trim_relays_and_the_rest_read_none(monkeypatch, today, now, ev_date, ev):
    pbs = _build(monkeypatch, today, now, ev_date, name=ev)
    out = mpr.relay_playbooks(pbs, _cur(_macro_trim("XYZ", 3)))
    d = _details(out)
    assert d["XYZ"] == _sale("XYZ", 3) and "today" not in d["XYZ"]
    assert d["UVW"] == _none("UVW")
    assert d["HLD"].startswith("Hold current position")      # a HOLD with no sale: producer text


@pytest.mark.parametrize("today,now,ev_date,ev", [
    (date(2027, 1, 5), _et(2027, 1, 5, 9, 45), date(2027, 1, 8), _NFP),
    (date(2027, 1, 10), _et(2027, 1, 10, 12, 0), date(2027, 1, 13), _CPI),
])
def test_t3_t7_a_broad_watch_item_reads_none_for_every_name(monkeypatch, today, now, ev_date, ev):
    pbs = _build(monkeypatch, today, now, ev_date, name=ev)
    out = mpr.relay_playbooks(pbs, _cur(_broad_macro_watch()))
    for p in _prot(out):
        assert p["detail"] == _none(p["ticker"])


def test_t5_only_a_hold_through_the_print_card_reads_none(monkeypatch):
    pbs = _build(monkeypatch, date(2027, 1, 8), _et(2027, 1, 8, 8, 29), date(2027, 1, 8))
    assert pbs[0]["days_until"] == 0 and pbs[0]["released"] is False
    out = mpr.relay_playbooks(pbs, _cur(_broad_macro_watch()))
    for p in _prot(out):
        assert p["detail"] == _none(p["ticker"])


@pytest.mark.parametrize("read", [
    _cur(_trim("XYZ", 3)), _cur(), None, _unread(), _offline_book(), _changed(),
])
def test_t6_released_every_detail_is_the_released_text(monkeypatch, read):
    pbs = _build(monkeypatch, date(2027, 1, 8), _et(2027, 1, 8, 8, 31), date(2027, 1, 8))
    assert pbs[0]["released"] is True
    out = mpr.relay_playbooks(pbs, read)
    for p in out["playbooks"][0]["positions"]:
        assert p["detail"] == released_text("08:30")
    assert out["refresh"] is False


def test_t8_a_build_from_before_midnight_reads_unread(monkeypatch):
    pbs = _build(monkeypatch, date(2027, 1, 5), _et(2027, 1, 5, 0, 5), date(2027, 1, 8))
    out = mpr.relay_playbooks(pbs, _unread())
    for p in _prot(out):
        assert p["detail"] == sw.text("unread", ticker=p["ticker"])
    assert out["refresh"] is True


def test_t9_a_trade_after_the_build_never_reads_none(monkeypatch):
    pbs = _build(monkeypatch, date(2027, 1, 5), _et(2027, 1, 5, 11, 0), date(2027, 1, 8))
    # XYZ was sold after Home's build; UVW is untouched with a kept partial sale
    read = _changed(act=[_trim("UVW", 5)], touched=frozenset({"XYZ"}), sold=frozenset({"XYZ"}))
    d = _details(mpr.relay_playbooks(pbs, read))
    assert "XYZ sold since" in d["XYZ"]
    assert d["UVW"] == sw.name_sell(read, "UVW")["text"]
    # an untouched name with no kept sale reads withheld, never none
    read2 = _changed(touched=frozenset({"XYZ"}), sold=frozenset())
    d2 = _details(mpr.relay_playbooks(pbs, read2))
    assert d2["UVW"] == sw.text("changed", ticker="UVW")
    assert "no sale of" not in d2["UVW"]


def test_t10_dst_day_relays_then_is_released(monkeypatch):
    ev = date(2027, 3, 15)
    before = _build(monkeypatch, date(2027, 3, 14), _et(2027, 3, 14, 23, 0), ev)
    assert before[0]["days_until"] == 1 and before[0]["released"] is False
    out = mpr.relay_playbooks(before, _cur(_macro_trim("XYZ", 2)))
    assert _details(out)["XYZ"] == _sale("XYZ", 2)
    after = _build(monkeypatch, date(2027, 3, 15), _et(2027, 3, 15, 8, 31), ev)
    assert after[0]["released"] is True
    out2 = mpr.relay_playbooks(after, _cur(_macro_trim("XYZ", 2)))
    for p in out2["playbooks"][0]["positions"]:
        assert p["detail"] == released_text("08:30")


# ── producer-side: no verdict in the rationale, no sized sale, the constant is gone ──
_BANNED = ("mandate", "justifies reducing", "regardless of conviction", "limited upside",
           "worst combination", "No action needed", "No pre-event action required",
           "acceptable at current size")


def _rrow(**o):
    r = {"Ticker": "XYZ", "Sector": "Financials", "Weight (%)": 5.0, "Score": 60.0,
         "Signal": "Hold", "P&L (%)": 0.0, "Shares": 100, "Price": 50.0, "Market Value": 5000.0}
    r.update(o)
    return r


@pytest.mark.parametrize("row,action", [
    (_rrow(Signal="Sell"), "PROTECT"),
    (_rrow(Score=30.0), "PROTECT"),
    (_rrow(**{"Weight (%)": 20.0}), "PROTECT"),
    (_rrow(**{"P&L (%)": -30.0}), "PROTECT"),
    (_rrow(), "WATCH"),
    (_rrow(Sector="Defense"), "HOLD"),
    (_rrow(), "HOLD"),
])
def test_rationale_carries_no_verdict(row, action):
    text = mp._build_rationale(row, _NFP, action)
    for phrase in _BANNED:
        assert phrase.lower() not in text.lower(), (action, phrase)


def test_rationale_facts_are_kept():
    t = mp._build_rationale(_rrow(Ticker="OXY", Signal="Sell"), _NFP, "PROTECT")
    assert "OXY" in t and "Sell signal" in t
    t = mp._build_rationale(_rrow(Ticker="OXY", **{"Weight (%)": 20.0}), _NFP, "PROTECT")
    assert "20.0%" in t      # .1f: 18.0-18.49% must not read "18%" beside "above 18%"
    assert f"{C.SINGLE_NAME_CEILING:.0f}%" in t and f"{C.SINGLE_NAME_TRIM_TRIGGER:.0f}%" in t
    assert "🏠 Act Today trims a name back to" in t


def test_watch_rationale_points_to_post_event_results_without_promising_an_outcome():
    t = mp._build_rationale(_rrow(Ticker="AAPL", Score=58.0, **{"Weight (%)": 9.0}), _NFP, "WATCH")
    assert "After the release, see 📊 Post-Event Results." in t
    assert "shows that outcome" not in t and "once the number drops" not in t


def test_protect_producer_default_is_the_fail_closed_line():
    d = mp._action_detail(_rrow(Ticker="xyz "), _NFP, "PROTECT")
    assert d == ("No decision on XYZ here: any sale before the release is 🏠 Act Today's call. "
                 "Open 🏠 Home.")
    d0 = mp._action_detail(_rrow(Ticker=""), _NFP, "PROTECT")
    assert d0.startswith("No decision here:")


def test_the_playbook_module_sizes_no_sale():
    src = Path(mp.__file__).read_text(encoding="utf-8")
    for gone in ("fraction_trim_shares", "shares_to_trim", "MACRO_PROTECT_HALF_TRIM_PCT",
                 "Reduce {", "sell {trim_sh"):
        assert gone not in src, gone


def test_the_half_trim_constant_is_removed():
    assert not hasattr(C, "MACRO_PROTECT_HALF_TRIM_PCT")


# ── app wiring (render-only; app.py is a suite input) ─────────────────────────────────
_APP = Path(__file__).parent.parent / "app.py"
_SRC = _APP.read_text(encoding="utf-8")
_LINES = _SRC.splitlines()
_START = next(i for i, ln in enumerate(_LINES) if ln.startswith('elif page == "📅 Economic Calendar":'))
_END = next(i for i, ln in enumerate(_LINES) if i > _START and ln.startswith("elif page == "))
_PAGE = "\n".join(_LINES[_START:_END])


def test_app_imports_the_relay_module():
    assert re.search(r"from stock_analyzer import macro_protect_relay\b", _SRC)


def test_the_playbook_tab_relays_after_building_and_draws_the_refresh_button():
    i = _PAGE.index("build_event_playbooks(")
    j = _PAGE.index("macro_protect_relay.relay_playbooks(")
    assert i < j
    assert "_verified_act_today_read()" in _PAGE[j:j + 120]      # the read is the relay's argument
    assert '_render_stale_refresh("ec_playbook")' in _PAGE[j:]
    k = _PAGE.index("for _pb in _playbooks:")
    assert j < k                                   # relayed before the first line is drawn


def test_the_playbook_tab_states_no_action_needed_delta_or_actions_title():
    assert "action needed" not in _PAGE
    assert "Pre-Event Actions" not in _PAGE
    assert "⚡ Pre-Event Positions — " in _PAGE


def test_the_figure_page_stays_a_figure_surface():
    assert "ec" in sw._FIGURE_SURFACES and "ec" not in sw.DECISION_SURFACES

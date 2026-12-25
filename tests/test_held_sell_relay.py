"""PerfDiagSellZoneEitherOr C1 (docs/plans/perf-diag-sell-relay.md, owner 2026-12-24 OQ1 / NQ1 /
NQ2): `held_sell_relay.decide` states one decision per held name, relayed from 🏠 Act Today.

State plus key phrases, never lane A's exact `signals_card_decision` texts (the base's own
sentences may be re-worded); the sentences this module owns are pinned.
"""
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import held_sell_relay as hsr
from stock_analyzer import session_phase
from stock_analyzer import sell_signal_trim
from stock_analyzer import stop_breach_timing as sbt
from stock_analyzer import stale_withhold as sw
from stock_analyzer.analysis_verdict_line import BREACHED_DEFAULT
from stock_analyzer.portfolio import WITHHELD_SIGNAL
from tests.test_stale_withhold_c1b import _WATCH_BT, _act, _book, _breach, _read_rows, _row

pytestmark = pytest.mark.fast

_NO_SIZE = re.compile(r"\$|\*\*|\d")
_BANNED = ("Trim 4", "reduce", "Exit or", "Redeploy", "Rotat", "Consider", "Hold the rest")


def _cur(*items, brief=None, view_state="ok"):
    return {"view": {"state": view_state, "active": list(items), "resolved": [],
                     "n_active": len(items)},
            "brief": brief, "why": None,
            "book": _book(sw.CURRENT, frozenset(), frozenset()), "partial": None}


def _cur_no_view():
    return {"view": None, "brief": None, "why": "offline",
            "book": _book(sw.CURRENT, frozenset(), frozenset()), "partial": None}


def _unread():
    return {"view": None, "brief": None, "why": "stale",
            "book": _book(sw.UNREAD, None, None), "partial": None}


def _outs(**by_ticker):
    return {"sell_signal_outcomes": by_ticker}


def _changed(touched=frozenset({"BBB"})):
    return _read_rows(act=[_act("deterioration_exit", "AAA"), _breach("BBB"),
                           _breach("DDD", bt=_WATCH_BT),
                           _act("deterioration_trim", "EEE", trim_shares=2),
                           _act("risk", "CCC")],
                      touched=touched, sold=frozenset(),
                      rows={"BBB": _row(shares=6.0), "DDD": _row(shares=4.0)})


# ── 1. a read that is None ───────────────────────────────────────────────────

def test_read_none_is_no_decision():
    d = hsr.decide(None, "AAA", "Hold")
    assert d["state"] == hsr.NO_DECISION
    assert "No sell today" not in d["text"]


# ── 2 (A2). a read that can't be decided never reads "No sell today" ─────────

def test_unread_memo_from_another_day_is_no_decision_with_refresh():
    d = hsr.decide(_unread(), "AAA", "Hold")
    assert d["state"] == hsr.NO_DECISION and d["refresh"] is True
    assert "No sell today" not in d["text"]


def test_current_book_with_no_view_is_couldnt_run_never_no_sell_today():
    d = hsr.decide(_cur_no_view(), "AAA", "Hold")
    assert d["state"] == hsr.NO_DECISION
    assert "couldn't run" in d["text"]
    assert "No sell today" not in d["text"]


# ── 3. each kind of sale ──────────────────────────────────────────────────────

@pytest.mark.parametrize("item", [
    _act("deterioration_exit", "AAA"),
    _act("deterioration_trim", "AAA", trim_shares=3),
    _act("risk_off_derisk", "AAA"),
    _act("sell_signal", "AAA", trim_shares=2),
    _breach("AAA"),
])
def test_each_sale_kind_is_sells(item):
    d = hsr.decide(_cur(item), "AAA", "Hold")
    assert d["state"] == hsr.SELLS
    assert "AAA" in d["text"]


# ── 4. a report-day conditional ──────────────────────────────────────────────

@pytest.mark.parametrize("item", [
    _act("sell_signal_exit", "AAA", report_conditional=True),
    _act("sell_signal", "AAA", report_conditional=True, trim_shares=2),
])
def test_report_day_conditional_states_the_one_conditional_sentence(item):
    d = hsr.decide(_cur(item), "AAA", "Strong Sell")
    assert d["state"] == hsr.CONDITIONAL
    assert d["text"] == hsr.report_day_conditional_text("AAA")
    assert "hasn't reported yet" in d["text"] and "No sell yet" not in d["text"]


def test_report_day_sentence_is_one_function_and_upper_cases():
    assert hsr.report_day_conditional_text(" aaa ") == hsr.report_day_conditional_text("AAA")
    assert not _NO_SIZE.search(hsr.report_day_conditional_text("AAA"))


# ── 5. watch the close ───────────────────────────────────────────────────────

def test_watch_the_close_is_conditional():
    d = hsr.decide(_cur(_breach("DDD", bt=_WATCH_BT)), "DDD", "Hold")
    assert d["state"] == hsr.CONDITIONAL
    assert "closes below its stop" in d["text"]


# ── 6. a name Act Today doesn't sell ─────────────────────────────────────────

def test_hold_zone_name_with_no_sale_is_no_sell():
    d = hsr.decide(_cur(_act("deterioration_exit", "ZZZ")), "AAA", "Hold")
    assert d["state"] == hsr.NO_SELL
    assert "No sell today" in d["text"] and "AAA" in d["text"]


# ── 7. a Sell name never reads "No sell today" without an outcome ────────────

def test_sell_name_with_outcomes_unreadable_is_no_decision():
    d = hsr.decide(_cur(brief=None), "AAA", "⬇ Sell")
    assert d["state"] == hsr.NO_DECISION
    assert "couldn't be read" in d["text"] and "No sell today" not in d["text"]
    d2 = hsr.decide(_cur(brief={"sell_signal_outcomes": None}), "AAA", "⬇ Sell")
    assert d2["state"] == hsr.NO_DECISION and "No sell today" not in d2["text"]


def test_sell_name_with_no_outcome_entry_is_no_decision():
    d = hsr.decide(_cur(brief=_outs(OTHER={"mode": "done"})), "AAA", "⬇ Sell")
    assert d["state"] == hsr.NO_DECISION
    assert "couldn't be decided today" in d["text"] and "No sell today" not in d["text"]


# ── 8. each outcome mode ─────────────────────────────────────────────────────

@pytest.mark.parametrize("mode", [sell_signal_trim.MODE_DONE, sell_signal_trim.MODE_DONE_UNKNOWN])
def test_done_modes_equal_the_playbook_relay_text(mode):
    o = {"mode": mode, "card": None, "cond": None, "line": None}
    d = hsr.decide(_cur(brief=_outs(AAA=o)), "AAA", "⬇ Sell")
    want = sell_signal_trim.playbook_relay("AAA", "Sell", {}, None, {"AAA": o})["text"]
    assert d["text"] == want and d["state"] == hsr.NO_SELL


def test_subshare_mode_is_count_free():
    o = {"mode": sell_signal_trim.MODE_SUBSHARE, "card": None, "cond": None,
         "line": "No Sell-signal trim on AAA: 12% of its 7 shares is under one whole share."}
    d = hsr.decide(_cur(brief=_outs(AAA=o)), "AAA", "⬇ Sell")
    assert d["state"] == hsr.NO_SELL and "under one whole share" in d["text"]
    assert not _NO_SIZE.search(d["text"])


def test_unread_count_mode_uses_its_own_line():
    o = {"mode": sell_signal_trim.MODE_UNREAD, "card": None, "cond": None,
         "line": "No decision on AAA's Sell signal: its share count couldn't be read."}
    d = hsr.decide(_cur(brief=_outs(AAA=o)), "AAA", "⬇ Sell")
    assert d["state"] == hsr.NO_DECISION and d["text"] == o["line"]


@pytest.mark.parametrize("mode", [sell_signal_trim.MODE_EXIT, sell_signal_trim.MODE_TRIM,
                                  sell_signal_trim.MODE_REST])
def test_a_decided_sale_with_no_card_is_the_nocard_line(mode):
    o = {"mode": mode, "card": None, "cond": None, "line": None}
    d = hsr.decide(_cur(brief=_outs(AAA=o)), "AAA", "⬇ Sell")
    assert d["state"] == hsr.NO_DECISION and d["text"] == sell_signal_trim.nocard_line("AAA")


def test_an_unknown_mode_falls_back_to_couldnt_be_decided():
    o = {"mode": "weird", "card": None, "cond": None, "line": None}
    d = hsr.decide(_cur(brief=_outs(AAA=o)), "AAA", "⬇ Sell")
    assert d["state"] == hsr.NO_DECISION and "couldn't be decided today" in d["text"]


# ── 9. a withheld score ──────────────────────────────────────────────────────

def test_withheld_score_without_another_sale_is_no_decision():
    d = hsr.decide(_cur(), "AAA", WITHHELD_SIGNAL)
    assert d["state"] == hsr.NO_DECISION and "withheld" in d["text"]


def test_withheld_score_with_another_rules_sale_still_sells():
    d = hsr.decide(_cur(_act("deterioration_exit", "AAA")), "AAA", WITHHELD_SIGNAL)
    assert d["state"] == hsr.SELLS


# ── 10. Home hasn't checked today's holdings ─────────────────────────────────

def test_unread_book_states_the_unread_text_with_refresh():
    d = hsr.decide(_unread(), "AAA", "Hold")
    assert sw.text("unread", noun="sell") in d["text"]
    assert d["state"] == hsr.NO_DECISION and d["refresh"] is True


# ── 11. a CHANGED book ───────────────────────────────────────────────────────

def test_changed_book_touched_name_is_no_decision():
    d = hsr.decide(_changed(), "CCC", "Hold")
    assert d["state"] == hsr.NO_DECISION and d["refresh"] is True
    assert "No sell today" not in d["text"]


def test_changed_book_untouched_kept_partial_sale_is_at_least_this_sale():
    d = hsr.decide(_changed(), "EEE", "Hold")
    assert d["state"] == hsr.SELLS and "At least this sale" in d["text"]
    assert d["refresh"] is True


def test_changed_book_never_reads_no_sell_today():
    for t in ("AAA", "BBB", "CCC", "DDD", "EEE", "ZZZ"):
        d = hsr.decide(_changed(), t, "Hold")
        assert d["state"] != hsr.NO_SELL and "No sell today" not in d["text"]


# ── 12. a lowercase ticker ───────────────────────────────────────────────────

def test_lowercase_ticker_is_upper_cased():
    d = hsr.decide(_cur(_act("deterioration_exit", "AAA")), " aaa ", "Hold")
    assert d["state"] == hsr.SELLS and "AAA" in d["text"] and "aaa" not in d["text"]


# ── 13. garbage never raises ─────────────────────────────────────────────────

@pytest.mark.parametrize("read", [None, "x", 5, [], {}, {"book": "x"}, object(),
                                  {"view": 3, "book": {"state": "current"}}])
@pytest.mark.parametrize("ticker", [None, "", 123, "AAA", object()])
@pytest.mark.parametrize("signal", [None, 7, "⬇ Sell", WITHHELD_SIGNAL])
def test_garbage_never_raises(read, ticker, signal):
    d = hsr.decide(read, ticker, signal, breached="yes", breach_caption=5)
    assert set(d) == {"state", "text", "refresh"}
    assert isinstance(d["text"], str) and d["text"]


def test_a_crash_inside_is_the_couldnt_run_decision(monkeypatch):
    monkeypatch.setattr(hsr.signals_card_decision, "decide_read",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert hsr.decide(_cur(), "AAA", "Hold") == hsr.no_decision_result()


# ── 14. the sweep: no sale advice of its own, no money, no count ─────────────

def _sweep_reads():
    done = {"mode": sell_signal_trim.MODE_DONE, "card": None, "cond": None, "line": None}
    sub = {"mode": sell_signal_trim.MODE_SUBSHARE, "card": None, "cond": None, "line": "x"}
    nocard = {"mode": sell_signal_trim.MODE_EXIT, "card": None, "cond": None, "line": None}
    unread = {"mode": sell_signal_trim.MODE_UNREAD, "card": None, "cond": None,
              "line": "No decision on AAA's Sell signal: its share count couldn't be read."}
    yield _cur(), "Hold"
    yield _cur(), WITHHELD_SIGNAL
    yield _cur(_act("deterioration_exit", "AAA")), "Hold"
    yield _cur(_act("deterioration_trim", "AAA", trim_shares=3)), "Hold"
    yield _cur(_act("risk_off_derisk", "AAA")), "Hold"
    yield _cur(_act("sell_signal_exit", "AAA", report_conditional=True)), "Strong Sell"
    yield _cur(_breach("AAA", bt=_WATCH_BT)), "Hold"
    yield _cur(brief=None), "⬇ Sell"
    yield _cur(brief=_outs()), "⬇ Sell"
    for o in (done, sub, nocard, unread):
        yield _cur(brief=_outs(AAA=o)), "⬇ Sell"
    yield _unread(), "Hold"
    yield _cur_no_view(), "Hold"
    yield None, "Hold"
    for t in ("AAA", "BBB", "CCC", "DDD", "EEE"):
        yield _changed(), "Hold"


def test_sweep_no_sale_advice_money_or_count():
    n = 0
    for read, signal in _sweep_reads():
        d = hsr.decide(read, "AAA", signal)
        n += 1
        assert not _NO_SIZE.search(d["text"]), d["text"]
        low = d["text"].lower()
        for bad in _BANNED:
            assert bad.lower() not in low, (bad, d["text"])
    assert n > 15


# ── A1: a live stop breach outside Act Today's cover ─────────────────────────

_CAP = "⛔ Your stop is breached: price \\$9.50 is below your stop \\$10.00. Today's Brief says x."


def test_breached_name_not_in_the_cover_is_never_no_sell_today():
    d = hsr.decide(_cur(), "AAA", "Hold", breached=True, breach_caption=_CAP)
    assert d["state"] == hsr.SELLS
    assert "No sell today" not in d["text"]
    assert d["text"].startswith("⛔") and "\\$" not in d["text"] and "$9.50" in d["text"]


def test_breach_caption_that_is_not_the_breach_line_falls_back_to_the_default():
    for cap in ("📉 Your stop: x", "", None, 5):
        d = hsr.decide(_cur(), "AAA", "Hold", breached=True, breach_caption=cap)
        assert d["state"] == hsr.SELLS and d["text"] == BREACHED_DEFAULT


_NON_SALE_READS = [
    (None, "Hold"), (_cur(), WITHHELD_SIGNAL), (_cur(brief=None), "⬇ Sell"),
    (_unread(), "Hold"), (_cur(), "Hold"),
]


def _bt(when, phase=None):
    d = {"when": when}
    if phase is not None:
        d["phase"] = phase
    return d


_SELL_TIMINGS = [
    _bt(sbt.SELL_NOW), _bt(sbt.TODAY_OPEN), _bt(sbt.NEXT_OPEN), _bt(sbt.NO_CLOCK),
    None, {}, "x", {"when": "bogus"},
]
_COND_TIMINGS = [
    _bt(sbt.WATCH_CLOSE), _bt(sbt.CHECK_CLOSE),
    _bt(sbt.CHECK_CLOSE, session_phase.AFTER_CLOSE),     # a closed-market CHECK_CLOSE
    _bt(sbt.CHECK_CLOSE, session_phase.CLOSED_DAY),
]


@pytest.mark.parametrize("read,signal", _NON_SALE_READS)
@pytest.mark.parametrize("timing", _SELL_TIMINGS)
def test_breach_with_a_sell_timing_or_none_overrides_with_sells(read, signal, timing):
    d = hsr.decide(read, "AAA", signal, breached=True, breach_caption=_CAP, breach_timing=timing)
    assert d["state"] == hsr.SELLS and d["text"].startswith("⛔")


@pytest.mark.parametrize("read,signal", _NON_SALE_READS)
@pytest.mark.parametrize("timing", _COND_TIMINGS)
def test_breach_that_waits_for_the_close_overrides_with_conditional(read, signal, timing):
    d = hsr.decide(read, "AAA", signal, breached=True, breach_caption=_CAP, breach_timing=timing)
    assert d["state"] == hsr.CONDITIONAL and d["text"].startswith("⛔")


def test_watch_the_close_base_is_never_overridden_by_a_breach():
    r = _cur(_breach("DDD", bt=_WATCH_BT))
    base = hsr.decide(r, "DDD", "Hold")
    for timing in _SELL_TIMINGS + _COND_TIMINGS:
        d = hsr.decide(r, "DDD", "Hold", breached=True, breach_caption=_CAP,
                       breach_timing=timing)
        assert d == base and d["state"] == hsr.CONDITIONAL
        assert "closes below its stop" in d["text"] and not d["text"].startswith("⛔")


def _real_timing(now):
    return sbt.decide(now, stop=10.0, last_close=None, last_session=None)


_ET = ZoneInfo("America/New_York")


def test_real_clocks_saturday_and_holiday_read_sells_and_the_label_has_no_today():
    from stock_analyzer import perf_advisor as pa
    for now in (datetime(2026, 12, 26, 12, 0, tzinfo=_ET),      # Saturday
                datetime(2026, 12, 25, 12, 0, tzinfo=_ET)):     # Christmas
        t = _real_timing(now)
        assert t["when"] == sbt.NEXT_OPEN
        d = hsr.decide(_cur(), "AAA", "Hold", breached=True, breach_caption=_CAP,
                       breach_timing=t)
        assert d["state"] == hsr.SELLS
        assert "today" not in pa.DECISION_LABEL_BY_PRIORITY[pa.PRIORITY_BY_STATE[d["state"]]].lower()


def test_real_in_session_unknown_cause_is_check_close_and_conditional():
    t = _real_timing(datetime(2026, 12, 24, 11, 0, tzinfo=_ET))    # Thursday, open
    assert t["when"] == sbt.CHECK_CLOSE
    d = hsr.decide(_cur(), "AAA", "Hold", breached=True, breach_caption=_CAP, breach_timing=t)
    assert d["state"] == hsr.CONDITIONAL


def test_override_keeps_the_bases_refresh_and_rider():
    # CHANGED book, touched name -> the base is no_decision with refresh; an untouched kept
    # partial sale is a sale (never overridden), so use CCC (book-level, no decision).
    base = hsr.decide(_changed(), "CCC", "Hold")
    assert base["refresh"] is True
    for timing, state in ((None, hsr.SELLS), (_bt(sbt.WATCH_CLOSE), hsr.CONDITIONAL)):
        d = hsr.decide(_changed(), "CCC", "Hold", breached=True, breach_caption=_CAP,
                       breach_timing=timing)
        assert d["state"] == state and d["text"].startswith("⛔") and d["refresh"] is True
    # and the rider tail: a base that carries one (monkeypatched) stays on the override text
    from stock_analyzer import signals_card_decision as scd

    def fake(act, read):
        return {"state": "none", "reason": "none", "text": "No sell today.",
                "hold_line": "The rest of today's call on AAA: No decision.", "refresh": True}
    orig = scd.decide_read
    scd.decide_read = fake
    try:
        d = hsr.decide(_cur(), "AAA", "Hold", breached=True, breach_caption=_CAP)
    finally:
        scd.decide_read = orig
    assert d["text"].endswith("The rest of today's call on AAA: No decision.")
    assert d["text"].startswith("⛔") and d["refresh"] is True


def test_a_sale_keeps_act_todays_own_line_under_a_breach():
    d = hsr.decide(_cur(_act("deterioration_exit", "AAA")), "AAA", "Hold", breached=True,
                   breach_caption=_CAP)
    assert d["state"] == hsr.SELLS and not d["text"].startswith("⛔")


@pytest.mark.parametrize("flag", [None, False, 0, "yes"])
def test_only_breached_true_overrides(flag):
    d = hsr.decide(_cur(), "AAA", "Hold", breached=flag, breach_caption=_CAP)
    assert d["state"] == hsr.NO_SELL


def test_inputs_are_not_mutated():
    import copy
    r = _cur(_act("deterioration_trim", "AAA", trim_shares=3), brief=_outs())
    snap = copy.deepcopy(r)
    hsr.decide(r, "AAA", "⬇ Sell", breached=True, breach_caption=_CAP)
    assert r == snap

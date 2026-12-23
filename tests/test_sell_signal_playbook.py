"""SellSignalEitherOr C2 (TDD step 1, FAILING TESTS ONLY): the 🔔 Playbook stops saying EXIT / REDUCE
for a Sell name and relays 🏠 Act Today instead (earnings_advisor, act_sell_mention, util).

Covers T-P1 (ACT_TODAY for every report state, the Sell branch before the OUT / CLOSED branch),
T-P2 (the nav badge still counts it), T-P3 (`catalyst_line` is None; ACT_TODAY is no catalyst sell
action) and the deleted weak REDUCE. The relay text itself (`playbook_relay`) is pinned in
test_sell_signal_trim.py (T-A13). Spec: scratchpad sell_signal_build_spec.md section 3.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pandas as pd
import pytest

from stock_analyzer import act_sell_mention as asm
from stock_analyzer import earnings_advisor as ea
from stock_analyzer import report_window as rw
from stock_analyzer.market_time import ET
from stock_analyzer.util import earnings_posture_alert_count

DAY0 = date(2026, 12, 16)                    # a Wednesday, a trading day
N_POS = 8


def _et(y, mo, d, h, mi):
    return ET.localize(datetime(y, mo, d, h, mi))      # pytz: never tzinfo=ET


def _book(signal="Sell", score=30.0, weight=6.0, shares=100):
    rows = [{
        "Ticker": "AAA", "Weight (%)": weight, "P&L (%)": 5.0, "Price": 50.0, "Shares": shares,
        "Signal": signal, "Score": score, "Stop": 45.0, "Gap to Stop (%)": 10.0,
        "Market Value": shares * 50.0, "Avg Cost": 40.0, "Stop Type": "ATR Stop", "Sector": "Tech",
    }]
    for i in range(N_POS - 1):
        rows.append({"Ticker": f"F{i}", "Weight (%)": 5.0, "P&L (%)": 0.0, "Price": 10.0,
                     "Shares": 10, "Signal": "Hold", "Score": 60.0, "Stop": 9.0,
                     "Gap to Stop (%)": 10.0, "Market Value": 100.0, "Avg Cost": 10.0,
                     "Stop Type": "ATR Stop", "Sector": "Tech"})
    return pd.DataFrame(rows)


def _held(when, days=0, today=DAY0):
    iso = (today + timedelta(days=days)).isoformat()
    stamp = {"state": "date", "date": iso, "disagree": None}
    if when:
        stamp["when"] = when
    return {"AAA": {"earnings": iso, "earnings_resolved": stamp}}


# one row per report state: (timing in the stamp, days, the clock)
CASES = {
    "not_today": ("", 3, _et(2026, 12, 16, 10, 0)),
    rw.OPEN:     ("amc", 0, _et(2026, 12, 16, 10, 0)),
    rw.MAYBE:    ("", 0, _et(2026, 12, 16, 10, 0)),
    rw.OUT:      ("bmo", 0, _et(2026, 12, 16, 10, 0)),
    rw.CLOSED:   ("bmo", 0, _et(2026, 12, 16, 9, 0)),
}


def _playbook(df, held, now):
    pb = ea.build_earnings_playbook(df, held, today=DAY0, now_et=now)
    return next(p for p in pb if p["ticker"] == "AAA")


# ── T-P1 ─────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("signal", ["Sell", "Strong Sell"])
def test_t_p1_a_sell_name_is_act_today_in_every_report_state(signal):
    for state, (when, days, now) in CASES.items():
        p = _playbook(_book(signal=signal, score=25.0 if signal == "Strong Sell" else 40.0),
                      _held(when, days), now)
        assert p["action"] == "ACT_TODAY", state          # reported (OUT / CLOSED) Sell names relay too
        assert p["priority"] == "HIGH", state


def test_t_p1_the_recommend_core_sell_branch_returns_act_today_high_with_no_detail():
    for sig in ("Sell", "Strong Sell"):
        action, priority, detail, _lens = ea._recommend(
            5, 25.0, 8.0, 0.0, 10.0, 0, sig, 100, 10_000.0, 5.0)
        assert (action, priority, detail) == ("ACT_TODAY", "HIGH", "")


def test_t_p1_no_legacy_sell_all_text_is_left_in_the_playbook_detail():
    for state, (when, days, now) in CASES.items():
        p = _playbook(_book(signal="Strong Sell", score=25.0), _held(when, days), now)
        assert "Sell all" not in p["detail"] and rw.SELL_SIGNAL_STANDS not in p["detail"], state


def test_t_p1_the_weak_reduce_is_deleted():
    # a Hold-signal name with a Sell-zone score no longer gets a REDUCE (the Sell signal owns it)
    for state in (rw.OPEN, rw.MAYBE):
        when, days, now = CASES[state]
        p = _playbook(_book(signal="Hold", score=30.0), _held(when, days), now)
        assert p["action"] != "REDUCE", state
    action, *_ = ea._recommend(10, 40.0, 8.0, 0.0, 10.0, 0, "Hold", 5, 5_000.0, 5.0)
    assert action != "REDUCE"
    assert not hasattr(ea, "_trim_sentence")
    # control: a Hold-signal name with a decent score keeps its other actions
    when, days, now = CASES[rw.OPEN]
    p = _playbook(_book(signal="Hold", score=70.0), _held(when, days), now)
    assert p["action"] in ("HOLD", "HOLD_OR_ADD", "MONITOR")


# ── T-P2 ─────────────────────────────────────────────────────────────────────────────────

def test_t_p2_the_nav_badge_counts_act_today():
    pb = [{"action": "ACT_TODAY"}, {"action": "EXIT"}, {"action": "REDUCE"},
          {"action": "MONITOR"}, {"action": "HOLD"}]
    assert earnings_posture_alert_count(pb, False) == 3
    assert earnings_posture_alert_count([{"action": "ACT_TODAY"}], False) == 1
    assert earnings_posture_alert_count([{"action": "ACT_TODAY"}], True) is None


# ── T-P3 ─────────────────────────────────────────────────────────────────────────────────

def test_t_p3_catalyst_line_is_none_for_act_today_and_it_is_no_catalyst_sell_action():
    assert asm.CATALYST_ACTION_LABELS["ACT_TODAY"] == "Act Today"
    assert "ACT_TODAY" not in asm._CATALYST_SELL_ACTIONS
    assert asm.catalyst_line("AAA", "ACT_TODAY", {"AAA"}) is None
    assert asm.catalyst_line("AAA", "ACT_TODAY", None) is None
    # the existing actions are unchanged
    assert asm.catalyst_line("AAA", "EXIT", {"AAA"}) is not None


# ── fix round 1, B1: the relay of the conditional-only / done / sub-share outcomes ────────

def _relay_out(signal="Sell", cover=None, state=None, outcomes=None, t="AAA"):
    from stock_analyzer import sell_signal_trim as sst
    return sst.playbook_relay(t, signal, {} if cover is None else cover, state, outcomes)


def _o(mode, card=None, cond=None, line=None):
    return {"mode": mode, "card": card, "cond": cond, "line": line}


def test_b1_a_conditional_exit_only_card_relays_the_conditional_sale():
    r = _relay_out("Strong Sell", outcomes={"AAA": _o(
        "done", "conditional", {"kind": "exit", "shares": 75})}, state=rw.MAYBE)
    assert r["kind"] == "conditional" and r["shares"] is None
    assert r["text"] == ("If AAA hasn't reported yet, sell all of it before the report: see its "
                         "card on 🏠 Act Today.")


def test_b1_a_conditional_trim_only_card_relays_the_k_more_shares():
    r = _relay_out("Sell", outcomes={"AAA": _o(
        "done", "conditional", {"kind": "trim", "shares": 25})})
    assert r["kind"] == "conditional" and r["shares"] == 25
    assert r["text"] == ("If AAA hasn't reported yet, sell 25 more shares of it before the report: "
                         "see its card on 🏠 Act Today.")
    r1 = _relay_out("Sell", outcomes={"AAA": _o(
        "subshare", "conditional", {"kind": "trim", "shares": 1})})
    assert "sell 1 more share of it" in r1["text"]


def test_b1_a_covered_name_relays_a_hold_not_no_card():
    r = _relay_out("Sell", outcomes={"AAA": _o("done")})
    assert r["kind"] == "hold"
    assert r["text"] == ("No further Sell-signal trim on AAA: your sales of it since its last buy "
                         "cover it (see 🏠 Act Today).")
    assert "has no Sell card" not in r["text"]
    r2 = _relay_out("Sell", outcomes={"AAA": _o("done_unknown")})
    assert r2["kind"] == "hold"
    assert r2["text"] == ("No further Sell-signal trim on AAA: you sold it since its last buy "
                          "(the share count couldn't be read) (see 🏠 Act Today).")


def test_b1_sub_share_and_unread_relay_the_act_today_line_verbatim():
    line = "No Sell-signal trim on AAA: 25% of its 3 shares is under one whole share, so it holds."
    r = _relay_out("Sell", outcomes={"AAA": _o("subshare", line=line)})
    assert (r["kind"], r["text"]) == ("hold", line)
    uline = "No decision on AAA's Sell signal: its share count couldn't be read."
    r2 = _relay_out("Sell", outcomes={"AAA": _o("unread_count", line=uline)})
    assert (r2["kind"], r2["text"]) == ("none", uline)
    # a missing line falls to the generic no-decision text
    r3 = _relay_out("Sell", outcomes={"AAA": _o("subshare", line=None)})
    assert r3["kind"] == "none"
    assert r3["text"] == "No decision on AAA's Sell signal: it couldn't be decided today."


def test_b1_a_failed_card_build_says_no_decision():
    for mode in ("exit", "trim", "rest"):
        r = _relay_out("Sell", outcomes={"AAA": _o(mode, None)})
        assert r["kind"] == "none"
        assert r["text"] == "No decision on AAA's Sell signal: its Act Today card couldn't be built."


def test_b1_an_unreadable_outcomes_map_is_offline_and_a_missing_name_keeps_the_old_text():
    r = _relay_out("Sell", outcomes=None)
    assert r["kind"] == "offline"
    assert r["text"] == ("No decision on AAA before its report: its Sell-signal call couldn't be "
                         "read, so it can't be shown here.")
    r2 = _relay_out("Sell", outcomes={"BBB": _o("done")})
    assert r2["kind"] == "none"
    assert r2["text"] == ("No decision on AAA before its report: 🏠 Act Today has no Sell card on "
                          "it today.")


def test_b1_a_cover_entry_still_wins_over_the_outcome():
    r = _relay_out("Sell", cover={"AAA": {"exit": False, "shares": 25}},
                   outcomes={"AAA": _o("trim", "definite")})
    assert r["kind"] == "trim" and r["shares"] == 25
    # withheld and an unreadable cover stay first
    from stock_analyzer.portfolio import WITHHELD_SIGNAL
    assert _relay_out(WITHHELD_SIGNAL, outcomes={"AAA": _o("done")})["kind"] == "withheld"
    from stock_analyzer import sell_signal_trim as sst
    assert sst.playbook_relay("AAA", "Sell", None, None, {"AAA": _o("done")})["kind"] == "offline"


# ── fix round 1, N4: one Sell predicate (Sell / Avoid / Weak Hold), the one Act Today uses ──

@pytest.mark.parametrize("signal", ["Weak Hold", "Avoid"])
def test_n4_a_weak_hold_or_avoid_name_is_act_today_exactly_as_act_today_treats_it(signal):
    from stock_analyzer import sell_card_owner
    assert sell_card_owner.is_sell_signal(signal)
    for state, (when, days, now) in CASES.items():
        p = _playbook(_book(signal=signal, score=50.0), _held(when, days), now)
        assert p["action"] == "ACT_TODAY", state


def test_n4_the_playbook_predicate_is_act_todays_predicate():
    from stock_analyzer import sell_card_owner
    for sig in ("Sell", "Strong Sell", "Avoid", "Weak Hold", "Hold", "Buy", "Strong Buy", "", None):
        assert ea._is_sell_signal(sig) == sell_card_owner.is_sell_signal(sig), sig

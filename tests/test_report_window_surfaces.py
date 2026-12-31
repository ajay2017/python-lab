"""Report-day earnings #25, chunks 3-4 (docs/plans/report-day-earnings.md): every surface that
used to say "sell / trim before the report" on a name that reports TODAY reads ONE state
(`report_window.state`), so day 0 agrees everywhere:

  OPEN    after-close reporter, before the close -> the call stays; "before today's close"
  MAYBE   timing unknown, before the close        -> the sized trim is a condition
  OUT     before-open reporter, 09:30 or later    -> the name leaves the earnings-week rule
  CLOSED  before the open / after the close / a holiday -> the same
  NOT_TODAY (any other day)                       -> unchanged

Pins the cross-surface matrix, the clock boundaries through a surface, `earnings_days_by_ticker`
(omits an OUT / CLOSED day-0 name only when a clock is given), the nav badge, and an AST wiring
test that pins BOTH ends (each production call passes `now_et=`; each builder uses it).
"""
from __future__ import annotations

import ast
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import act_trim_fold
from stock_analyzer import earnings_advisor as ea
from stock_analyzer import held_trim_owner as hto
from stock_analyzer import portfolio as pf
from stock_analyzer import report_day
from stock_analyzer import report_window as rw
from stock_analyzer import trim_sizing as ts
from stock_analyzer.constants import REBALANCE_TRIM_PNL_PCT, SINGLE_NAME_TRIM_TRIGGER
from stock_analyzer.daily_briefing import _review_list
from stock_analyzer.market_time import ET
from stock_analyzer.portfolio import rebalance_actions
from stock_analyzer.util import earnings_posture_alert_count
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parents[1]

DAY0 = date(2026, 12, 16)          # a Wednesday, a trading day
DAY_MON = date(2026, 12, 14)       # a Monday: +1 / +3 / +5 days are Tue / Thu / Sat
PNL = REBALANCE_TRIM_PNL_PCT + 1
_SHARES = 100
_PRICE = 50.0
N_POS = 8
WEIGHT = 19.0                       # above the n=8 earnings-week line: a sized trim


def _et(y, mo, d, h, mi, s=0):
    return ET.localize(datetime(y, mo, d, h, mi, s))     # pytz: never tzinfo=ET


def _book(weight=WEIGHT, n=N_POS, pnl=PNL, shares=_SHARES, signal="Hold"):
    rows = [{
        "Ticker": "AAA", "Weight (%)": weight, "P&L (%)": pnl, "Price": _PRICE,
        "Shares": shares, "Signal": signal, "Score": 70.0, "Stop": _PRICE * 0.9,
        "Gap to Stop (%)": 10.0, "Market Value": shares * _PRICE,
        "Avg Cost": _PRICE / 1.5, "Stop Type": "ATR Stop", "Sector": "Tech",
    }]
    for i in range(n - 1):
        rows.append({
            "Ticker": f"F{i}", "Weight (%)": 5.0, "P&L (%)": 0.0, "Price": 10.0,
            "Shares": 10, "Signal": "Hold", "Score": 60.0, "Stop": 9.0,
            "Gap to Stop (%)": 10.0, "Market Value": 100.0, "Avg Cost": 10.0,
            "Stop Type": "ATR Stop", "Sector": "Tech",
        })
    return pd.DataFrame(rows)


def _held(when, days=0, today=DAY0):
    """held_data whose stamp carries the report timing ("" = unknown: no `when` key)."""
    iso = (today + timedelta(days=days)).isoformat()
    stamp = {"state": "date", "date": iso, "disagree": None}
    if when:
        stamp["when"] = when
    return {"AAA": {"earnings": iso, "earnings_resolved": stamp}}


# state -> (timing in the stamp, the clock). One row per state.
CLOCKS = {
    rw.OPEN:   ("amc", _et(2026, 12, 16, 10, 0)),
    rw.MAYBE:  ("",    _et(2026, 12, 16, 10, 0)),
    rw.OUT:    ("bmo", _et(2026, 12, 16, 10, 0)),
    rw.CLOSED: ("bmo", _et(2026, 12, 16, 9, 0)),
}
PRE_REPORT = (rw.OPEN, rw.MAYBE)
PAST = (rw.OUT, rw.CLOSED)


def _playbook(held, now, df=None, today=DAY0):
    pb = ea.build_earnings_playbook(df if df is not None else _book(), held, today=today,
                                    now_et=now)
    return next(p for p in pb if p["ticker"] == "AAA")


def _brief(held, now, df=None, today=DAY0):
    items = _review_list(df if df is not None else _book(), [], [], held, today,
                         portfolio_value=100_000.0, now_et=now)
    return next(i for i in items if i["ticker"] == "AAA" and i["icon"] == "📅")


def _rebalance(held, now, df=None, today=DAY0):
    return rebalance_actions(
        df if df is not None else _book(),
        earnings_days=ts.earnings_days_by_ticker(held, today, now_et=now),
        report_states=ts.report_states_by_ticker(held, today, now))


def _has_count(text):
    return re.search(r"\b\d+(\.\d+)? shares?\b", text) is not None


def test_the_fixture_sizes_a_trim_in_earnings_week():
    dec = ts.earnings_week_decision(WEIGHT, N_POS, _SHARES)
    assert dec is not None and dec["trim_shares"] >= 1


# --- the cross-surface matrix ----------------------------------------------------------

@pytest.mark.parametrize("state", [rw.OPEN, rw.MAYBE, rw.OUT, rw.CLOSED])
def test_every_surface_agrees_on_the_state(state):
    when, now = CLOCKS[state]
    held = _held(when)
    ph = rw.state(DAY0, when, now)
    assert ph["state"] == state                      # the fixture clock really is that state
    phrase = ph["phrase"]
    sized = state in PRE_REPORT

    # 1. Playbook
    pb = _playbook(held, now)
    assert pb["report_window"] == state and pb["report_phrase"] == phrase
    if sized:
        assert pb["action"] == "REDUCE" and _has_count(pb["detail"])
    else:
        assert pb["action"] == "MONITOR" and pb["watch_reason"] == "reported"
        assert pb["priority"] == "MEDIUM"
        assert pb["detail"] == f"AAA {phrase}. {rw.NO_LONGER_APPLIES}"
        assert not _has_count(pb["detail"])
        assert pb["institutional_lens"] == report_day.PASSED_LENS

    # 2. the Brief earnings card
    item = _brief(held, now)
    assert item["report_window"] == state and item["report_phrase"] == phrase
    assert phrase in item["headline"]
    if sized:
        a = item["action"]
        assert a["type"] == "TRIM_TO_TARGET" and a["trim_shares"] >= 1
        assert a["report_state"] == state
        assert a.get("report_conditional", False) is (state == rw.MAYBE)
    else:
        assert item["action"] == {"type": "WATCH"}
        assert item["why"] == f"{phrase[:1].upper() + phrase[1:]}. {rw.NO_LONGER_APPLIES}"
        assert item["trigger"] == "" and item["priority"] == "low"
        assert not [k for k in item if k.startswith(("_u6_", "_fold_"))]   # nothing to merge or fold

    # 3. rebalance_actions (Signals / Tune-up basis)
    trims = [a for a in _rebalance(held, now) if a["type"] == "trim"]
    ew = [a for a in trims if a["basis"] in ("earnings_week", "standing_in_window")]
    if sized:
        assert len(ew) == 1 and ew[0]["sized"] and ew[0]["report_window"] == state
        assert ew[0]["earnings_note"].startswith(phrase[:1].upper() + phrase[1:] + ". ")
    else:
        assert ew == []              # leaves the earnings-week rule (the standing ceiling rule may apply)

    # 4. the danger alert text
    alert = report_day.alert("AAA", DAY0.isoformat(), ph)
    assert alert is not None
    if sized:
        assert alert[0] == "danger" and "decide your position size" in alert[1]
    else:
        assert alert[0] == "warning" and alert[1].endswith("the pre-report call no longer applies")
        assert phrase in alert[1]

    # 5. held_trim_owner's earnings note (a name under the line, so the note is what shows)
    floor = ts.earnings_overweight_floor(N_POS)
    ed = ts.earnings_days_by_ticker(held, DAY0, now_et=now)
    disp = hto.risk_analysis_single_name_line("AAA", {}, ed, floor - 0.1, N_POS, _SHARES, 0)
    assert disp["state"] == ("earnings_note" if sized else "show")

    # 6. the Signals checklist line / tip inputs
    sv = report_day.signals_view(DAY0.isoformat(), ph)
    assert sv is not None and phrase in sv["text"]
    assert sv["earn_flag"] is sized
    if not sized:
        assert rw.NO_LONGER_APPLIES in sv["text"]


def test_not_today_is_unchanged_on_every_surface():
    now = _et(2026, 12, 16, 10, 0)
    held = _held("amc", days=1)                      # reports tomorrow
    pb = _playbook(held, now)
    assert pb["report_window"] is None and pb["report_phrase"] is None
    assert pb["action"] == "REDUCE" and "before earnings" in pb["detail"]
    legacy = _playbook(held, None)
    assert {k: v for k, v in pb.items()} == {k: v for k, v in legacy.items()}
    item = _brief(held, now)
    assert "report_window" not in item and item["headline"].startswith("earnings in 1d (")
    assert item == _brief(held, None)
    assert _rebalance(held, now) == _rebalance(held, None)
    assert report_day.alert("AAA", "2026-12-17", rw.state("2026-12-17", "amc", now)) is None
    assert report_day.signals_view("2026-12-17", rw.state("2026-12-17", "amc", now)) is None


def test_a_reported_watch_is_left_alone_by_the_one_trim_per_name_merge():
    # OUT / CLOSED build no U6 carriers, so a same-name Act-type trim cannot rewrite the card
    # into "covered by today's trim" or give it a trim trigger back.
    from stock_analyzer import brief_trim_merge
    when, now = CLOCKS[rw.OUT]
    other = {"ticker": "AAA", "icon": "🔍", "weight": 19.0, "headline": "weak", "_u6_kind": "weak_large",
             "_u6_score": 30.0, "why": "w", "trigger": "t",
             "action": {"type": "TRIM_TO_TARGET", "trim_shares": 3, "trim_dollars": 150.0,
                        "from_weight": 19.0, "target_weight": 10.0, "reason_key": "weak_large"}}
    carrierless = {k: v for k, v in _brief(_held(when), now).items()}
    out = brief_trim_merge.one_trim_per_name([carrierless, other])
    got = next(i for i in out if i["icon"] == "📅")
    assert got["action"] == {"type": "WATCH"} and got["why"] == carrierless["why"]
    assert got["trigger"] == ""


# --- the wording of the states that keep a call ------------------------------------------

def test_open_reads_before_todays_close_everywhere():
    when, now = CLOCKS[rw.OPEN]
    held = _held(when)
    pb = _playbook(held, now)
    assert "before today's close" in pb["detail"] and "before earnings" not in pb["detail"]
    item = _brief(held, now)
    assert item["headline"] == "earnings TODAY (2026-12-16): reports after today's close, weight 19.0%"
    note = next(a for a in _rebalance(held, now) if a["type"] == "trim")["earnings_note"]
    assert note.startswith("Reports after today's close. Earnings today")
    assert report_day.alert("AAA", "2026-12-16", rw.state(DAY0, when, now)) == (
        "danger", "📅 **AAA** earnings today (2026-12-16), reports after today's close "
                  "— decide your position size before today's close")
    sv = report_day.signals_view("2026-12-16", rw.state(DAY0, when, now))
    assert sv["deadline"] == "before today's close" and sv["conditional"] is False


def test_open_standing_basis_why_and_rebalance_note_use_the_deadline():
    n, w = 7, SINGLE_NAME_TRIM_TRIGGER + 1.0    # over the single-name trigger, at or under the n=7 line
    df = _book(w, n, PNL)
    dec = ts.earnings_week_decision(w, n, _SHARES)
    assert dec["basis"] == "standing_in_window" and dec["trim_shares"] >= 1
    when, now = CLOCKS[rw.OPEN]
    held = _held(when)
    item = _brief(held, now, df)
    assert "applies before today's close: earnings week never sizes looser" in item["why"]
    note = next(a for a in _rebalance(held, now, df) if a["type"] == "trim")["earnings_note"]
    assert "before today's close" in note and "before the report" not in note
    legacy = _brief(held, None, df)
    assert "applies before the report: earnings week never sizes looser" in legacy["why"]


def test_maybe_words_the_trim_as_a_condition_and_keeps_the_size():
    when, now = CLOCKS[rw.MAYBE]
    held = _held(when)
    pb = _playbook(held, now)
    sh = re.search(r"sell (\d+) shares?", pb["detail"]).group(1)
    assert "If it hasn't reported yet, trim to " in pb["detail"]
    assert "; if it already has, this trim no longer applies." in pb["detail"]
    item = _brief(held, now)
    trim = item["action"]["trim_shares"]
    assert sh == str(trim)                           # the size is unchanged, and the same everywhere
    phrase = "Reports today; the time isn't known, so it may already be out"
    assert item["why"].startswith(
        f"{phrase}. If it hasn't reported yet, trim {trim} shares before the report; "
        "if it already has, this trim no longer applies.")
    assert item["action"]["report_conditional"] is True
    assert item["action"]["report_phrase"] == "reports today; the time isn't known, so it may already be out"
    note = next(a for a in _rebalance(held, now) if a["type"] == "trim")["earnings_note"]
    assert f"If it hasn't reported yet, sell {trim} shares before the report; " in note
    assert report_day.alert("AAA", "2026-12-16", rw.state(DAY0, when, now))[1].startswith(
        "📅 **AAA** reports today; the time isn't known, so it may already be out (2026-12-16)"
        " — if it hasn't reported yet, decide your position size before the report")
    sv = report_day.signals_view("2026-12-16", rw.state(DAY0, when, now))
    assert sv["conditional"] is True and sv["deadline"] == "before the report"


def test_conditional_card_text_is_the_fmt_action_sentence_as_a_condition():
    assert report_day.conditional_card_text("Trim 19.0% → 10.0% (9 shares ≈ $450).") == (
        "If it hasn't reported yet, trim 19.0% → 10.0% (9 shares ≈ $450) before the report; "
        "if it already has, this trim no longer applies.")


def test_a_sell_name_is_act_today_in_every_report_state():
    # re-pinned (SellSignalEitherOr): the Playbook no longer words a sale of its own for a Sell
    # name ("Sell all N shares" per state): every state, reported ones included, returns ACT_TODAY
    # with no detail, and the row relays the 🏠 Act Today call (`sell_signal_trim.playbook_relay`)
    df = _book(signal="Sell")
    for st in (rw.OPEN, rw.MAYBE, *PAST):
        when, now = CLOCKS[st]
        p = _playbook(_held(when), now, df)
        assert p["action"] == "ACT_TODAY" and p["priority"] == "HIGH" and p["detail"] == "", st
        assert p["report_window"] == st                    # the state still rides on the row
    legacy = _playbook(_held("amc"), None, df)
    assert legacy["action"] == "ACT_TODAY" and legacy["detail"] == ""


def test_the_weak_fundamentals_reduce_is_gone_in_every_state():
    # re-pinned (SellSignalEitherOr): the Sell-zone REDUCE (a "trim N shares" sentence per report
    # state) is deleted; a low score under a non-Sell signal gets no pre-earnings trim from the Playbook
    df = _book(weight=6.0, n=8)
    df.loc[0, "Score"] = 30.0
    for st in (rw.OPEN, rw.MAYBE):
        when, now = CLOCKS[st]
        p = _playbook(_held(when), now, df)
        assert p["action"] != "REDUCE", p["detail"]
    when, now = CLOCKS[rw.OUT]
    assert _playbook(_held(when), now, df)["action"] == "MONITOR"


def test_stop_unavailable_monitor_uses_the_open_deadline():
    df = _book(weight=6.0, n=8)
    df["Gap to Stop (%)"] = None
    when, now = CLOCKS[rw.OPEN]
    p = _playbook(_held(when), now, df)
    assert p["action"] == "MONITOR" and "in your broker before today's close and" in p["detail"]
    assert "in your broker before the report and" in _playbook(_held(when), None, df)["detail"]


def test_a_sell_signal_never_reads_as_resolved_in_the_reported_card():
    # re-pinned (SellSignalEitherOr): a reported Sell name is ACT_TODAY (relays the Act Today call),
    # never the MONITOR "no longer applies" card, so it cannot read as resolved
    when, now = CLOCKS[rw.OUT]
    p = _playbook(_held(when), now, _book(signal="Strong Sell"))
    assert p["action"] == "ACT_TODAY" and rw.NO_LONGER_APPLIES not in p["detail"]
    assert rw.SELL_SIGNAL_STANDS not in _playbook(_held(when), now)["detail"]


# --- clock boundaries through a surface ----------------------------------------------------

@pytest.mark.parametrize("when,now,expect", [
    ("bmo", _et(2026, 12, 16, 9, 29, 59), "reports before today's open; it may already be out"),
    ("bmo", _et(2026, 12, 16, 9, 30, 0), "reported this morning"),
    ("amc", _et(2026, 12, 16, 15, 59, 59), "reports after today's close"),
    ("amc", _et(2026, 12, 16, 16, 0, 0), "reports after today's close; the session has ended"),
    ("", _et(2026, 12, 16, 15, 59, 59), "reports today; the time isn't known, so it may already be out"),
    ("", _et(2026, 12, 16, 16, 0, 0), "reports today; the session has ended"),
])
def test_clock_boundaries_through_the_playbook_and_the_brief(when, now, expect):
    held = _held(when)
    pb = _playbook(held, now)
    item = _brief(held, now)
    assert pb["report_phrase"] == expect and item["report_phrase"] == expect
    keeps = rw.state(DAY0, when, now)["trim"] != "no"
    assert (pb["action"] == "REDUCE") is keeps
    assert (item["action"]["type"] == "TRIM_TO_TARGET") is keeps


def test_a_holiday_day_zero_is_closed_on_every_surface():
    xmas = date(2026, 12, 25)
    now = _et(2026, 12, 25, 10, 0)
    for when in ("amc", "bmo", ""):
        held = _held(when, today=xmas)
        pb = _playbook(held, now, today=xmas)
        assert pb["action"] == "MONITOR" and pb["report_window"] == rw.CLOSED
        assert pb["report_phrase"] == "reports today, but the market is closed today"
        item = _brief(held, now, today=xmas)
        assert item["action"] == {"type": "WATCH"} and item["report_window"] == rw.CLOSED
        assert ts.earnings_days_by_ticker(held, xmas, now_et=now) == {}


def test_a_broken_clock_fails_toward_the_sell():
    held = _held("bmo")
    naive = datetime(2026, 12, 16, 10, 0)            # a naive clock cannot be read
    pb = _playbook(held, naive)
    assert pb["report_window"] == rw.MAYBE and pb["action"] == "REDUCE"
    assert "If it hasn't reported yet" in pb["detail"]


# --- earnings_days_by_ticker / report_states_by_ticker ---------------------------------------

def test_earnings_days_omits_an_out_or_closed_day0_name_only_with_a_clock():
    for st in PAST:
        when, now = CLOCKS[st]
        held = _held(when)
        assert ts.earnings_days_by_ticker(held, DAY0, now_et=now) == {}
        assert ts.earnings_days_by_ticker(held, DAY0) == {"AAA": 0}          # no clock: legacy
        assert ts.earnings_days_by_ticker(held, DAY0, None) == {"AAA": 0}
    for st in PRE_REPORT:
        when, now = CLOCKS[st]
        assert ts.earnings_days_by_ticker(_held(when), DAY0, now_et=now) == {"AAA": 0}


def test_earnings_days_never_touches_other_days():
    now = CLOCKS[rw.OUT][1]
    for days in (-2, -1, 1, 3, 7):
        held = _held("bmo", days=days)
        assert ts.earnings_days_by_ticker(held, DAY0, now_et=now) == {"AAA": days}
    assert ts.earnings_days_by_ticker(None, DAY0, now_et=now) == {}
    assert ts.earnings_days_by_ticker({"AAA": None, "BBB": {"earnings": "soon"}}, DAY0, now_et=now) == {}


def test_report_states_by_ticker_lists_day0_names_in_any_state():
    for st in (rw.OPEN, rw.MAYBE, rw.OUT, rw.CLOSED):
        when, now = CLOCKS[st]
        out = ts.report_states_by_ticker(_held(when), DAY0, now)
        assert set(out) == {"AAA"} and out["AAA"]["state"] == st
    now = CLOCKS[rw.OPEN][1]
    assert ts.report_states_by_ticker(_held("amc", days=1), DAY0, now) == {}
    assert ts.report_states_by_ticker(_held("amc"), DAY0, None) == {}
    assert ts.report_states_by_ticker(None, DAY0, now) == {}


def test_an_omitted_day0_name_reads_as_outside_earnings_week_on_the_signals_basis():
    # OUT / CLOSED: no earnings-week trim; the standing ceiling rule (over the trigger with a
    # strong gain) is what is left, exactly as the card reads tomorrow.
    when, now = CLOCKS[rw.OUT]
    acts = [a for a in _rebalance(_held(when), now) if a["type"] == "trim"]
    assert [a["basis"] for a in acts] == ["ceiling"]
    tomorrow = [a for a in rebalance_actions(_book(), earnings_days={}) if a["type"] == "trim"]
    assert [a["basis"] for a in tomorrow] == ["ceiling"]


# --- the nav badge ---------------------------------------------------------------------------

@pytest.mark.parametrize("state,count", [(rw.OPEN, 1), (rw.MAYBE, 1), (rw.OUT, 0), (rw.CLOSED, 0)])
def test_the_nav_badge_counts_only_names_that_still_have_a_call(state, count):
    when, now = CLOCKS[state]
    assert earnings_posture_alert_count([_playbook(_held(when), now)], False) == count
    # re-pinned (SellSignalEitherOr): a Sell name still has today's Act Today call after its report
    # (ACT_TODAY in every state), so the badge counts it in OUT / CLOSED too
    assert earnings_posture_alert_count(
        [_playbook(_held(when), now, _book(signal="Sell"))], False) == 1


# --- the Act Today fold and the card text carry the condition -------------------------------------

def _fold_candidate(state):
    when, now = CLOCKS[state]
    item = _brief(_held(when), now)
    item["_fold_label"] = "TODAY"
    return act_trim_fold._candidate_from_item(item)


def test_the_folded_act_card_words_the_earnings_trim_by_state():
    c = _fold_candidate(rw.OPEN)
    assert "before today's close (" in act_trim_fold._directive_tail(c)
    assert "before the earnings report" not in act_trim_fold._directive_tail(c)
    assert act_trim_fold._first_sentence(c).endswith("before today's close.")
    c = _fold_candidate(rw.MAYBE)
    tail = act_trim_fold._directive_tail(c)
    assert tail.startswith(" If it hasn't reported yet, at minimum, trim ")
    assert tail.endswith("; if it already has, this trim no longer applies.")
    assert "if it hasn't reported yet" in act_trim_fold._first_sentence(c)
    assert "applies only if it hasn't reported yet" in act_trim_fold._cover_text(c)
    # a legacy action with no report state keeps the old text byte for byte
    legacy = {k: v for k, v in c.items() if k != "_report"}
    assert act_trim_fold._directive_tail(legacy).endswith("before the earnings report (%s)." % act_trim_fold._sh(c["trim_shares"]))
    assert "applies only" not in act_trim_fold._cover_text(legacy)


# --- alerts(): the wiring reads the report window ---------------------------------------------------

def test_alerts_day0_message_is_the_report_window_text():
    today = pf._today_et()
    now = ET.localize(datetime(today.year, today.month, today.day, 10, 0))
    held = _held("amc", today=today)
    out = [a for a in pf.alerts(_book(), held, now_et=now) if a.get("category") == "earnings"]
    rwst = ts.day0_report_state(held["AAA"], today.isoformat(), 0, now)
    level, msg = report_day.alert("AAA", today.isoformat(), rwst)
    assert out == [{"level": level, "category": "earnings", "msg": msg}]


def test_alerts_days_1_to_7_keep_their_text(monkeypatch):
    # Clock pinned to Mon 2026-12-14 10:00 ET (W1, 2026-12-18): on the real clock a Friday run put
    # "today + 1" on a Saturday, which since F-342 is a weekend-dated report (ReportDayAhead
    # phrase), not "in 1 day". From this Monday +1 Tue and +3 Thu are weekday reports; +5 is a
    # Saturday with four sessions still left, so it keeps the generic "in 5 days" text.
    monkeypatch.setattr(pf, "_today_et", lambda: DAY_MON)
    today = DAY_MON
    now = ET.localize(datetime(today.year, today.month, today.day, 10, 0))
    for days, snippet in ((1, "earnings in **1 day**"), (3, "earnings in **3 days**")):
        held = _held("amc", days=days, today=today)
        msgs = [a["msg"] for a in pf.alerts(_book(), held, now_et=now) if a.get("category") == "earnings"]
        assert len(msgs) == 1 and snippet in msgs[0] and msgs[0].endswith("decide your position size before the report")
    held = _held("amc", days=5, today=today)
    msgs = [a["msg"] for a in pf.alerts(_book(), held, now_et=now) if a.get("category") == "earnings"]
    assert msgs and "reports earnings in 5 days" in msgs[0]


# --- AST wiring: both ends --------------------------------------------------------------------------

def _tree(rel):
    return shared_tree(ROOT / rel)


def _calls(tree, name):
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            f = n.func
            nm = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
            if nm == name:
                out.append(n)
    return out


def _kw(call):
    return {k.arg for k in call.keywords if k.arg}


def _func(tree, name):
    return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)


def _names(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def test_production_calls_pass_the_clock():
    app = _tree("app.py")
    for name in ("build_earnings_playbook", "build_daily_briefing", "earnings_days_by_ticker"):
        calls = _calls(app, name)
        assert calls, name
        for c in calls:
            assert "now_et" in _kw(c), (name, c.lineno)
    (rb,) = _calls(app, "rebalance_actions")
    assert "report_states" in _kw(rb)
    (rs,) = _calls(app, "report_states_by_ticker")
    assert len(rs.args) == 3                                 # (held_data, today, now_et)
    for c in _calls(app, "alerts"):
        assert "now_et" in _kw(c)

    # The cron's picks Brief is app-only for `now_et` on purpose (test_headless_alert_engine's
    # parity set): it emails only Grow Today's new_picks, never the earnings card.
    (hl,) = _calls(_tree("stock_analyzer/headless_alert_engine.py"), "build_daily_briefing")
    assert "now_et" not in _kw(hl)

    brief = _tree("stock_analyzer/daily_briefing.py")
    rl = _calls(brief, "_review_list")
    assert len(rl) == 2 and all("now_et" in _kw(c) for c in rl)
    # the _portfolio_tuneup kwarg and (A4 C3b-1) the concentration trim's window read in _review_list
    eds = _calls(brief, "earnings_days_by_ticker")
    assert len(eds) == 2 and all("now_et" in _kw(c) for c in eds)


def test_every_builder_actually_uses_the_clock():
    ea_tree = _tree("stock_analyzer/earnings_advisor.py")
    fn = _func(ea_tree, "build_earnings_playbook")
    assert "now_et" in {a.arg for a in fn.args.args}
    (c,) = _calls(fn, "day0_report_state")
    assert "now_et" in _names(c)
    assert _calls(fn, "reported_playbook") and _calls(fn, "fields")

    rl = _func(_tree("stock_analyzer/daily_briefing.py"), "_review_list")
    assert "now_et" in {a.arg for a in rl.args.args + rl.args.kwonlyargs}
    (c,) = _calls(rl, "day0_report_state")
    assert "now_et" in _names(c)

    ts_tree = _tree("stock_analyzer/trim_sizing.py")
    ed = _func(ts_tree, "earnings_days_by_ticker")
    assert "now_et" in {a.arg for a in ed.args.args}
    assert _calls(ed, "day0_report_state") and _calls(ed, "pre_report_applies")
    assert _calls(_func(ts_tree, "report_states_by_ticker"), "day0_report_state")

    pf_tree = _tree("stock_analyzer/portfolio.py")
    al = _func(pf_tree, "alerts")
    (c,) = _calls(al, "day0_report_state")
    assert "_now" in _names(c)                                # the clock `alerts` already resolves
    rb = _func(pf_tree, "rebalance_actions")
    assert "report_states" in {a.arg for a in rb.args.args}
    assert _calls(rb, "rebalance_note")


def test_the_history_capture_keeps_its_input_unchanged():
    # rec_events_capture is a history input (DoD #8): its earnings_days stays the legacy dict.
    (c,) = _calls(_tree("stock_analyzer/rec_events_capture.py"), "earnings_days_by_ticker")
    assert "now_et" not in _kw(c) and len(c.args) == 2


def test_the_fmt_action_card_branches_on_the_state_not_a_constant():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    start = src.index("def _fmt_action(")
    body = src[start:src.index("def _render_holdings_table", start)]
    assert 'action.get("report_conditional")' in body
    assert "_report_day.conditional_card_text(_trim_txt)" in body


# =====================================================================================
# ReportDayAhead (#25 Q3, docs/plans/report-day-ahead.md): a held name that reports a LATER
# date, read by the same surfaces. The rule itself is pinned in tests/test_report_day_ahead.py.
# =====================================================================================

FRI = date(2026, 12, 18)
SAT = date(2026, 12, 19)
SUN = date(2026, 12, 20)
MON21 = date(2026, 12, 21)
FRI_LAST = _et(2026, 12, 18, 15, 59, 59)             # the last session before a Monday report
SAT_NOON = _et(2026, 12, 19, 12, 0)
SUN_LATE = _et(2026, 12, 20, 23, 59)
LAST_BMO = "reports before Monday's (Dec 21) open; today is the last session before it"
NONE_BMO = "reports before Monday's (Dec 21) open; no session is left to trim before it"
LAST_UNKNOWN = ("reports Monday (Dec 21); the time isn't known, so today is the last "
                "session sure to come before it")
MAYBE_AHEAD = ("reports Monday (Dec 21); the time isn't known, so it may be out before "
               "that session opens")


def _ahead_held(when, today):
    return _held(when, days=(MON21 - today).days, today=today)


def _cap(s):
    return s[:1].upper() + s[1:]


@pytest.mark.parametrize("when,phrase", [("bmo", LAST_BMO), ("", LAST_UNKNOWN)])
def test_the_last_session_reads_before_todays_close_on_every_surface(when, phrase):
    now = FRI_LAST
    held = _ahead_held(when, FRI)
    ph = rw.state(MON21, when, now)
    assert ph["state"] == rw.OPEN and ph["ahead"] is True and ph["phrase"] == phrase

    pb = _playbook(held, now, today=FRI)                     # Playbook: REDUCE, deadline today
    assert pb["report_window"] == rw.OPEN and pb["report_phrase"] == phrase
    assert pb["action"] == "REDUCE" and _has_count(pb["detail"])
    assert "before today's close" in pb["detail"] and "before earnings" not in pb["detail"]

    item = _brief(held, now, today=FRI)                      # Brief: a definite sized trim
    a = item["action"]
    assert a["type"] == "TRIM_TO_TARGET" and a["trim_shares"] >= 1
    assert a["report_state"] == rw.OPEN and not a.get("report_conditional")
    assert item["report_window"] == rw.OPEN and item["report_phrase"] == phrase
    assert item["headline"] == f"earnings in 3d: {phrase}, weight 19.0%"     # the date once
    assert item["priority"] == "medium"

    note = next(x for x in _rebalance(held, now, today=FRI) if x["type"] == "trim")["earnings_note"]
    assert note.startswith(_cap(phrase) + ". ") and "before the report" not in note

    # the danger alert: the phrase already carries the date, so no "(2026-12-21)" and no "today ("
    assert report_day.alert("AAA", "2026-12-21", ph) == (
        "danger", f"📅 **AAA** {phrase} — decide your position size before today's close")
    sv = report_day.signals_view("2026-12-21", ph)
    assert sv["text"].startswith("Earnings: " + phrase + " — a report this close")
    assert "today (" not in sv["text"] and "Earnings today" not in sv["text"]
    assert sv["deadline"] == "before today's close" and sv["earn_flag"] is True
    assert sv["conditional"] is False and sv["icon"] == "🔴"


def test_the_last_session_folds_into_the_act_card_with_the_deadline():
    held = _ahead_held("bmo", FRI)
    item = _brief(held, FRI_LAST, today=FRI)
    item["_fold_label"] = "in 3d"
    c = act_trim_fold._candidate_from_item(item)
    assert c["_label"] == "in 3d"
    assert "before today's close (" in act_trim_fold._directive_tail(c)
    assert act_trim_fold._first_sentence(c).endswith("before today's close.")


@pytest.mark.parametrize("now", [_et(2026, 12, 18, 16, 0, 0), SAT_NOON, SUN_LATE])
def test_the_weekend_warning_stays_visible_but_trims_nothing(now):
    today = now.date()
    held = _ahead_held("bmo", today)
    ph = rw.state(MON21, "bmo", now)
    assert ph["state"] == rw.CLOSED and ph["ahead"] is True and ph["phrase"] == NONE_BMO

    item = _brief(held, now, today=today)                    # Brief: a Watch, low, no trim
    assert item["report_window"] == rw.CLOSED and item["action"] == {"type": "WATCH"}
    assert NONE_BMO in item["headline"] and item["priority"] == "low"
    assert item["why"] == f"{_cap(NONE_BMO)}. {rw.NO_LONGER_APPLIES}"
    assert not [k for k in item if k.startswith(("_u6_", "_fold_"))]

    pb = _playbook(held, now, today=today)                   # Playbook: a MONITOR card
    assert pb["action"] == "MONITOR" and pb["watch_reason"] == "no_session"
    assert pb["report_window"] == rw.CLOSED and pb["report_phrase"] == NONE_BMO
    assert pb["detail"] == f"AAA {NONE_BMO}. {rw.NO_LONGER_APPLIES}"
    assert not _has_count(pb["detail"]) and pb["institutional_lens"] == report_day.PASSED_LENS

    assert report_day.alert("AAA", "2026-12-21", ph) == (       # the alert stays a warning
        "warning", f"📅 **AAA** {NONE_BMO} — the pre-report call no longer applies")
    sv = report_day.signals_view("2026-12-21", ph)
    assert sv["icon"] == "🟡" and sv["earn_flag"] is False
    assert sv["text"] == f"Earnings: {NONE_BMO}. {rw.NO_LONGER_APPLIES}"

    ew = [a for a in _rebalance(held, now, today=today)
          if a["type"] == "trim" and a["basis"] in ("earnings_week", "standing_in_window")]
    assert ew == []                                          # no earnings-week rebalance trim


def test_the_weekend_playbook_card_keeps_its_exit_at_the_open_line():
    # app.py shows "If the report is negative, be prepared to exit at the open." unless the card's
    # watch_reason is "reported". The weekend card is true before an UNRELEASED report, so its
    # reason is "no_session", not "reported".
    held = _ahead_held("bmo", SAT)
    assert _playbook(held, SAT_NOON, today=SAT)["watch_reason"] == "no_session"
    out_held = _held("bmo")
    assert _playbook(out_held, CLOCKS[rw.OUT][1])["watch_reason"] == "reported"
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    assert '_pb.get("watch_reason") == "reported"' in src


@pytest.mark.parametrize("now", [_et(2026, 12, 18, 16, 0, 0), SAT_NOON, SUN_LATE])
def test_unknown_timing_over_the_weekend_is_a_conditional_trim(now):
    today = now.date()
    held = _ahead_held("", today)
    ph = rw.state(MON21, "", now)
    assert ph["state"] == rw.MAYBE and ph["ahead"] is True and ph["phrase"] == MAYBE_AHEAD

    item = _brief(held, now, today=today)
    a = item["action"]
    assert a["type"] == "TRIM_TO_TARGET" and a["report_conditional"] is True
    assert a["report_phrase"] == MAYBE_AHEAD and item["report_window"] == rw.MAYBE
    assert item["why"].startswith(f"{_cap(MAYBE_AHEAD)}. If it hasn't reported yet, trim ")

    pb = _playbook(held, now, today=today)
    assert pb["action"] == "REDUCE" and "If it hasn't reported yet, " in pb["detail"]

    note = next(x for x in _rebalance(held, now, today=today) if x["type"] == "trim")["earnings_note"]
    assert note.startswith(_cap(MAYBE_AHEAD) + ". If it hasn't reported yet, sell ")

    assert report_day.alert("AAA", "2026-12-21", ph) == (
        "danger", f"📅 **AAA** {MAYBE_AHEAD} — if it hasn't reported yet, decide your position "
                  "size before the report")
    sv = report_day.signals_view("2026-12-21", ph)
    assert sv["conditional"] is True and sv["deadline"] == "before the report"
    assert sv["text"].startswith("Earnings: " + MAYBE_AHEAD)


def test_maybe_ahead_trim_never_counts_as_a_definite_sale():
    item = _brief(_ahead_held("", SAT), SAT_NOON, today=SAT)
    assert rw.is_conditional_trim(item) is True


def test_day0_alert_and_signals_text_are_byte_identical():
    # ReportDayAhead leaves the day-0 strings alone ("ahead" False): same text as before.
    now = _et(2026, 12, 16, 10, 0)
    st = rw.state(DAY0, "amc", now)
    assert st["ahead"] is False
    assert report_day.alert("AAA", "2026-12-16", st) == (
        "danger", "📅 **AAA** earnings today (2026-12-16), reports after today's close "
                  "— decide your position size before today's close")
    assert report_day.signals_view("2026-12-16", st)["text"].startswith(
        "Earnings today (2026-12-16): reports after today's close — a report this close")
    out = rw.state(DAY0, "bmo", now)
    assert report_day.signals_view("2026-12-16", out)["text"] == (
        f"Earnings today (2026-12-16): {out['phrase']}. {rw.NO_LONGER_APPLIES}")
    assert report_day.alert("AAA", "2026-12-16", out) == (
        "warning", f"📅 **AAA** {out['phrase']} (2026-12-16) — the pre-report call no longer applies")
    mb = rw.state(DAY0, "", now)
    assert report_day.alert("AAA", "2026-12-16", mb)[1].startswith(
        "📅 **AAA** reports today; the time isn't known, so it may already be out (2026-12-16)")


# --- a call that was NOT_TODAY before is still byte-identical ---------------------------------------

@pytest.mark.parametrize("when,now,today", [
    ("amc", _et(2026, 12, 17, 17, 0), date(2026, 12, 17)),        # Thu after the close, Fri AMC
    ("amc", _et(2026, 12, 17, 12, 0), date(2026, 12, 17)),        # Thu session, Fri AMC
    ("bmo", _et(2026, 12, 16, 11, 0), DAY0),                      # Wed, a Friday BMO: not the last session
    ("", _et(2026, 12, 16, 11, 0), DAY0),                         # Wed, a Friday unknown
    ("amc", SAT_NOON, SAT),                                       # Sat, a Monday AMC
])
def test_not_today_cases_a_session_ahead_equal_the_no_clock_output(when, now, today):
    d = FRI if today < FRI else MON21
    held = _held(when, days=(d - today).days, today=today)
    assert rw.state(d, when, now)["state"] == rw.NOT_TODAY
    assert _playbook(held, now, today=today) == _playbook(held, None, today=today)
    assert _brief(held, now, today=today) == _brief(held, None, today=today)
    assert _rebalance(held, now, today=today) == _rebalance(held, None, today=today)


# --- the buy gates keep reading calendar days ---------------------------------------------------------------

@pytest.mark.parametrize("now", [SAT_NOON, _et(2026, 12, 18, 16, 0, 0),
                                 _et(2026, 12, 21, 9, 29, 59)])
def test_a_no_session_left_name_still_holds_the_buy_gates(now):
    from stock_analyzer import entry_eligibility as ee
    from stock_analyzer import signal_reconciliation as sr
    from stock_analyzer.daily_briefing import _days_until
    today = now.date()
    held = _held("bmo", days=(MON21 - today).days, today=today)
    days = (MON21 - today).days
    st = rw.state(MON21, "bmo", now)
    if today < MON21:
        assert st["state"] == rw.CLOSED          # the sell side says: no session left
    else:
        assert st["state"] == rw.CLOSED and st["ahead"] is False       # day 0, pre-open
    assert ts.earnings_days_by_ticker(held, today, now_et=now) == {}
    # ... but the buy side computes its own calendar days and still sees the report coming
    assert ee.check_earnings({"earnings_days": days})["reason"] == (
        "earnings today" if days == 0 else f"earnings in {days}d")
    assert ee.check_earnings({"earnings_days": days})["kind"] == "hold"
    assert _days_until(MON21.isoformat(), today) == days
    if days:
        r = sr.reconcile_signals("AAA", 70.0, momentum_signal="Buy", composite_score=75.0,
                                 composite_signal="Strong Buy", earnings_days=days)
        assert r["verdict"] == "caution" and r["label"] == f"⚠️ Caution — Earnings in {days}d"


def test_the_buy_gates_never_read_the_report_window():
    for rel in ("entry_eligibility", "signal_reconciliation", "redeploy_buy_check",
                "watchlist_advisor"):
        src = (ROOT / "stock_analyzer" / f"{rel}.py").read_text(encoding="utf-8")
        for name in ("report_window", "day0_report_state", "earnings_days_by_ticker"):
            assert name not in src, (rel, name)
    brief = _tree("stock_analyzer/daily_briefing.py")
    # the _portfolio_tuneup kwarg + (A4 C3b-1) the concentration trim's window read in _review_list
    assert len(_calls(brief, "earnings_days_by_ticker")) == 2


# --- MLK Friday: days 4 is the last session ----------------------------------------------------------------------

MLK_FRI = date(2027, 1, 15)
MLK_TUE = date(2027, 1, 19)


def test_mlk_friday_reaches_the_open_ahead_danger_alert_and_a_medium_brief_card(monkeypatch):
    now = _et(2027, 1, 15, 15, 59, 59)
    held = _held("bmo", days=4, today=MLK_FRI)
    monkeypatch.setattr(pf, "_today_et", lambda: MLK_FRI)
    msgs = [a for a in pf.alerts(_book(), held, now_et=now) if a.get("category") == "earnings"]
    phrase = "reports before Tuesday's (Jan 19) open; today is the last session before it"
    assert msgs == [{"level": "danger", "category": "earnings",
                     "msg": f"📅 **AAA** {phrase} — decide your position size before today's close"}]
    item = _brief(held, now, today=MLK_FRI)                  # days 4 > EARNINGS_CRITICAL_DAYS
    assert item["priority"] == "medium" and item["report_window"] == rw.OPEN
    # the same name an hour after the close: a warning, a low Watch
    later = _et(2027, 1, 15, 16, 0)
    msgs = [a for a in pf.alerts(_book(), held, now_et=later) if a.get("category") == "earnings"]
    assert [m["level"] for m in msgs] == ["warning"]
    assert _brief(held, later, today=MLK_FRI)["priority"] == "low"
    # an after-close Tuesday reporter keeps the days-4 warning tier (Tuesday's session comes first)
    held_amc = _held("amc", days=4, today=MLK_FRI)
    msgs = [a for a in pf.alerts(_book(), held_amc, now_et=now) if a.get("category") == "earnings"]
    assert [m["level"] for m in msgs] == ["warning"] and "reports earnings in 4 days" in msgs[0]["msg"]
    assert _brief(held_amc, now, today=MLK_FRI)["priority"] == "low"


def test_alerts_one_session_ahead_uses_the_report_window_text(monkeypatch):
    monkeypatch.setattr(pf, "_today_et", lambda: SAT)
    held = _ahead_held("bmo", SAT)
    out = [a for a in pf.alerts(_book(), held, now_et=SAT_NOON) if a.get("category") == "earnings"]
    assert out == [{"level": "warning", "category": "earnings",
                    "msg": f"📅 **AAA** {NONE_BMO} — the pre-report call no longer applies"}]


# --- the rebalancer reads the day-ahead state through earnings_days -----------------------------------------------------

def test_rebalance_trim_carries_the_ahead_report_state():
    held = _ahead_held("bmo", FRI)
    trims = [a for a in _rebalance(held, FRI_LAST, today=FRI) if a["type"] == "trim"]
    ew = [a for a in trims if a["basis"] in ("earnings_week", "standing_in_window")]
    assert len(ew) == 1 and ew[0]["report_window"] == rw.OPEN and ew[0]["earnings_days"] == 3


def test_the_rebalancer_condition_is_not_only_day_zero():
    src = (ROOT / "stock_analyzer" / "portfolio.py").read_text(encoding="utf-8")
    assert "if _ed is not None else None" in src and "if _ed == 0 else None" not in src


# --- wiring and versions ------------------------------------------------------------------------------------------------

def test_the_brief_priority_reads_ahead_pre_report():
    rl = _func(_tree("stock_analyzer/daily_briefing.py"), "_review_list")
    assert any(c for c in _calls(rl, "ahead_pre_report"))


def test_synth_schema_version_is_bumped_for_report_day_ahead():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    m = re.search(r"_SYNTH_SCHEMA_VER = (\d+)  # bumped: ([^:]+): ", src)
    # 71 -> 72 by ClusterWeightUncapped C4b, 72 -> 73 by RiskOffRepeatsAfterLog C1, 73 -> 74 by RiskOffCompoundsAcrossSessions C2, 74 -> 75 by A4 C2, 75 -> 76 by FixedPctTrimRepeatsAfterLog C1; C4b's entry
    # is now "was 72:", C2a's "was 71:", batch 1d's "was 70:"
    # 76 -> 77 by A4 C3b-1; FixedPctTrimRepeatsAfterLog C1's entry is now "was 76:"
    # 77 -> 78 by FixedPct C2; A4 C3b-1's entry is now "was 77:"
    assert m and int(m.group(1)) == 93   # 92 -> 93 by D1 C6 (D2); 91 -> 92 by WatchlistHeldSetIgnoresBroker A1; 90 -> 91 by B-W1; 89 -> 90 by DisputeGraceRepeats (S2b day 2); 88 -> 89 by CondClauseNotRebased (B-F); 87 -> 88 by XcheckStraddleStop (S2b); 86 -> 87 by FallingNameEnterNow D1 C3+C4; 85 -> 86 by WithheldCompositeSellUnchecked (S1); 84 -> 85 by MacroTrimRepeatsAfterLog (S3); 83 -> 84 by BreachBuildMarginSplit (S2a); 82 -> 83 by WatchlistFitBlockHedge + GroupCapUnnamedBehindHold C3
    # 79 -> 80 by A6 C2: its reason is first (the pattern's group 2 runs to the first colon, so it
    # carries the "; was 79" link text); SellSignalEitherOr's entry is now "was 79:"
    assert m.group(2).startswith("D1 C6 (D2), ") and m.group(2).endswith("; was 92")   # 92 -> 93 by D1 C6 (D2) (the pattern's group 2 runs to its first colon, so it carries the "; was 92" link text)
    assert "; was 92: WatchlistHeldSetIgnoresBroker A1: " in src   # 91 -> 92 by it
    assert "; was 91: B-W1 (DeRiskUnreadYourself and CheckBeforeActingEngineLines), " in src   # 90 -> 91 by B-W1; DisputeGraceRepeats (S2b day 2) is now "was 90:"
    assert "; was 90: DisputeGraceRepeats (S2b day 2), " in src   # 89 -> 90 by it; CondClauseNotRebased (B-F) is "was 89:"
    assert "; was 89: CondClauseNotRebased (B-F), " in src   # 88 -> 89 by it; XcheckStraddleStop (S2b) is "was 88:"
    assert "; was 88: XcheckStraddleStop (S2b), " in src
    assert "; was 87: FallingNameEnterNow D1 C3+C4, " in src
    assert "; was 86: WithheldCompositeSellUnchecked (S1), " in src   # 85 -> 86 by it; MacroTrimRepeatsAfterLog (S3) is "was 85:"
    assert "; was 85: MacroTrimRepeatsAfterLog (S3), " in src   # 84 -> 85 by it; BreachBuildMarginSplit (S2a) is "was 84:"
    assert "; was 84: BreachBuildMarginSplit (S2a), " in src   # 83 -> 84 by it; WatchlistFitBlockHedge + GroupCapUnnamedBehindHold C3 is "was 83:"
    assert "; was 83: WatchlistFitBlockHedge + GroupCapUnnamedBehindHold C3, " in src   # 82 -> 83 by it; XcheckGrowTodaySize C3b is "was 82:"
    assert "; was 82: XcheckGrowTodaySize C3b, " in src   # 81 -> 82 by XcheckGrowTodaySize C3b; RiskAdvisorElevatedVsRoom C3 is now "was 81:" (80 -> 81 by it; A6 C2 is "was 80:")
    assert "was 79: SellSignalEitherOr: " in src
    # FixedPct C2's entry is "was 78:"
    assert "was 78: FixedPct C2, fixed trims count sales since the last high" in src
    assert "was 77: A4 C3b-1: " in src
    assert "was 76: FixedPctTrimRepeatsAfterLog C1: " in src
    assert "was 75: A4 C2: " in src
    assert "was 74: RiskOffCompoundsAcrossSessions C2: " in src
    assert "was 73: RiskOffRepeatsAfterLog C1: " in src
    assert "was 72: ClusterWeightUncapped C4b: " in src
    assert "was 71: ClusterWeightUncapped C2a: " in src
    assert "was 70: batch 1d: " in src
    assert "was 69: ReportDayAhead: a Brief earnings card" in src
    assert "was 68: #25: Brief earnings actions gained report_window" in src

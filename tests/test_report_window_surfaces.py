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
from tests._ast_cache import parse_file_cached

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parents[1]

DAY0 = date(2026, 12, 16)          # a Wednesday, a trading day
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


def test_exit_card_per_state():
    df = _book(signal="Sell")
    when, now = CLOCKS[rw.OPEN]
    assert "**Sell all 100 shares before today's close.**" in _playbook(_held(when), now, df)["detail"]
    when, now = CLOCKS[rw.MAYBE]
    d = _playbook(_held(when), now, df)["detail"]
    assert ("**If it hasn't reported yet, sell all 100 shares before the report; "
            "if it already has, this sale no longer applies.** " + rw.SELL_SIGNAL_STANDS) in d
    for st in PAST:
        when, now = CLOCKS[st]
        p = _playbook(_held(when), now, df)
        assert p["action"] == "MONITOR" and "Sell all" not in p["detail"]
        assert p["detail"].endswith(rw.SELL_SIGNAL_STANDS) and not _has_count(p["detail"].split(". ")[0])
    legacy = _playbook(_held("amc"), None, df)
    assert "**Sell all 100 shares before the report.**" in legacy["detail"]


def test_weak_fundamentals_trim_sentence_per_state():
    df = _book(weight=6.0, n=8)
    df.loc[0, "Score"] = 30.0
    for st, expect in ((rw.OPEN, "before today's close."), (rw.MAYBE, "If it hasn't reported yet, ")):
        when, now = CLOCKS[st]
        p = _playbook(_held(when), now, df)
        assert p["action"] == "REDUCE", p["detail"]
        assert expect in p["detail"]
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
    when, now = CLOCKS[rw.OUT]
    p = _playbook(_held(when), now, _book(signal="Strong Sell"))
    assert rw.SELL_SIGNAL_STANDS in p["detail"]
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
    assert earnings_posture_alert_count(
        [_playbook(_held(when), now, _book(signal="Sell"))], False) == count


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


def test_alerts_days_1_to_7_keep_their_text():
    today = pf._today_et()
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
    return parse_file_cached(ROOT / rel)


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
    (ed,) = _calls(brief, "earnings_days_by_ticker")
    assert "now_et" in _kw(ed)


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

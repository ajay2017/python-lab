"""BreachTimingMemoAfterClose: `breach_retime` re-decides a memoized stop-breach card's and a
Signals breach alert's timing words at the render clock (the Brief / alert list is memoized at
Home's build clock, and Summary / Signals render the memo without a rebuild).

Clocks are aware America/New_York datetimes.  Wed 2026-12-09: previous trading day Tue 12-08,
next Thu 12-10.  Fri 2026-12-11: next session Mon 12-14.  Thu 2026-12-24 is a half day (close
13:00); 12-25 is a holiday, so the next session after it is Mon 12-28."""
import copy
from datetime import date, datetime

import pandas as pd
import pytest

from stock_analyzer import breach_retime as br
from stock_analyzer import portfolio as pf
from stock_analyzer import signals_headline as sh
from stock_analyzer import stop_breach_text as sbtext
from stock_analyzer import stop_breach_timing as sbt
from stock_analyzer import trim_sizing
from stock_analyzer.act_today_view import act_today_view
from stock_analyzer.market_time import ET

pytestmark = pytest.mark.fast


def at(y, mo, d, h=10, mi=0):
    return ET.localize(datetime(y, mo, d, h, mi))


WED = (2026, 12, 9)
BELOW, ABOVE = 99.0, 105.0


def _row(close=BELOW, last_session="2026-12-08", ticker="ABC", stop=100.0):
    return pd.Series({"Ticker": ticker, "Stop": stop, "Stop Type": "ATR Stop",
                      "Stop Last Close": close, "Stop Last Session": last_session})


def _card(row, now, shares=2.0, why="Price $99.00 is below the stop $100.00."):
    """The stop-breach card the way `daily_briefing` builds it, at the clock `now`."""
    t = sbt.decide_for_row(row, now)
    d = sbt.directive(t, trim_sizing.fmt_shares(shares))
    return {"priority": "critical", "icon": "🛑", "ticker": str(row["Ticker"]),
            "kind": "stop_breach", "action": sbt.action(t), "directive": d, "why": why,
            "trigger": sbt.trigger(t), "weight": 5.0, "pnl_pct": -3.0, "shares": shares,
            "breach_timing": t, "reason": f"{d} {why}"}


def _fresh(card, row, now):
    return sbt.decide_for_row(row, now)


# ── 1. the bug ───────────────────────────────────────────────────────────────
def test_a_1550_sell_now_card_read_at_1800_says_the_next_open():
    row = _row()
    card = _card(row, at(*WED, 15, 50))
    assert card["breach_timing"]["when"] == sbt.SELL_NOW
    assert card["directive"].startswith("Sell all 2 shares now")
    out = br.retime_card(card, row, at(*WED, 18, 0))
    new_t = sbt.decide_for_row(row, at(*WED, 18, 0))
    assert new_t["when"] == sbt.NEXT_OPEN
    assert out["directive"] == sbt.directive(new_t, "2")
    assert "Thu Dec 10" in out["directive"]
    assert "now" not in out["directive"]
    assert out["breach_timing"] == new_t
    assert out["action"] == sbt.action(new_t) and out["trigger"] == sbt.trigger(new_t)


# ── 2. Friday and the half day ───────────────────────────────────────────────
def test_friday_1550_read_at_1800_names_monday():
    row = _row(last_session="2026-12-10")
    out = br.retime_card(_card(row, at(2026, 12, 11, 15, 50)), row, at(2026, 12, 11, 18, 0))
    assert "Mon Dec 14" in out["directive"] and "now" not in out["directive"]


def test_half_day_after_the_1300_close_names_monday_dec_28():
    row = _row(last_session="2026-12-23")
    card = _card(row, at(2026, 12, 24, 12, 50))
    assert card["breach_timing"]["when"] == sbt.SELL_NOW
    out = br.retime_card(card, row, at(2026, 12, 24, 13, 5))
    assert out["breach_timing"]["when"] == sbt.NEXT_OPEN
    assert "Mon Dec 28" in out["directive"]


# ── 3. pre-open build read in session ────────────────────────────────────────
def test_pre_open_close_cause_read_at_1000_says_sell_now():
    row = _row()
    card = _card(row, at(*WED, 8, 0))
    assert card["breach_timing"]["when"] == sbt.TODAY_OPEN
    assert "today's open" in card["directive"]
    out = br.retime_card(card, row, at(*WED, 10, 0))
    assert out["breach_timing"]["when"] == sbt.SELL_NOW
    assert out["directive"].startswith("Sell all 2 shares now")
    assert out["directive"] == sbt.directive(sbt.decide_for_row(row, at(*WED, 10, 0)), "2")


def test_pre_open_intraday_cause_read_at_1000_says_the_intraday_lead():
    row = _row(close=ABOVE)
    card = _card(row, at(*WED, 8, 0))
    assert card["breach_timing"]["when"] == sbt.WATCH_CLOSE
    assert card["directive"].startswith("Below the stop before the open")
    out = br.retime_card(card, row, at(*WED, 10, 0))
    assert out["directive"].startswith("Below the stop intraday; if it closes below")
    assert out["action"] == sbt.action(out["breach_timing"])
    assert out["trigger"] == sbt.trigger(out["breach_timing"])


# ── 4. idempotence: Home equivalence ─────────────────────────────────────────
@pytest.mark.parametrize("now", [at(*WED, 8, 0), at(*WED, 10, 0), at(*WED, 15, 50),
                                 at(*WED, 18, 0)])
@pytest.mark.parametrize("close", [BELOW, ABOVE, None])
def test_retime_at_the_build_clock_changes_nothing(now, close):
    row = _row(close=close)
    card = _card(row, now)
    assert br.retime_card(card, row, now) is card      # same phase: nothing to re-decide


# ── 5. guards return the SAME object ─────────────────────────────────────────
def test_guards_return_the_same_object():
    row = _row()
    now = at(*WED, 18, 0)
    card = _card(row, at(*WED, 15, 50))
    other = dict(card, kind="sell_signal")
    assert br.retime_card(other, row, now) is other
    assert br.retime_card(card, None, at(*WED, 15, 55)) is card     # same phase, no row
    rewritten = dict(card, directive=card["directive"] + " Folded note.")
    assert br.retime_card(rewritten, row, now) is rewritten
    naive = datetime(2026, 12, 9, 18, 0)
    assert br.retime_card(card, row, naive) is card
    assert br.retime_card(card, row, None) is card
    no_t = {k: v for k, v in card.items() if k != "breach_timing"}
    assert br.retime_card(no_t, row, now) is no_t
    for bad in ({"when": "nonsense"}, "x", None, {}):
        c = dict(card, breach_timing=bad)
        assert br.retime_card(c, row, now) is c
    assert br.retime_card("not a dict", row, now) == "not a dict"
    assert br.retime_card(None, row, now) is None


def test_a_rewritten_action_or_trigger_keeps_its_own_words_but_directive_still_retimes():
    row = _row()
    card = _card(row, at(*WED, 15, 50))
    card["action"] = "SELL — Stop Breached (custom)"
    card["trigger"] = "custom trigger"
    out = br.retime_card(card, row, at(*WED, 18, 0))
    assert out["action"] == "SELL — Stop Breached (custom)"
    assert out["trigger"] == "custom trigger"
    assert "Thu Dec 10" in out["directive"]


# ── 6. no mutation ───────────────────────────────────────────────────────────
def test_retime_card_never_mutates_its_input():
    row = _row()
    card = _card(row, at(*WED, 15, 50))
    before = copy.deepcopy(card)
    out = br.retime_card(card, row, at(*WED, 18, 0))
    assert out is not card and card == before
    assert out["directive"] != card["directive"]


# ── 7. reason prefix swap ────────────────────────────────────────────────────
def test_reason_prefix_is_swapped_and_the_why_stays():
    row = _row()
    card = _card(row, at(*WED, 15, 50))
    out = br.retime_card(card, row, at(*WED, 18, 0))
    assert out["reason"] == f"{out['directive']} {card['why']}"


def test_a_reason_that_does_not_start_with_the_directive_stays():
    row = _row()
    card = _card(row, at(*WED, 15, 50))
    card["reason"] = "Something else entirely."
    out = br.retime_card(card, row, at(*WED, 18, 0))
    assert out["reason"] == "Something else entirely."
    assert "Thu Dec 10" in out["directive"]


# ── 8. retime_cards ──────────────────────────────────────────────────────────
def _df(*rows):
    return pd.DataFrame(list(rows))


def test_retime_cards_matches_ticker_ignoring_case_and_spaces():
    row = _row()
    card = _card(row, at(*WED, 15, 50))
    card["ticker"] = " abc "
    df = _df(dict(row, Ticker="  ABC"))
    out = br.retime_cards([card], df, at(*WED, 18, 0))
    assert out[0] is not card and "Thu Dec 10" in out[0]["directive"]


def test_retime_cards_unchanged_when_nothing_matches_or_inputs_missing():
    row = _row()
    card = _card(row, at(*WED, 15, 50))
    now = at(*WED, 18, 0)
    same_phase = at(*WED, 15, 55)
    assert br.retime_cards([card], _df(dict(row, Ticker="XYZ")), same_phase)[0] is card
    assert br.retime_cards([card], None, same_phase)[0] is card
    assert br.retime_cards([card], pd.DataFrame(), same_phase)[0] is card
    assert br.retime_cards([card], pd.DataFrame({"Other": [1]}), same_phase)[0] is card
    items = [card]
    out = br.retime_cards(items, _df(dict(row)), None)
    assert out == items and out is not items and out[0] is card


# ── 9. retime_alerts ─────────────────────────────────────────────────────────
_H = [{"Ticker": "AAA", "Shares": 10, "Avg Cost ($)": 80.0}]
_LOADED = {"AAA": {"current_price": 100.0, "stop": 90.0, "atr": 3.0, "sector": "Technology",
                   "rec": {"icon": "🟢", "label": "Buy"}, "total": 70}}


def _hs(stop, last_close, last_session):
    return {"stop": stop, "label": "Trailing Stop", "basis": "full", "binding": "trailing",
            "note": "", "since": date(2026, 9, 1), "atr_last": 2.5, "hw_close": 110.0,
            "components": {"entry": 80.0, "trailing": stop, "ratchet": None},
            "last_close": last_close, "last_session": last_session}


def _port(last_close=95.0, stop=102.5, last_session=date(2026, 12, 8)):
    return pf.build_portfolio_df(_H, _LOADED, held_stops={
        "AAA": _hs(stop, last_close, last_session)})


def _stop_alert(df, now):
    out = [a for a in pf.alerts(df, None, now_et=now) if a["category"] == "stop"]
    assert len(out) == 1
    return out[0]


def test_a_1550_alert_read_at_1800_is_rebuilt_and_no_longer_says_sell_now():
    df = _port()
    a = _stop_alert(df, at(*WED, 15, 50))
    assert a["timing"]["when"] == sbt.SELL_NOW and "sell now" in a["msg"]
    now = at(*WED, 18, 0)
    out = br.retime_alerts([a], df, now)
    new_t = sbt.decide_for_row(df.iloc[0], now, stop=a["stop"])
    assert out[0] is not a and out[0]["timing"] == new_t
    assert out[0]["msg"] == sbtext.alert_breach_msg("AAA", a["gap"], a["stop"], timing=new_t)
    assert "sell now" not in out[0]["msg"] and "Thu Dec 10" in out[0]["msg"]
    head = sh.decide(None, out, False, brief_state="ok", active_breach={"AAA"})
    assert "sell now" not in head["text"] and "Thu Dec 10" in head["text"]
    line = sh.alert_line(out[0], brief_state="ok", active_breach={"AAA"})
    assert "sell now" not in line
    # the memo, unretimed, still carried the build-clock words
    assert "sell now" in sh.decide(None, [a], False, brief_state="ok",
                                   active_breach={"AAA"})["text"]


def test_alert_passthrough_cases():
    df = _port()
    now = at(*WED, 18, 0)
    a = _stop_alert(df, at(*WED, 15, 50))
    plain = {"level": "warning", "category": "concentration", "ticker": "AAA", "msg": "x"}
    legacy = {k: v for k, v in a.items() if k not in ("gap", "stop")}
    edited = dict(a, msg=a["msg"] + " (edited)")
    out = br.retime_alerts([plain, legacy, edited, a], df, now)
    assert out[0] is plain and out[1] is legacy and out[2] is edited and out[3] is not a
    naive = br.retime_alerts([a], df, datetime(2026, 12, 9, 18, 0))
    assert naive[0] is a
    same_phase = at(*WED, 15, 55)
    assert br.retime_alerts([a], None, same_phase)[0] is a
    assert br.retime_alerts([a], pd.DataFrame(), same_phase)[0] is a


def test_alerts_none_in_none_out_and_now_none_copies():
    df = _port()
    a = _stop_alert(df, at(*WED, 15, 50))
    assert br.retime_alerts(None, df, at(*WED, 18, 0)) is None
    lst = [a]
    out = br.retime_alerts(lst, df, None)
    assert out == lst and out is not lst


def test_retime_alerts_does_not_mutate_the_input_list_or_alerts():
    df = _port()
    a = _stop_alert(df, at(*WED, 15, 50))
    lst = [a]
    snap = copy.deepcopy(lst)
    out = br.retime_alerts(lst, df, at(*WED, 18, 0))
    assert out is not lst and lst == snap and lst[0] is a


def test_retime_alerts_at_the_build_clock_changes_nothing():
    df = _port()
    now = at(*WED, 15, 50)
    a = _stop_alert(df, now)
    assert br.retime_alerts([a], df, now) == [a]


# ── 10. portfolio.alerts carries gap and stop ────────────────────────────────
def test_breached_alert_carries_gap_and_stop():
    df = _port()
    a = _stop_alert(df, at(*WED, 15, 50))
    assert a["gap"] == df.iloc[0]["Gap to Stop (%)"] and a["gap"] <= 0
    assert a["stop"] == df.iloc[0]["Stop"]


# ── 11. act_today_view ───────────────────────────────────────────────────────
def test_act_today_view_retimes_a_stop_breach_card_at_now():
    row = _row(ticker="AAPL")
    card = _card(row, at(*WED, 15, 50))
    pe = pd.DataFrame([dict(row, **{"Gap to Stop (%)": -1.0})])
    brief = {"act_today": [card], "review_list": []}

    def view(now):
        return act_today_view(brief, False, pe, {}, 2.0, now=now)

    old = view(None)
    assert old["active"][0]["directive"] == card["directive"]
    new = view(at(*WED, 18, 0))
    new_t = sbt.decide_for_row(row, at(*WED, 18, 0))
    assert new["active"][0]["directive"] == sbt.directive(new_t, "2")
    assert "Thu Dec 10" in new["active"][0]["directive"]
    assert "now" not in new["active"][0]["directive"]
    assert brief["act_today"][0]["directive"] == card["directive"]   # the memo is untouched


# ── 12. conditional words stay conditional after the close ───────────────────
# The memo's row predates today's close, so it can't tell whether today closed below the stop:
# a WATCH_CLOSE / CHECK_CLOSE card or alert must not turn into an unconditional next-open sale.
def test_an_intraday_watch_close_card_built_at_1550_keeps_its_words_after_the_close():
    row = _row(close=ABOVE)
    card = _card(row, at(*WED, 15, 50))
    assert card["breach_timing"]["when"] == sbt.WATCH_CLOSE
    assert sbt.decide_for_row(row, at(*WED, 18, 0))["when"] == sbt.NEXT_OPEN
    assert br.retime_card(card, row, at(*WED, 18, 0)) is card


def test_an_intraday_watch_close_alert_built_at_1550_keeps_its_words_after_the_close():
    df = _port(last_close=108.0)
    a = _stop_alert(df, at(*WED, 15, 50))
    assert a["timing"]["when"] == sbt.WATCH_CLOSE
    assert br.retime_alerts([a], df, at(*WED, 18, 0))[0] is a


def test_a_pre_open_watch_close_card_never_reread_keeps_its_words_at_1800():
    row = _row(close=ABOVE)
    card = _card(row, at(*WED, 8, 0))
    assert card["breach_timing"]["when"] == sbt.WATCH_CLOSE
    assert br.retime_card(card, row, at(*WED, 18, 0)) is card


def test_a_pre_open_watch_close_card_read_in_session_still_retimes():
    row = _row(close=ABOVE)
    card = _card(row, at(*WED, 8, 0))
    out = br.retime_card(card, row, at(*WED, 10, 0))
    assert out is not card and out["directive"].startswith("Below the stop intraday")


# ── 13. a CHECK_CLOSE card re-words to a closed-market conditional (never "now") ──
def _after_t(old_t, now):
    """The expected re-timed decision: the old CHECK_CLOSE call in the new phase."""
    new_t = sbt.decide_for_row(_row(close=None), now)
    return {**old_t, "phase": new_t["phase"], "next_session": new_t["next_session"]}


def test_a_check_close_card_built_in_session_is_reworded_after_the_close():
    row = _row(close=None)
    card = _card(row, at(*WED, 10, 0))
    old_t = card["breach_timing"]
    assert old_t["when"] == sbt.CHECK_CLOSE and "Sell all 2 shares now if" in card["directive"]
    out = br.retime_card(card, row, at(*WED, 18, 0))
    assert out is not card
    t2 = _after_t(old_t, at(*WED, 18, 0))
    assert out["breach_timing"] == t2 and t2["when"] == sbt.CHECK_CLOSE
    assert out["directive"] == sbt.directive(t2, "2")
    assert out["directive"] == (
        "Sell all 2 shares at the next open (Thu Dec 10) if Tuesday's close or today's close "
        "was at or below the stop then in force; the app couldn't confirm Tuesday's close and "
        "this page hasn't read today's — open 🏠 Home to re-check.")
    assert " now" not in out["directive"] and not out["directive"].lower().startswith("now")
    assert "Thu Dec 10" in out["directive"] and " if " in out["directive"]
    assert out["action"] == sbt.action(t2) and out["trigger"] == sbt.trigger(t2)
    assert out["reason"] == f"{out['directive']} {card['why']}"


def test_a_check_close_card_on_the_half_day_names_monday_dec_28():
    row = _row(close=None, last_session="2026-12-23")
    card = _card(row, at(2026, 12, 24, 12, 50))
    assert card["breach_timing"]["when"] == sbt.CHECK_CLOSE
    out = br.retime_card(card, row, at(2026, 12, 24, 13, 5))
    assert "Mon Dec 28" in out["directive"] and " now" not in out["directive"]
    assert " if " in out["directive"] and "Wednesday's close" in out["directive"]


def test_a_check_close_alert_is_reworded_after_the_close_and_the_headline_never_says_sell_now():
    df = _port(last_close=None)
    a = _stop_alert(df, at(*WED, 10, 0))
    assert a["timing"]["when"] == sbt.CHECK_CLOSE and "sell now if" in a["msg"]
    out = br.retime_alerts([a], df, at(*WED, 18, 0))
    assert out[0] is not a and out[0]["timing"]["when"] == sbt.CHECK_CLOSE
    t2 = {**a["timing"], "phase": out[0]["timing"]["phase"],
          "next_session": out[0]["timing"]["next_session"]}
    assert out[0]["timing"] == t2 and out[0]["timing"]["phase"] == "after_close"
    assert out[0]["msg"] == sbtext.alert_breach_msg("AAA", a["gap"], a["stop"], timing=t2)
    assert "sell now" not in out[0]["msg"] and "Thu Dec 10" in out[0]["msg"]
    head = sh.decide(None, out, False, brief_state="ok", active_breach={"AAA"})
    assert "sell now" not in head["text"] and "Thu Dec 10" in head["text"]
    assert "$" not in sbt.clause(out[0]["timing"])


# ── 14. the phase gate and a missing row ─────────────────────────────────────
def test_a_same_phase_read_with_a_different_row_is_unchanged():
    row = _row(stop=100.0)
    card = _card(row, at(*WED, 15, 50))
    lowered = _row(stop=80.0, close=ABOVE)       # a republished row with a lowered stop
    assert br.retime_card(card, lowered, at(*WED, 15, 55)) is card
    df = _port()
    a = _stop_alert(df, at(*WED, 15, 50))
    assert br.retime_alerts([a], _port(last_close=120.0, stop=80.0), at(*WED, 15, 55))[0] is a


def test_a_card_whose_row_is_missing_loses_sell_now_after_the_close():
    row = _row()
    card = _card(row, at(*WED, 15, 50))
    for gone in (None, pd.DataFrame(), _df(dict(row, Ticker="XYZ"))):
        out = br.retime_cards([card], gone, at(*WED, 18, 0))[0]
        t = sbt.decide_for_row({}, at(*WED, 18, 0))
        assert out is not card and out["breach_timing"] == t
        assert out["directive"] == sbt.directive(t, "2") and " now" not in out["directive"]


def test_an_alert_whose_row_is_missing_loses_sell_now_after_the_close():
    df = _port()
    a = _stop_alert(df, at(*WED, 15, 50))
    out = br.retime_alerts([a], None, at(*WED, 18, 0))[0]
    t = sbt.decide_for_row({}, at(*WED, 18, 0), stop=a["stop"])
    assert out is not a and out["timing"] == t
    assert out["msg"] == sbtext.alert_breach_msg("AAA", a["gap"], a["stop"], timing=t)
    assert "sell now" not in out["msg"]
    legacy = {k: v for k, v in a.items() if k not in ("gap", "stop")}
    assert br.retime_alerts([legacy], None, at(*WED, 18, 0))[0] is legacy


# ── 15. through the REAL Brief builder ───────────────────────────────────────
def test_a_card_from_the_real_brief_builder_is_retimed_by_act_today_view(monkeypatch):
    from stock_analyzer import daily_briefing as db
    monkeypatch.setattr(db, "deterioration_signals", lambda *a, **k: [])
    monkeypatch.setattr("stock_analyzer.macro_calendar.affected_sectors", lambda _c: {"Tech"})
    rows = [{"Ticker": "ZZZ", "Sector": "Tech", "Weight (%)": 10.0, "Score": 50.0,
             "Score Available": True, "P&L (%)": -3.0, "Price": 98.0, "Shares": 2,
             "Stop": 100.0, "Gap to Stop (%)": -2.0, "Stop Type": "ATR Stop", "Signal": "Hold",
             "Market Value": 196.0, "Stop Last Close": BELOW, "Stop Last Session": "2026-12-08"}]
    rows += [{"Ticker": f"F{i}", "Sector": "Energy", "Weight (%)": 5.0, "Score": 50.0,
              "Score Available": True, "P&L (%)": 0.0, "Price": 50.0, "Shares": 100,
              "Stop": 45.0, "Gap to Stop (%)": 10.0, "Stop Type": "ATR Stop", "Signal": "Hold",
              "Market Value": 5000.0} for i in range(6)]
    df = pd.DataFrame(rows)
    brief = db.build_daily_briefing(
        port_df=df, alert_list=[], risk_recs=[], news_items=[], macro_events=[], held_data={},
        scanner_results=None, portfolio_value=10000.0, today=date(2026, 12, 9),
        market_context={"tone": "bull"}, now_et=at(*WED, 15, 50))
    built = [i for i in brief["act_today"] if i.get("kind") == "stop_breach"]
    assert len(built) == 1 and built[0]["breach_timing"]["when"] == sbt.SELL_NOW
    assert built[0]["directive"].startswith("Sell all 2 shares now")
    view = act_today_view(brief, False, df, {}, 2.0, now=at(*WED, 18, 0))
    card = [i for i in view["active"] if i.get("kind") == "stop_breach"][0]
    want = sbt.directive(sbt.decide_for_row(df.iloc[0], at(*WED, 18, 0)),
                         trim_sizing.fmt_shares(2.0))
    assert card["directive"] == want and "now" not in card["directive"]
    assert card["directive"] != built[0]["directive"]


# ── 16. wiring pin: Signals retimes the alerts before the headline reads them ─
def test_signals_page_retimes_alerts_before_the_headline_and_shares_one_clock():
    import re
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")
    start = src.index('elif page == "📡 Signals & Advice":')
    end = src.index("\nelif page ==", start + 10)
    block = src[start:end]
    assert "breach_retime.retime_alerts(" in block and "signals_headline.decide(" in block
    assert block.index("breach_retime.retime_alerts(") < block.index("signals_headline.decide(")
    assert re.search(r"_sa_now\s*=\s*_now_et\(\)", block)
    assert "retime_alerts(alert_list, port_df, _sa_now)" in block
    assert "now              = _sa_now" in block
    assert re.search(r"_sa_now\s*=\s*_now_et\(\)", block).start() < block.index("breach_retime.retime_alerts(")

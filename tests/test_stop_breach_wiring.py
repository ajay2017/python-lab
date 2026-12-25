"""StopBreachNextOpenInSession, lane A chunk C2: `stop_breach_timing` wired into every
stop-breach surface (portfolio columns, alerts, the Act Today card, the Signals headline, the
cron email, the Exit Plan caption, the Analysis breach box).

Every test whose text depends on the clock pins `now_et` (a suite that ran at another time of
day must read the same). Mon 2026-12-07 is a trading day; its previous trading day is Fri 12-04,
its next is Tue 12-08."""
import ast
import inspect
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from stock_analyzer import daily_briefing as db_brief
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import held_stop_view as hv
from stock_analyzer import portfolio as pf
from stock_analyzer import protective_resend as pr
from stock_analyzer import signals_headline as sh
from stock_analyzer import stop_breach_text as sbt
from stock_analyzer import stop_breach_timing as sbtm
from stock_analyzer.market_time import ET
from tests._ast_cache import shared_tree
from tests.conftest import find_item, make_port_df

pytestmark = pytest.mark.fast

_ROOT = Path(__file__).resolve().parent.parent


def _at(y, m, d, hh, mm=0):
    return ET.localize(datetime(y, m, d, hh, mm))


MON_PRE = _at(2026, 12, 7, 8)          # before the open
MON_10 = _at(2026, 12, 7, 10)          # in session
MON_17 = _at(2026, 12, 7, 17)          # after the close
FRI = "2026-12-04"                     # the previous trading day of Mon 12-07


# ── 1. build_portfolio_df: the two new columns ───────────────────────────────
def _hs(stop, last_close=None, last_session=None, basis="full"):
    return {"stop": stop, "label": "Trailing Stop", "basis": basis, "binding": "trailing",
            "note": "", "since": date(2026, 9, 1), "atr_last": 2.5, "hw_close": 110.0,
            "components": {"entry": 80.0, "trailing": stop, "ratchet": None},
            "last_close": last_close, "last_session": last_session}


_H = [{"Ticker": "AAA", "Shares": 10, "Avg Cost ($)": 80.0}]
_LOADED = {"AAA": {"current_price": 100.0, "stop": 90.0, "atr": 3.0, "sector": "Technology",
                   "rec": {"icon": "🟢", "label": "Buy"}, "total": 70}}


def test_port_df_carries_the_last_close_and_its_session_as_an_iso_date():
    df = pf.build_portfolio_df(_H, _LOADED, held_stops={"AAA": _hs(95.0, 94.5, date(2026, 12, 4))})
    assert df.iloc[0]["Stop Last Close"] == pytest.approx(94.5)
    assert df.iloc[0]["Stop Last Session"] == FRI


def test_port_df_last_close_columns_are_none_when_the_held_stop_has_none():
    # a buy-day result carries no last close / session; an unavailable stop has no stop at all
    df = pf.build_portfolio_df(_H, _LOADED, held_stops={"AAA": _hs(95.0)})
    assert pd.isna(df.iloc[0]["Stop Last Close"]) and df.iloc[0]["Stop Last Session"] is None
    gone = pf.build_portfolio_df(_H, _LOADED, held_stops={})
    assert pd.isna(gone.iloc[0]["Stop Last Close"]) and gone.iloc[0]["Stop Last Session"] is None


@pytest.mark.parametrize("path", ["full_floored_carried", "prior_session", "buy_day"])
def test_held_stop_wiring_passes_last_close_and_session_on_every_path(path, monkeypatch):
    import numpy as np
    from stock_analyzer import constants as C
    from stock_analyzer import held_stop_wiring as hw
    monkeypatch.setattr(C, "HELD_TRAIL_START", "2026-01-01")
    idx = pd.bdate_range("2026-04-01", periods=130)
    close = np.full(len(idx), 320.0)
    df = pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close},
                      index=idx)
    k = 120
    as_of = df.index[k + 3].date()
    entry = df.index[k].date() if path != "buy_day" else as_of
    holdings = [{"Ticker": "GOOGL", "Shares": 5.0, "Shares Exact": 5.0, "Avg Cost ($)": 320.0}]
    rows = [] if path == "prior_session" else [{
        "id": 1, "ticker": "GOOGL", "action": "BUY", "shares": 5.0, "price": 320.0,
        "traded_at": f"{entry.isoformat()}T14:00:00+00:00"}]
    trades = pd.DataFrame(rows, columns=["id", "ticker", "action", "shares", "price", "traded_at"])
    stops = hw.build_held_stops(holdings, {}, trades, as_of, fetch_history=lambda t, p: df,
                                floors={}, carry={})
    g = stops["GOOGL"]
    if path == "buy_day":
        # no completed session of the position's own: both are absent, and the timing module
        # reads "bought today" from Stop Since instead
        assert g["basis"] == "buy_day" and g["last_close"] is None and g["last_session"] is None
        assert g["since"] == as_of
        return
    assert g["last_close"] == pytest.approx(320.0)
    assert g["last_session"] is not None and g["last_session"] < as_of
    if path == "full_floored_carried":
        assert g["basis"] == "full" and "floor" in g      # went through apply_floor
    else:
        assert g["basis"] == "prior_session" and "carry" in g   # went through apply_carry
    port = pf.build_portfolio_df(holdings, {"GOOGL": {
        "current_price": 300.0, "stop": 0.0, "sector": "Technology",
        "rec": {"icon": "🟢", "label": "Buy"}, "total": 70}}, held_stops=stops)
    assert port.iloc[0]["Stop Last Close"] == pytest.approx(320.0)
    assert port.iloc[0]["Stop Last Session"] == g["last_session"].isoformat()


def test_a_buy_day_row_reads_as_bought_today_in_session():
    row = {"Stop": 300.0, "Stop Type": "Entry Stop", "Auto Stop": 300.0, "Stop Basis": "buy_day",
           "Stop Since": "2026-12-07", "Stop Last Close": None, "Stop Last Session": None}
    t = sbtm.decide_for_row(row, MON_10)
    assert t["when"] == sbtm.WATCH_CLOSE and t["cause"] == sbtm.INTRADAY


# ── 2. portfolio.alerts + alert_breach_msg ───────────────────────────────────
def _alert_port(last_close, stop=102.5):
    return pf.build_portfolio_df(_H, _LOADED, held_stops={
        "AAA": _hs(stop, last_close, date(2026, 12, 4))})


def _stop_alert(df, now):
    out = [a for a in pf.alerts(df, None, now_et=now) if a["category"] == "stop"]
    assert len(out) == 1
    return out[0]


def test_alert_after_a_close_breach_says_sell_now_in_session():
    a = _stop_alert(_alert_port(last_close=95.0), MON_10)
    assert a["timing"]["when"] == sbtm.SELL_NOW and a["breached"] is True
    assert ("breached; Today's Brief says sell now (the stop broke at Friday's close)"
            in a["msg"])
    assert a["msg"].count("$") == 1


def test_alert_below_the_stop_only_intraday_says_breached_intraday_and_watch_the_close():
    a = _stop_alert(_alert_port(last_close=108.0), MON_10)
    assert a["timing"]["when"] == sbtm.WATCH_CLOSE
    assert ("breached intraday; Today's Brief says sell at tomorrow's open (Tue Dec 8) "
            "only if it closes below the stop") in a["msg"]
    assert a["msg"].count("$") == 1


def test_alert_after_the_close_and_before_the_open_name_the_open():
    assert "sell at the next open (Tue Dec 8)" in _stop_alert(_alert_port(95.0), MON_17)["msg"]
    assert "sell at today's open" in _stop_alert(_alert_port(95.0), MON_PRE)["msg"]


def test_alert_breach_msg_without_a_timing_is_the_legacy_text_and_an_alert_is_not_changed_off_a_breach():
    m = sbt.alert_breach_msg("WDAY", -2.5, 200.25)
    assert m == ("⛔ **WDAY** is 2.5% below its stop $200.25 — breached; "
                 "Today's Brief says sell at the next open")
    w = sbtm.decide(MON_10, stop=100.0, last_close=105.0, last_session=FRI)
    assert "breached intraday" in sbt.alert_breach_msg("WDAY", -2.5, 200.25, timing=w)
    assert "breached intraday" not in sbt.alert_breach_msg(
        "WDAY", -2.5, 200.25, timing=sbtm.decide(MON_10, stop=100.0, last_close=95.0,
                                                 last_session=FRI))
    assert sbt.alert_breach_msg("WDAY", 0.0, 200.25, timing=w).count("$") == 1


def test_is_watch_close_only_for_a_valid_watch_decision():
    w = sbtm.decide(MON_10, stop=100.0, last_close=105.0, last_session=FRI)
    s = sbtm.decide(MON_10, stop=100.0, last_close=95.0, last_session=FRI)
    assert sbtm.is_watch_close(w) is True
    assert sbtm.is_watch_close(s) is False
    assert sbtm.is_watch_close(None) is False and sbtm.is_watch_close({"when": "bogus"}) is False
    assert sbtm.is_watch_close("x") is False


# ── 3. the Act Today stop-breach card ────────────────────────────────────────
def _breach_port(last_close, stop=100.0, shares=2, **extra):
    df = make_port_df([{"ticker": "ZZZ", "gap_to_stop": -2.0, "shares": shares, "stop": stop}])
    df["Stop Last Close"] = last_close
    df["Stop Last Session"] = FRI
    for k, v in extra.items():
        df[k] = v
    return df


def _breach_item(df, now):
    items = db_brief._act_today(df, [], [], [], [], date(2026, 12, 7), now_et=now)
    return find_item([i for i in items if i["kind"] == "stop_breach"], "ZZZ")


def test_act_card_sells_now_when_the_last_close_broke_the_stop_in_session():
    it = _breach_item(_breach_port(95.0), MON_10)
    assert it["action"] == "SELL — Stop Breached"
    assert it["directive"] == ("Sell all 2 shares now: the stop broke at Friday's close and "
                               "today's open has passed.")
    assert it["trigger"] == "Already breached — this is the exit signal, not a watch."
    assert it["kind"] == "stop_breach" and it["breach_timing"]["when"] == sbtm.SELL_NOW


def test_act_card_watches_the_close_when_only_today_is_below_the_stop():
    it = _breach_item(_breach_port(105.0), MON_10)
    t = it["breach_timing"]
    assert it["action"] == "WATCH THE CLOSE — Below Stop Intraday"
    assert it["directive"] == sbtm.directive(t, "2") and "tomorrow's open (Tue Dec 8)" in it["directive"]
    assert it["trigger"] == sbtm.trigger(t) == "Not the exit signal yet: today's close decides it."
    assert it["kind"] == "stop_breach"              # precedence, counts and G-18 still key on it


def test_act_card_names_todays_open_before_the_open_and_the_next_open_after_the_close():
    pre = _breach_item(_breach_port(95.0), MON_PRE)
    assert pre["directive"] == "Sell all 2 shares at today's open — mechanical stop rule."
    after = _breach_item(_breach_port(95.0), MON_17)
    assert after["directive"] == ("Sell all 2 shares at the next open (Tue Dec 8) — "
                                  "mechanical stop rule.")
    assert after["action"] == "SELL — Stop Breached"


def test_act_card_without_the_new_columns_is_conditional_not_a_guess_in_session():
    df = make_port_df([{"ticker": "ZZZ", "gap_to_stop": -2.0, "shares": 2, "stop": 100.0}])
    it = _breach_item(df, MON_10)
    assert it["breach_timing"]["when"] == sbtm.CHECK_CLOSE and it["kind"] == "stop_breach"
    assert it["action"] == "SELL — Stop Breached"


def test_act_card_without_a_clock_argument_still_builds():
    items = db_brief._act_today(_breach_port(95.0), [], [], [], [], date(2026, 12, 7))
    assert find_item([i for i in items if i["kind"] == "stop_breach"], "ZZZ")["breach_timing"]


# ── 4. the Signals headline ──────────────────────────────────────────────────
def _balert(ticker, timing=None):
    a = {"level": "danger", "category": "stop", "ticker": ticker, "breached": True,
         "msg": f"⛔ **{ticker}** is 2.0% below its stop $10.00 — breached; Today's Brief says x"}
    if timing is not None:
        a["timing"] = timing
    return a


_SELL_NOW = sbtm.decide(MON_10, stop=100.0, last_close=95.0, last_session=FRI)
_WATCH = sbtm.decide(MON_10, stop=100.0, last_close=105.0, last_session=FRI)


def _decide(alerts, **kw):
    names = frozenset(a["ticker"] for a in alerts)
    return sh.decide([], alerts, False, brief_state="ok", active_breach=names, **kw)


def test_headline_one_shared_call_names_it():
    h = _decide([_balert("AAA", _SELL_NOW), _balert("BBB", _SELL_NOW)])
    assert h["kind"] == "act"
    assert h["text"] == ("⛔ Act first: AAA, BBB — stops breached; Today's Brief says sell now "
                         "(the stop broke at Friday's close).")
    one = _decide([_balert("AAA", _SELL_NOW)])
    assert one["text"].startswith("⛔ Act first: AAA — stop breached; Today's Brief says sell now")


def test_headline_all_below_only_intraday_reads_watch_the_close_and_stays_kind_act():
    h = _decide([_balert("AAA", _WATCH)])
    assert h["kind"] == "act"
    assert h["text"] == ("⛔ Watch the close: AAA — below the stop intraday; Today's Brief says "
                         "sell at tomorrow's open (Tue Dec 8) only if it closes below the stop.")


def test_headline_mixed_calls_point_at_the_cards():
    h = _decide([_balert("AAA", _SELL_NOW), _balert("BBB", _WATCH)])
    assert h["kind"] == "act"
    assert h["text"] == ("⛔ Act first: AAA, BBB — stops breached; see each name below for "
                         "when to sell.")


def test_headline_any_alert_without_a_timing_keeps_the_legacy_clause():
    h = _decide([_balert("AAA", _SELL_NOW), _balert("BBB")])
    assert h["text"] == ("⛔ Act first: AAA, BBB — stops breached; Today's Brief says sell at "
                         "the next open.")
    legacy = _decide([_balert("AAA")])
    assert legacy["text"] == "⛔ Act first: AAA — stop breached; Today's Brief says sell at the next open."


def test_headline_credits_the_stop_rule_when_the_brief_does_not_list_the_breach():
    alerts = [_balert("AAA", _SELL_NOW)]
    h = sh.decide([], alerts, False, brief_state="ok", active_breach=frozenset())
    assert "the stop rule says sell now (the stop broke at Friday's close)" in h["text"]
    off = sh.decide([], alerts, False, brief_state="offline")
    assert off["text"].startswith("⛔ Act first: AAA — stop breached; the stop rule says sell now")
    assert off["text"].endswith("Today's Brief couldn't be built this run — open 🏠 Home.")


def test_alert_line_swaps_the_brief_claim_for_the_stop_rule_with_a_timing():
    df = _alert_port(last_close=95.0)
    a = _stop_alert(df, MON_10)
    kept = sh.alert_line(a, brief_state="ok", active_breach=frozenset({"AAA"}))
    assert kept == a["msg"]
    no_card = sh.alert_line(a, brief_state="ok", active_breach=frozenset())
    assert "the stop rule says sell now (the stop broke at Friday's close)" in no_card
    assert "Today's Brief says" not in no_card
    off = sh.alert_line(a, brief_state="offline")
    assert off.endswith("(Today's Brief isn't available this run)")
    assert "the stop rule says sell now" in off


def test_alert_line_legacy_alert_is_unchanged():
    a = _balert("AAA")
    a["msg"] = sbt.alert_breach_msg("AAA", -2.0, 10.0)
    assert sh.alert_line(a, brief_state="ok", active_breach=frozenset()).endswith(
        "the stop rule says sell at the next open")


# ── 5. the protective email (headless engine + protective_resend) ────────────
def _engine_row(last_close):
    return {"Ticker": "AAPL", "Gap to Stop (%)": -2.0, "Price": 100.0, "Shares": 2,
            "Shares Exact": 2.95, "Stop": 90.0, "Weight (%)": 10.0, "P&L (%)": 5.0,
            "Stop Type": "Trailing", "Score": 60.0,
            "Stop Last Close": last_close, "Stop Last Session": FRI}


def _engine_alert(last_close, now):
    ctx = {"ok": True, "errors": [], "port_df": pd.DataFrame([_engine_row(last_close)]),
           "held_data": {}, "fragility": None, "spy_6mo": None, "spy_1y": None, "vix": None}
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.headless_alert_engine.deterioration_signals", return_value=[]), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", return_value=[]):
        result = hae.compute_protective_alerts(date(2026, 12, 7), now_et=now)
    return result["alerts"][0]


def test_engine_email_at_0800_says_todays_open_with_the_live_recheck():
    a = _engine_alert(85.0, MON_PRE)
    assert "at today's open only if AAPL is still at or below $90.45" in a["directive"]
    assert a["action"] == "SELL — Stop Breached" and a["kind"] == "stop_breach"
    assert a["breach_timing"]["when"] == sbtm.TODAY_OPEN
    assert a["trigger"] == "Already breached — this is the exit signal, not a watch."


def test_engine_in_session_close_breach_says_now_while_the_price_is_below_the_band():
    a = _engine_alert(85.0, MON_10)
    assert "now while AAPL is at or below $90.45" in a["directive"]
    assert a["breach_timing"]["when"] == sbtm.SELL_NOW and a["shares"] == 2.95


def test_engine_in_session_intraday_only_breach_is_a_watch_the_close_call():
    a = _engine_alert(95.0, MON_10)
    assert a["action"] == "WATCH THE CLOSE — Below Stop Intraday"
    assert a["kind"] == "stop_breach"                       # the exit box and the open-map key on it
    assert a["trigger"] == "Not the exit signal yet: today's close decides it."
    assert a["directive"] == sbtm.directive(a["breach_timing"], "2.95")


def test_stop_breach_directive_without_a_timing_is_the_legacy_text():
    assert pr.stop_breach_directive("AAPL", "3", None) == (
        "Sell all 3 shares at next open — mechanical stop rule.")
    assert pr.stop_breach_directive("AAPL", "3", 90.0).startswith(
        "Sell all 3 shares at the open only if AAPL is still at or below $90.45")
    t = sbtm.decide(MON_10, stop=90.0, last_close=85.0, last_session=FRI)
    assert pr.stop_breach_directive("AAPL", "3", 90.0, timing=t) == sbtm.email_directive(
        t, "AAPL", "3", 90.0)


def test_the_email_fingerprint_keys_on_kind_and_ticker_not_on_the_directive_wording():
    # a phase flip (08:00 -> 10:00) re-words the directive; it must not re-send yesterday's alert
    import cron_runner
    a = _engine_alert(85.0, MON_PRE)
    b = _engine_alert(85.0, MON_10)
    assert a["directive"] != b["directive"]
    assert cron_runner._fingerprint([a]) == cron_runner._fingerprint([b])
    assert pr.alert_key(a) == pr.alert_key(b) == "stop_breach:AAPL"


# ── 6. the Exit Plan caption ─────────────────────────────────────────────────
def _caption_row(**extra):
    return {"Stop": 102.5, "Stop Type": "Trailing Stop", "Gap to Stop (%)": -2.5,
            "Stop Last Close": 95.0, "Stop Last Session": FRI, **extra}


def test_exit_caption_breached_says_what_the_brief_says_per_the_clock():
    sell_now = hv.held_exit_stop_caption(_caption_row(), 100.0, now_et=MON_10)
    assert sell_now.endswith("Today's Brief says sell now (the stop broke at Friday's close).")
    intraday = hv.held_exit_stop_caption(_caption_row(**{"Stop Last Close": 108.0}), 100.0,
                                         now_et=MON_10)
    assert intraday.endswith("Today's Brief says sell at tomorrow's open (Tue Dec 8) only if it "
                             "closes below the stop.")
    after = hv.held_exit_stop_caption(_caption_row(), 100.0, now_et=MON_17)
    assert after.endswith("Today's Brief says sell at the next open (Tue Dec 8).")


def test_exit_caption_not_breached_is_a_close_rule():
    ok = hv.held_exit_stop_caption({"Stop": 95.0, "Stop Type": "Manual", "Gap to Stop (%)": 5.0},
                                   100.0, now_et=MON_10)
    assert ok.endswith("if a session closes below it, Today's Brief calls a full exit at the "
                       "next open.")


# ── 7. wiring pins (AST; both ends) ──────────────────────────────────────────
def _calls_named(tree, name):
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            f = n.func
            if (isinstance(f, ast.Name) and f.id == name) or (
                    isinstance(f, ast.Attribute) and f.attr == name):
                out.append(n)
    return out


def _kwnames(call):
    return {k.arg for k in call.keywords}


@pytest.mark.parametrize("fn", [db_brief.build_daily_briefing, db_brief._act_today,
                                db_brief._breach_alternate_pass, pf.alerts,
                                hae.compute_protective_alerts, hv.held_exit_stop_caption])
def test_the_producers_take_a_now_et_keyword_defaulting_to_the_real_clock(fn):
    p = inspect.signature(fn).parameters["now_et"]
    assert p.default is None


def test_every_cron_compute_protective_alerts_call_passes_now_et():
    tree = shared_tree(_ROOT / "cron_runner.py")
    calls = _calls_named(tree, "compute_protective_alerts")
    assert len(calls) == 3
    for c in calls:
        assert "now_et" in _kwnames(c), ast.unparse(c)


def test_app_home_calls_pass_the_memo_signature_clock():
    tree = shared_tree(_ROOT / "app.py")
    builds = _calls_named(tree, "build_daily_briefing")
    alerts_calls = [c for c in ast.walk(tree) if isinstance(c, ast.Call)
                    and isinstance(c.func, ast.Name) and c.func.id == "alerts"]
    assert len(builds) == 2 and len(alerts_calls) == 1
    for c in builds + alerts_calls:
        kw = next(k for k in c.keywords if k.arg == "now_et")
        assert isinstance(kw.value, ast.Name) and kw.value.id == "_sig_now", ast.unparse(c)[:80]
    caps = _calls_named(tree, "held_exit_stop_caption")
    # Four calls: the Exit Plan tab, 📈 Analysis's decision line (its breach caption; batch 1b
    # C1a), the 🥧 Position Drill-Down's no-sell-button breach line (batch 1b C1b review) and
    # the held Hold branch's breach caption (batch 1b C1c, HeldHoldBoxOnBreach) and the fifth,
    # 📊 Performance Diagnostics' per-card breach input (PerfDiagSellZoneEitherOr C1); all pass the
    # clock as the third argument.
    assert len(caps) == 5 and all(len(c.args) == 3 for c in caps)


def test_daily_briefing_threads_the_clock_into_both_act_today_calls():
    tree = shared_tree(_ROOT / "stock_analyzer" / "daily_briefing.py")
    calls = _calls_named(tree, "_act_today")
    assert len(calls) == 2
    for c in calls:
        assert "now_et" in _kwnames(c), ast.unparse(c)[:80]
    alt = _calls_named(tree, "_breach_alternate_pass")
    assert len(alt) == 1 and "now_et" in _kwnames(alt[0])


def test_analysis_breach_box_decides_off_the_row_stop_and_the_clock():
    src = (_ROOT / "app.py").read_text(encoding="utf-8")
    assert "_stop_breach_timing.decide_for_row(" in src
    assert "_sa_holding, _now_et(), stop=_sa_stop)" in src
    assert "_stop_breach_timing.analysis_headline(_br_t, withheld)" in src
    assert "at next open</b>" not in src                 # the old fixed sentence is gone
    assert "_SYNTH_SCHEMA_VER = 80" in src

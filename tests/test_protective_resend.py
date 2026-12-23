"""Protective-email Batch 1 (decision-leak sweep 2026-11-28): the daily re-send
decision, the stop-breach directive's live re-check, the 09:45 exit box merge, the
undelivered-email lane failure, the intraday unpriced line and the footer-only set.
"""
import ast
import datetime
import json
import pathlib
import re

import pandas as pd
import pytest

import cron_runner as cr
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import notify
from stock_analyzer import protective_resend as pr
from stock_analyzer.constants import STOP_RECOVERY_MARGIN_PCT
from stock_analyzer.data import trading_sessions_between

D = datetime.date
FRI = D(2026, 11, 20)
MON = D(2026, 11, 23)
TUE = D(2026, 11, 24)
WED = D(2026, 11, 25)
THU_HOLIDAY = D(2026, 11, 26)
FRI_AFTER = D(2026, 11, 27)

SB = lambda t="AAPL", shares=10.0: {"kind": "stop_breach", "ticker": t, "shares": shares}  # noqa: E731
EXIT = lambda t="MSFT": {"kind": "deterioration_exit", "ticker": t, "shares": None}  # noqa: E731


def _decide(alerts, *, today, last_date, last_fp="fp", fp="fp", prior=None):
    return pr.decide(alerts, today=today, last_emailed_date=last_date, last_fp=last_fp,
                     fp=fp, prior_open=prior, sessions_between=trading_sessions_between)


def _open(since, shares=10.0, key="stop_breach:AAPL"):
    return {key: {"since": since.isoformat(), "shares": shares}}


# ── decide: reasons ──────────────────────────────────────────────────────────

def test_same_day_same_fingerprint_is_skipped():
    d = _decide([SB()], today=MON, last_date=MON.isoformat(), prior=_open(MON))
    assert d["send"] is False and d["reason"] == "unchanged_today"


def test_changed_fingerprint_is_a_new_set():
    d = _decide([SB()], today=MON, last_date=MON.isoformat(), last_fp="old", fp="new",
                prior=_open(MON))
    assert d["send"] is True and d["reason"] == "new_set"


def test_next_trading_day_same_fingerprint_resends_as_day_2():
    d = _decide([SB()], today=TUE, last_date=MON.isoformat(), prior=_open(MON))
    assert d["send"] is True and d["reason"] == "still_open"
    assert d["day_n"] == {"stop_breach:AAPL": 2}
    assert d["open"]["stop_breach:AAPL"]["since"] == MON.isoformat()


def test_friday_to_monday_is_day_2_over_the_weekend():
    d = _decide([SB()], today=MON, last_date=FRI.isoformat(), prior=_open(FRI))
    assert d["reason"] == "still_open" and d["day_n"]["stop_breach:AAPL"] == 2


def test_the_count_skips_a_real_nyse_holiday():
    # Wed 11-25 -> Fri 11-27 with Thanksgiving (Thu 11-26) between: 1 session later = day 2
    assert THU_HOLIDAY == D(2026, 11, 26)
    d = _decide([SB()], today=FRI_AFTER, last_date=WED.isoformat(), prior=_open(WED))
    assert d["reason"] == "still_open" and d["day_n"]["stop_breach:AAPL"] == 2


def test_day_three_counts_each_session():
    d = _decide([SB()], today=WED, last_date=TUE.isoformat(), prior=_open(MON))
    assert d["day_n"]["stop_breach:AAPL"] == 3


def test_same_day_larger_shares_is_worse_and_sends():
    d = _decide([SB(shares=14.0)], today=MON, last_date=MON.isoformat(),
                prior=_open(MON, shares=10.0))
    assert d["send"] is True and d["reason"] == "worse"
    assert d["open"]["stop_breach:AAPL"]["shares"] == 14.0


def test_same_day_smaller_or_equal_shares_is_skipped():
    for sh in (10.0, 6.0):
        d = _decide([SB(shares=sh)], today=MON, last_date=MON.isoformat(),
                    prior=_open(MON, shares=10.0))
        assert d["send"] is False and d["reason"] == "unchanged_today"


def test_unsized_alert_never_reads_as_worse():
    d = _decide([EXIT()], today=MON, last_date=MON.isoformat(),
                prior=_open(MON, shares=None, key="deterioration_exit:MSFT"))
    assert d["send"] is False


def test_a_key_that_clears_then_returns_restarts_at_day_1():
    # day 1 (Mon): AAPL open.  Tue: it cleared (a run with no AAPL saves a map without it).
    cleared = _decide([EXIT("MSFT")], today=TUE, last_date=MON.isoformat(), last_fp="a", fp="b",
                      prior=_open(MON))
    assert "stop_breach:AAPL" not in cleared["open"]
    back = _decide([SB()], today=WED, last_date=TUE.isoformat(), last_fp="b", fp="c",
                   prior=cleared["open"])
    assert back["day_n"]["stop_breach:AAPL"] == 1
    assert back["open"]["stop_breach:AAPL"]["since"] == WED.isoformat()


def test_unreadable_prior_open_still_sends_with_no_day_number():
    d = _decide([SB()], today=TUE, last_date=MON.isoformat(), prior=None)
    assert d["send"] is True and d["reason"] == "still_open"
    assert d["day_n"] == {"stop_breach:AAPL": None}


def test_unreadable_prior_open_same_day_is_skipped_not_worse():
    d = _decide([SB()], today=MON, last_date=MON.isoformat(), prior=None)
    assert d["send"] is False


def test_velocity_only_set_stays_once_per_set():
    # no hard alerts: same fingerprint the next day is NOT re-sent
    d = _decide([], today=TUE, last_date=MON.isoformat())
    assert d["send"] is False and d["reason"] == "unchanged_today"


def test_internal_error_sends():
    def boom(a, b):
        raise RuntimeError("calendar broke")
    d = pr.decide([SB()], today=TUE, last_emailed_date=MON.isoformat(), last_fp="fp", fp="fp",
                  prior_open=_open(MON), sessions_between=boom)
    # a failed session count only blanks the day number; the call still sends
    assert d["send"] is True and d["day_n"]["stop_breach:AAPL"] is None
    d2 = pr.decide(object(), today=TUE, last_emailed_date=None, last_fp=None,
                   fp="x", prior_open=None, sessions_between=trading_sessions_between)
    assert d2["send"] is True and d2["reason"] == "new_set"


# ── the saved open-map ───────────────────────────────────────────────────────

def test_encode_decode_round_trip():
    m = {"stop_breach:AAPL": {"since": "2026-11-23", "shares": 10.0},
         "deterioration_exit:MSFT": {"since": "2026-11-24", "shares": None}}
    assert pr.decode_open(pr.encode_open(m)) == m
    assert json.loads(pr.encode_open(m))["v"] == 1


def test_empty_map_is_distinct_from_unknown():
    assert pr.decode_open(pr.encode_open({})) == {}
    assert pr.decode_open(None) is None


@pytest.mark.parametrize("bad", ["", "not json", "[]", '{"v": 2, "open": {}}', '{"v": 1}',
                                 '{"v": 1, "open": []}', '{"v": 1, "open": {"k": 3}}',
                                 '{"v": 1, "open": {"k": {"since": "x", "shares": 1}}}',
                                 '{"v": 1, "open": {"k": {"since": "2026-11-23", "shares": "a"}}}',
                                 "none", "abcdef0123456789"])
def test_malformed_or_legacy_decodes_to_none(bad):
    assert pr.decode_open(bad) is None


# ── keys / shares / footer keys ──────────────────────────────────────────────

def test_alert_key_and_shares():
    assert pr.alert_key({"kind": "stop_breach", "ticker": "aapl"}) == "stop_breach:AAPL"
    assert pr.alert_shares({"shares": 2.95}) == 2.95
    for v in (None, 0, -1, float("nan"), "x", True):
        assert pr.alert_shares({"shares": v}) is None
    assert pr.alert_shares({}) is None


def test_footer_key_is_the_leading_ticker():
    assert pr.footer_key("ANT (No Stop Yet): no automatic stop for 10 more sessions") == "ANT"
    assert pr.footer_key("") == "note"


# ── the stop-breach directive (EmailStopNoRecheck) ───────────────────────────

def test_directive_states_the_live_recheck_from_the_constant():
    t = pr.stop_breach_directive("AAPL", "10", 90.0)
    y = 90.0 * (1 + STOP_RECOVERY_MARGIN_PCT / 100.0)
    assert t.startswith("Sell all 10 shares at the open only if AAPL is still at or below ")
    assert f"${y:.2f}" in t
    assert f"the stop $90.00 + {STOP_RECOVERY_MARGIN_PCT:g}%" in t
    assert "Above that, 🏠 Home treats the breach as resolved — check it first." in t


@pytest.mark.parametrize("stop,shares", [(None, "10"), (0.0, "10"), (float("nan"), "10"),
                                         (90.0, "0"), (90.0, "")])
def test_directive_unknown_stop_or_unsized_keeps_the_old_text(stop, shares):
    assert pr.stop_breach_directive("AAPL", shares, stop) == (
        f"Sell all {shares} shares at next open — mechanical stop rule.")


def test_engine_stop_breach_alert_carries_shares_gap_and_the_recheck():
    from unittest.mock import patch
    row = {"Ticker": "AAPL", "Gap to Stop (%)": -2.0, "Price": 88.0, "Shares": 2,
           "Shares Exact": 2.95, "Stop": 90.0, "Weight (%)": 10.0, "P&L (%)": 5.0,
           "Stop Type": "Trailing", "Score": 60.0}
    ctx = {"ok": True, "errors": [], "port_df": pd.DataFrame([row]), "held_data": {},
           "fragility": None, "spy_6mo": None, "spy_1y": None, "vix": None}
    with patch("stock_analyzer.headless_alert_engine._build_context",
               side_effect=AssertionError("must not rebuild a passed ctx")), \
         patch("stock_analyzer.headless_alert_engine.deterioration_signals", return_value=[]), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", return_value=[]):
        # Mon 08:00 ET (before the open): the email says "today's open" whatever the clock the
        # suite runs at (StopBreachNextOpenInSession)
        from datetime import datetime as _dt
        from stock_analyzer.market_time import ET as _ET
        result = hae.compute_protective_alerts(
            D(2026, 7, 27), ctx=ctx, now_et=_ET.localize(_dt(2026, 7, 27, 8, 0)))
    a = result["alerts"][0]
    assert a["shares"] == 2.95 and a["gap_pct"] == -2.0
    assert "only if AAPL is still at or below $90.45" in a["directive"]


def test_engine_exit_and_risk_off_shares_fields():
    from unittest.mock import patch
    rows = [{"Ticker": "AAA", "Gap to Stop (%)": 5.0, "Price": 100.0, "Shares": 10,
             "Stop": 90.0, "Weight (%)": 10.0, "P&L (%)": 5.0, "Score": 60.0}]
    ctx = {"ok": True, "errors": [], "port_df": pd.DataFrame(rows), "held_data": {},
           "fragility": None, "spy_6mo": None, "spy_1y": None, "vix": None}
    det = [{"ticker": "AAA", "tier": "EXIT", "dd_from_peak_pct": 30.0, "trend_ma": 50,
            "exit_floor": 25.0, "pnl_pct": 5.0, "weight_pct": 10.0}]
    ro = [{"ticker": "BBB", "action": "TRIM — Risk-Off", "directive": "Trim", "why": "w",
           "trigger": "t", "weight": 5.0, "pnl_pct": 1.0, "trim_shares": 3}]
    with patch_all(det, ro):
        result = hae.compute_protective_alerts(D(2026, 7, 27), ctx=ctx)
    by = {a["kind"]: a for a in result["alerts"]}
    assert by["deterioration_exit"]["shares"] == 10     # SellSignalEitherOr A4: the exact count ("Sell all 10 shares")
    assert by["risk_off_derisk"]["shares"] == 3


def patch_all(det, ro):
    from contextlib import ExitStack
    from unittest.mock import patch
    stack = ExitStack()
    stack.enter_context(patch("stock_analyzer.headless_alert_engine.deterioration_signals",
                              return_value=det))
    stack.enter_context(patch("stock_analyzer.exit_advisor.assess_risk_off_derisk",
                              return_value=ro))
    return stack


# ── the 09:45 exit box (BuyEmailExitBoxBlind) ────────────────────────────────

def _payload(alerts, **kw):
    # a real engine payload always carries `coverage` ({"state": "full"} = every name priced)
    return {"alerts": alerts, "errors": [], "coverage": {"state": "full"}, **kw}


def test_exit_box_lists_an_active_stop_breach_with_its_label():
    a = {"kind": "stop_breach", "ticker": "AAPL", "gap_pct": -1.0, "pnl_pct": 3.0}
    items, unavailable = pr.exit_box_items(_payload([a]), [], False)
    assert unavailable is False
    assert items[0]["ticker"] == "AAPL" and items[0]["signal_type"] == "STOP BREACHED"
    assert items[0]["kind"] == "stop_breach"


def test_exit_box_breach_at_the_margin_is_still_active_and_above_it_is_dropped():
    at = {"kind": "stop_breach", "ticker": "AAA", "gap_pct": STOP_RECOVERY_MARGIN_PCT}
    above = {"kind": "stop_breach", "ticker": "BBB", "gap_pct": STOP_RECOVERY_MARGIN_PCT + 0.01}
    items, _ = pr.exit_box_items(_payload([at, above]), [], False)
    assert [i["ticker"] for i in items] == ["AAA"]


def test_exit_box_breach_without_a_gap_is_kept_never_dropped():
    items, _ = pr.exit_box_items(_payload([{"kind": "stop_breach", "ticker": "AAA"}]), [], False)
    assert [i["ticker"] for i in items] == ["AAA"]


def test_exit_box_labels_exit_and_risk_off():
    alerts = [{"kind": "deterioration_exit", "ticker": "AAA"},
              {"kind": "risk_off_derisk", "ticker": "BBB"}]
    items, _ = pr.exit_box_items(_payload(alerts), [], False)
    assert {i["ticker"]: i["signal_type"] for i in items} == {"AAA": "EXIT", "BBB": "RISK-OFF TRIM"}


def test_exit_box_adds_saved_trim_rows_for_tickers_not_already_listed():
    alerts = [{"kind": "stop_breach", "ticker": "AAA", "gap_pct": -1.0}]
    rows = [{"ticker": "AAA", "signal_type": "TRIM", "pnl_pct": 1.0},
            {"ticker": "CCC", "signal_type": "TRIM", "pnl_pct": 2.0, "dd_from_peak_pct": 12.0},
            {"ticker": "DDD", "signal_type": "EXIT"}]
    items, unavailable = pr.exit_box_items(_payload(alerts), rows, False)
    assert unavailable is False
    by = {i["ticker"]: i["signal_type"] for i in items}
    # no duplicate AAA; DDD's 8am EXIT stays although the re-check didn't reproduce it
    assert by == {"AAA": "STOP BREACHED", "CCC": "TRIM", "DDD": "EXIT"}
    assert [i for i in items if i["ticker"] == "CCC"][0]["dd_from_peak_pct"] == 12.0


def test_exit_box_never_drops_a_trim_when_a_recovered_breach_is_removed():
    alerts = [{"kind": "stop_breach", "ticker": "AAA", "gap_pct": 9.0}]
    rows = [{"ticker": "AAA", "signal_type": "TRIM"}]
    items, _ = pr.exit_box_items(_payload(alerts), rows, False)
    assert [(i["ticker"], i["signal_type"]) for i in items] == [("AAA", "TRIM")]


@pytest.mark.parametrize("bad", [None, {"alerts": [], "reason": "db_unavailable"},
                                 {"alerts": [], "reason": "no_bundles"},
                                 {"alerts": [], "reason": "empty_port_df"},
                                 {"alerts": [], "deterioration_error": "boom"},
                                 {"alerts": [], "risk_off_error": "boom"}])
def test_exit_box_protective_read_failure_discloses_and_falls_back_to_saved_rows(bad):
    rows = [{"ticker": "AAA", "signal_type": "EXIT"}, {"ticker": "BBB", "signal_type": "TRIM"}]
    items, unavailable = pr.exit_box_items(bad, rows, False)
    assert unavailable is True and pr.protective_read_failed(bad) is True
    assert {i["ticker"]: i["signal_type"] for i in items} == {"AAA": "EXIT", "BBB": "TRIM"}


def test_exit_box_saved_rows_read_failure_discloses():
    a = {"kind": "stop_breach", "ticker": "AAA", "gap_pct": -1.0}
    items, unavailable = pr.exit_box_items(_payload([a]), [], True)
    assert unavailable is True and [i["ticker"] for i in items] == ["AAA"]


def test_exit_box_clean_empty_book_is_not_a_failure():
    items, unavailable = pr.exit_box_items({"alerts": [], "reason": "no_holdings"}, [], False)
    assert items == [] and unavailable is False


def test_exit_box_items_render_and_fingerprint_in_the_morning_email():
    items, _ = pr.exit_box_items(_payload([
        {"kind": "stop_breach", "ticker": "AAA", "gap_pct": -1.0, "pnl_pct": -4.0},
        {"kind": "risk_off_derisk", "ticker": "BBB", "pnl_pct": 2.0}]), [], False)
    top = {"ticker": "ZZZ", "composite_score": 80.0, "sizing": {}}
    _s, html = notify.render_daily_action_email(top, items, [], "2026-11-24T09:45:00-05:00",
                                                exits_rechecked=True)
    assert "STOP BREACHED" in html and "RISK-OFF TRIM" in html
    assert "re-checked at this run's prices" in html and "8am premarket run" not in html
    fp_a = cr._daily_action_fingerprint(top, items)
    assert fp_a != cr._daily_action_fingerprint(top, [])


def test_morning_email_default_footer_keeps_the_8am_sentence():
    top = {"ticker": "ZZZ", "composite_score": 80.0, "sizing": {}}
    _s, html = notify.render_daily_action_email(top, [{"ticker": "X", "signal_type": "TRIM"}], [],
                                                "2026-11-24T09:45:00-05:00")
    assert "shown above are from the 8am premarket run;" in html
    assert "re-checked" not in html


# ── the alert email renderer ─────────────────────────────────────────────────

_BUILT = "2026-11-24T08:00:00-05:00"


def _alert(kind="stop_breach", t="AAPL"):
    return {"kind": kind, "ticker": t, "directive": "d", "why": "w", "trigger": "t",
            "weight": 5.0, "pnl_pct": 1.0}


def test_still_open_subject_card_line_and_footer():
    subj, html = notify.render_alert_email(
        [_alert()], _BUILT, day_n={"stop_breach:AAPL": 3},
        first_emailed={"stop_breach:AAPL": "2026-11-23"}, resend_reason="still_open")
    assert subj == "DRISHTA · still open, day 3 — AAPL"
    assert "Still open:" in html and "day 3 (first emailed Mon Nov 23)" in html
    assert "again every trading day" in html and "only when the set changes" not in html


def test_still_open_subject_falls_back_when_no_day_number_is_known():
    subj, html = notify.render_alert_email(
        [_alert()], _BUILT, day_n={"stop_breach:AAPL": None}, resend_reason="still_open")
    assert subj == "DRISHTA · 1 protective action today — AAPL"
    assert "Still open:" not in html


def test_worse_subject():
    subj, _ = notify.render_alert_email([_alert()], _BUILT, day_n={"stop_breach:AAPL": 1},
                                        resend_reason="worse")
    assert subj == "DRISHTA · protective action larger today — AAPL"


def test_day_one_card_has_no_still_open_line():
    _s, html = notify.render_alert_email([_alert()], _BUILT, day_n={"stop_breach:AAPL": 1},
                                         resend_reason="new_set")
    assert "Still open:" not in html


def test_omitted_new_kwargs_render_the_old_email():
    a = [_alert()]
    s1, h1 = notify.render_alert_email(a, _BUILT, footer_lines=["f"])
    s2, h2 = notify.render_alert_email(a, _BUILT, footer_lines=["f"], day_n=None,
                                       first_emailed=None, resend_reason=None,
                                       footer_tickers=None)
    assert (s1, h1) == (s2, h2)
    assert s1 == "DRISHTA · 1 protective action today — AAPL"
    assert "You receive this only when the set changes." in h1


def test_footer_only_run_subject_and_subtitle():
    subj, html = notify.render_alert_email([], _BUILT, footer_lines=["ANT (x): note"],
                                           resend_reason="new_set", footer_tickers=["ANT", "SNOW"])
    assert subj == "DRISHTA · stop notes — ANT, SNOW"
    assert "stop notes · built" in html and "withheld —" not in subj


def test_footer_only_without_tickers_keeps_the_old_withheld_subject():
    subj, _ = notify.render_alert_email([], _BUILT, split_withheld=["AAA"])
    assert subj == "DRISHTA · signal withheld — AAA"


# ── intraday unpriced line (IntradayNoUnpricedLine) ──────────────────────────

def _entry():
    return {"ticker": "AAA", "intraday_drop_pct": -2.0, "current_price": 98.0, "open_price": 100.0,
            "sizing": {}}


def test_intraday_email_renders_the_unpriced_box_only_when_given():
    _s, plain = notify.render_intraday_entry_email([_entry()], None, "2026-11-24")
    _s2, none = notify.render_intraday_entry_email([_entry()], None, "2026-11-24",
                                                   book_unpriced_line=None)
    _s3, empty = notify.render_intraday_entry_email([_entry()], None, "2026-11-24",
                                                    book_unpriced_line="")
    _s4, boxed = notify.render_intraday_entry_email([_entry()], None, "2026-11-24",
                                                    book_unpriced_line="FOO could not be priced.")
    assert plain == none == empty
    assert "Sector weights may read low this run" not in plain
    assert "Sector weights may read low this run" in boxed and "FOO could not be priced." in boxed


# ── wiring: cron_runner ──────────────────────────────────────────────────────

NOW_PM = cr._ET.localize(datetime.datetime(2026, 11, 24, 8, 30))   # Tue, trading day


def _run_pm(monkeypatch, payload, *, states=None, send_ok=True, force=False, now=NOW_PM,
            exit_signals=None):
    """Drive _run_premarket with canned row states ({row_id: dict | None})."""
    states = states if states is not None else {}
    monkeypatch.setattr(cr, "compute_protective_alerts", lambda **_k: payload)
    monkeypatch.setattr(cr.db, "load_exit_signals_or_none", lambda **_k: exit_signals)
    monkeypatch.setattr(cr.db, "load_alert_state", lambda row=1, *_a, **_k: states.get(row))
    monkeypatch.setattr(cr.db, "save_exit_signals_batch", lambda *_a, **_k: True)
    saved, sent, renders, notified = [], [], [], []
    monkeypatch.setattr(cr.db, "save_alert_state", lambda *a, **_k: saved.append(a) or True)

    def _render(*a, **k):
        renders.append(k)
        return ("subj", "<p/>")
    monkeypatch.setattr(cr, "render_alert_email", _render)
    monkeypatch.setattr(cr, "_send_email", lambda *a, **_k: sent.append(a) or send_ok)
    monkeypatch.setattr(cr, "_notify_lane_failure", lambda lane, now, failures: notified.append((lane, list(failures))))
    monkeypatch.setattr(cr, "_notify_failure", lambda lane, detail: notified.append((lane, detail)))
    monkeypatch.setattr(cr, "is_trading_day", lambda _d: True)
    rc = cr._run_premarket(now, force=force)
    return rc, sent, saved, renders, notified


def _pm_payload(alerts=None, **kw):
    return {"alerts": alerts if alerts is not None else [], "built_at": "x", "errors": [],
            "held_stops_failed": None, "held_stop_notes": [], **kw}


def _state(fp, date_iso):
    return {"last_emailed_date": date_iso, "last_fingerprint": fp}


def test_premarket_resends_an_open_breach_the_next_trading_day(monkeypatch):
    alert = {"kind": "stop_breach", "ticker": "AAPL", "shares": 10.0}
    fp = cr._fingerprint([alert])
    states = {1: _state(fp, "2026-11-23"),
              10: {"last_emailed_date": "2026-11-23", "last_fingerprint": pr.encode_open(_open(MON))}}
    rc, sent, saved, renders, _n = _run_pm(monkeypatch, _pm_payload([alert]), states=states)
    assert rc == 0 and len(sent) == 1
    assert renders[0]["resend_reason"] == "still_open"
    assert renders[0]["day_n"] == {"stop_breach:AAPL": 2}
    assert renders[0]["first_emailed"] == {"stop_breach:AAPL": "2026-11-23"}
    rows = {s[2]: s for s in saved}
    assert set(rows) == {1, 10}
    assert pr.decode_open(rows[10][1])["stop_breach:AAPL"]["since"] == "2026-11-23"


def test_premarket_same_day_unchanged_set_is_not_resent_and_saves_nothing(monkeypatch):
    alert = {"kind": "stop_breach", "ticker": "AAPL", "shares": 10.0}
    states = {1: _state(cr._fingerprint([alert]), TUE.isoformat()),
              10: {"last_emailed_date": TUE.isoformat(),
                   "last_fingerprint": pr.encode_open(_open(TUE))}}
    rc, sent, saved, _r, _n = _run_pm(monkeypatch, _pm_payload([alert]), states=states)
    assert rc == 0 and sent == [] and saved == []


def test_premarket_same_day_larger_breach_resends_as_worse(monkeypatch):
    alert = {"kind": "stop_breach", "ticker": "AAPL", "shares": 14.0}
    states = {1: _state(cr._fingerprint([alert]), TUE.isoformat()),
              10: {"last_emailed_date": TUE.isoformat(),
                   "last_fingerprint": pr.encode_open(_open(TUE, shares=10.0))}}
    rc, sent, _s, renders, _n = _run_pm(monkeypatch, _pm_payload([alert]), states=states)
    assert len(sent) == 1 and renders[0]["resend_reason"] == "worse"


def test_premarket_missing_open_row_still_resends_without_day_numbers(monkeypatch):
    alert = {"kind": "stop_breach", "ticker": "AAPL", "shares": 10.0}
    states = {1: _state(cr._fingerprint([alert]), MON.isoformat())}   # row 10 absent -> None
    _rc, sent, _s, renders, _n = _run_pm(monkeypatch, _pm_payload([alert]), states=states)
    assert len(sent) == 1 and renders[0]["day_n"] == {"stop_breach:AAPL": None}


def test_premarket_velocity_only_set_is_once_per_set(monkeypatch):
    # velocity-only fingerprint equal to yesterday's: not re-sent the next day
    fp = cr._fingerprint([{"kind": "velocity", "ticker": "AAA"}])
    states = {1: _state(fp, MON.isoformat())}
    import stock_analyzer.exit_velocity as ev
    monkeypatch.setattr(ev, "find_accelerating_watches",
                        lambda *a, **k: [{"ticker": "AAA", "delta": -9.0, "n_days": 3}])
    payload = _pm_payload([], all_deterioration_signals=[{"ticker": "AAA", "tier": "WATCH"}])
    hist = pd.DataFrame([{"ticker": "AAA", "signal_date": MON.isoformat(), "signal_type": "WATCH"}])
    rc, sent, _s, _r, _n = _run_pm(monkeypatch, payload, states=states, exit_signals=hist)
    assert rc == 0 and sent == []


def test_premarket_force_still_sends_an_unchanged_set(monkeypatch):
    alert = {"kind": "stop_breach", "ticker": "AAPL", "shares": 10.0}
    states = {1: _state(cr._fingerprint([alert]), TUE.isoformat()),
              10: {"last_emailed_date": TUE.isoformat(),
                   "last_fingerprint": pr.encode_open(_open(TUE))}}
    _rc, sent, _s, renders, _n = _run_pm(monkeypatch, _pm_payload([alert]), states=states, force=True)
    assert len(sent) == 1 and renders[0]["resend_reason"] is None


def test_premarket_undelivered_email_turns_the_lane_red_and_saves_no_state(monkeypatch):
    alert = {"kind": "stop_breach", "ticker": "AAPL", "shares": 10.0}
    rc, sent, saved, _r, notified = _run_pm(monkeypatch, _pm_payload([alert]), send_ok=False)
    assert rc == 1 and len(sent) == 1 and saved == []
    assert "premarket_email_not_delivered" in cr._LAST_LANE_FAILURE_DETAIL
    assert notified and notified[0][0] == "premarket"


def test_premarket_a_lane_that_sent_nothing_stays_green(monkeypatch):
    rc, sent, saved, _r, notified = _run_pm(monkeypatch, _pm_payload([]), send_ok=False)
    assert rc == 0 and sent == [] and notified == []
    assert {s[2] for s in saved} == {1, 10}      # a legitimately empty run saves both rows
    assert pr.decode_open([s for s in saved if s[2] == 10][0][1]) == {}


def test_premarket_footer_only_set_sends_once_with_a_footer_subject(monkeypatch):
    payload = _pm_payload([], held_stop_notes=["ANT (No Stop Yet): ten more sessions"])
    rc, sent, saved, renders, _n = _run_pm(monkeypatch, payload)
    assert rc == 0 and len(sent) == 1
    assert renders[0]["footer_tickers"] == ["ANT"]
    fp = cr._fingerprint([{"kind": "footer", "ticker": "ANT"}])
    assert [s for s in saved if s[2] == 1][0][1] == fp
    # the same footer set the next day is not re-sent
    states = {1: _state(fp, MON.isoformat())}
    _rc, sent2, _s, _r, _n2 = _run_pm(monkeypatch, payload, states=states)
    assert sent2 == []


def test_premarket_footer_key_changes_the_fingerprint_beside_a_hard_alert(monkeypatch):
    alert = {"kind": "stop_breach", "ticker": "AAPL", "shares": 10.0}
    old_fp = cr._fingerprint([alert])
    states = {1: _state(old_fp, TUE.isoformat())}
    payload = _pm_payload([alert], held_stop_notes=["ANT (No Stop Yet): n"])
    _rc, sent, _s, renders, _n = _run_pm(monkeypatch, payload, states=states)
    assert len(sent) == 1 and renders[0]["resend_reason"] == "new_set"


# AST / source wiring checks (no test imports app.py; cron_runner is read as text).
_SRC = pathlib.Path(cr.__file__).read_text(encoding="utf-8")


def test_cron_runner_has_the_open_row_lane_and_the_decision_call():
    assert cr._PROTECTIVE_OPEN_ROW == 10
    assert cr._MORNING_SENT_ROW == 11
    assert len({cr._PROTECTIVE_ROW, cr._EOD_ROW, cr._BUY_ROW, cr._INTRADAY_ROW, cr._DB_OUTAGE_ROW,
                cr._BROKER_FAILURE_ROW, cr._WATCHLIST_ENTRIES_ROW, cr._ACCT_REPAIR_REFUSAL_ROW,
                cr._PROTECTIVE_OPEN_ROW, cr._MORNING_SENT_ROW, cr._NEWS_FAILURE_ROW}) == 11
    tree = ast.parse(_SRC)
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute) and n.func.attr == "decide"
             and isinstance(n.func.value, ast.Name) and n.func.value.id == "_protective_resend"]
    assert len(calls) == 1
    assert "elif fp == state.get(\"last_fingerprint\") and not force" not in _SRC


def test_cron_runner_adds_no_constant_comparison_for_the_recovery_margin():
    assert "STOP_RECOVERY_MARGIN_PCT" not in _SRC


def _lane_source(name):
    tree = ast.parse(_SRC)
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    return ast.get_source_segment(_SRC, fn)


@pytest.mark.parametrize("lane,label,collector", [
    ("_run_eod", "pullback_email_not_delivered", "failures"),
    ("_run_scan", "morning_email_not_delivered", "failures"),
    ("_run_intraday", "intraday_email_not_delivered", "_id_failures"),
    ("_run_premarket", "premarket_email_not_delivered", "failures"),
])
def test_every_email_lane_appends_a_failure_on_an_undelivered_send(lane, label, collector):
    src = _lane_source(lane)
    assert re.search(rf"{collector}\.append\(\s*\"{label}", src), (lane, label)


def test_each_lane_returns_nonzero_when_its_failure_list_is_non_empty():
    assert "return 1 if failures else 0" in _lane_source("_run_premarket")
    assert "return 1 if failures else 0" in _lane_source("_run_eod")
    assert "return 1 if failures else 0" in _lane_source("_run_scan")
    intraday = _lane_source("_run_intraday")
    assert re.search(r"if _id_failures:.*?return 1", intraday, re.S)


def test_scan_lane_passes_its_own_ctx_to_the_protective_exit_box():
    src = _lane_source("_run_scan")
    assert re.search(r"compute_protective_alerts\(today=now_et\.date\(\), ctx=_scan_ctx, now_et=now_et\)", src)
    assert "_protective_resend.exit_box_items(" in src
    assert "exits_rechecked" in src


def test_intraday_lane_forwards_the_unpriced_line_only_when_non_empty():
    src = _lane_source("_run_intraday")
    assert "sector_unpriced.email_line(payload.get(\"fit_state\"))" in src
    assert re.search(r"if _id_unpriced:\s+_id_unpriced_kw\[\"book_unpriced_line\"\]", src)
    assert "**_id_unpriced_kw" in src


def test_gate_file_registered_with_a_policy_reason():
    import sys
    root = pathlib.Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/protective_resend.py" in p._GATE_FILES


# ── ProtectiveEmailTidy (1)(2)(3)(9): the 09:45 box ──────────────────────────

_BAND = STOP_RECOVERY_MARGIN_PCT / 2.0      # inside (stop, stop x (1 + margin)]


def _gaps(**kw):
    return {t: {"gap_pct": g, "pnl_pct": 1.5} for t, g in kw.items()}


def test_hysteresis_keeps_a_name_breached_at_0800_that_trades_inside_the_band():
    items, unavailable = pr.exit_box_items(
        _payload([]), [], False, breached_today={"AAA"}, gaps=_gaps(AAA=_BAND))
    assert [(i["ticker"], i["signal_type"], i["kind"]) for i in items] == [
        ("AAA", "STOP BREACHED", "stop_breach")]
    assert items[0]["pnl_pct"] == 1.5 and unavailable is False


def test_hysteresis_edge_at_the_margin_kept_just_above_dropped():
    at, _ = pr.exit_box_items(_payload([]), [], False, breached_today={"AAA"},
                              gaps=_gaps(AAA=STOP_RECOVERY_MARGIN_PCT))
    above, _ = pr.exit_box_items(_payload([]), [], False, breached_today={"AAA"},
                                 gaps=_gaps(AAA=STOP_RECOVERY_MARGIN_PCT + 0.01))
    assert [i["ticker"] for i in at] == ["AAA"] and above == []


def test_hysteresis_unavailable_gap_is_kept_and_a_name_gone_from_the_book_is_dropped():
    kept, _ = pr.exit_box_items(_payload([]), [], False, breached_today={"AAA"},
                                gaps={"AAA": {"gap_pct": None, "pnl_pct": None}})
    assert [i["ticker"] for i in kept] == ["AAA"]
    sold, _ = pr.exit_box_items(_payload([]), [], False, breached_today={"AAA"},
                                gaps=_gaps(BBB=5.0))
    assert sold == []


def test_hysteresis_never_duplicates_a_name_the_engine_already_lists():
    a = {"kind": "stop_breach", "ticker": "AAA", "gap_pct": -1.0}
    items, _ = pr.exit_box_items(_payload([a]), [], False, breached_today={"AAA"},
                                 gaps=_gaps(AAA=-1.0))
    assert [i["ticker"] for i in items] == ["AAA"]


def test_hysteresis_inputs_omitted_leave_the_box_unchanged():
    assert pr.exit_box_items(_payload([]), [], False, breached_today={"AAA"})[0] == []
    assert pr.exit_box_items(_payload([]), [], False, gaps=_gaps(AAA=_BAND))[0] == []


def test_a_recovered_breach_with_a_saved_trim_row_still_shows_the_trim():
    items, _ = pr.exit_box_items(
        _payload([]), [{"ticker": "AAA", "signal_type": "TRIM"}], False,
        breached_today={"AAA"}, gaps=_gaps(AAA=STOP_RECOVERY_MARGIN_PCT + 1.0))
    assert [(i["ticker"], i["signal_type"]) for i in items] == [("AAA", "TRIM")]


def test_open_breach_tickers_reads_only_todays_row_and_only_breach_keys():
    m = {"stop_breach:AAA": {"since": MON.isoformat(), "shares": 5.0},
         "deterioration_exit:BBB": {"since": MON.isoformat(), "shares": None},
         "broker_only:CCC": {"since": MON.isoformat(), "shares": None}}
    state = {"last_emailed_date": TUE.isoformat(), "last_fingerprint": pr.encode_open(m)}
    assert pr.open_breach_tickers(state, TUE) == frozenset({"AAA"})
    assert pr.open_breach_tickers(state, WED) == frozenset()          # yesterday's row
    for bad in (None, {}, {"last_emailed_date": TUE.isoformat(), "last_fingerprint": "junk"},
                {"last_emailed_date": TUE.isoformat(), "last_fingerprint": None}):
        assert pr.open_breach_tickers(bad, TUE) == frozenset()


def test_book_gaps_reads_gap_and_pnl_and_treats_nan_as_unknown():
    df = pd.DataFrame([{"Ticker": "aaa", "Gap to Stop (%)": 0.2, "P&L (%)": 4.0},
                       {"Ticker": "BBB", "Gap to Stop (%)": float("nan"), "P&L (%)": None}])
    g = pr.book_gaps(df)
    assert g["AAA"] == {"gap_pct": 0.2, "pnl_pct": 4.0}
    assert g["BBB"] == {"gap_pct": None, "pnl_pct": None}
    assert pr.book_gaps(None) == {} and pr.book_gaps(pd.DataFrame()) == {}


@pytest.mark.parametrize("err", ["deterioration_error", "risk_off_error"])
def test_one_failed_leg_keeps_the_breaches_that_computed_and_unions_saved_rows(err):
    breach = {"kind": "stop_breach", "ticker": "AAA", "gap_pct": -1.0, "pnl_pct": 2.0}
    rows = [{"ticker": "BBB", "signal_type": "EXIT"}, {"ticker": "CCC", "signal_type": "TRIM"}]
    payload = _payload([breach], **{err: "boom"})
    items, unavailable = pr.exit_box_items(payload, rows, False)
    assert {i["ticker"]: i["signal_type"] for i in items} == {
        "AAA": "STOP BREACHED", "BBB": "EXIT", "CCC": "TRIM"}
    assert unavailable is True
    assert pr.protective_read_failed(payload) is True and pr.box_rechecked(payload) is False


def test_a_total_engine_failure_still_falls_back_to_the_saved_rows_alone():
    items, unavailable = pr.exit_box_items(
        {"alerts": [{"kind": "stop_breach", "ticker": "AAA", "gap_pct": -1.0}],
         "reason": "no_bundles"}, [{"ticker": "BBB", "signal_type": "EXIT"}], False)
    assert [i["ticker"] for i in items] == ["BBB"] and unavailable is True


def test_a_partly_priced_book_discloses_and_is_not_rechecked():
    cov = {"state": "gaps", "unpriced": [{"ticker": "ZZZ"}]}
    a = {"kind": "stop_breach", "ticker": "AAA", "gap_pct": -1.0}
    payload = _payload([a], coverage=cov)
    items, unavailable = pr.exit_box_items(payload, [], False)
    assert [i["ticker"] for i in items] == ["AAA"] and unavailable is True
    assert pr.box_rechecked(payload) is False
    for key in ("cached", "behind"):
        p2 = _payload([a], coverage={"state": "gaps", key: [{"ticker": "ZZZ"}]})
        assert pr.exit_box_items(p2, [], False)[1] is True


def test_coverage_none_or_absent_on_a_real_payload_is_unavailable_but_no_holdings_is_not():
    a = {"kind": "stop_breach", "ticker": "AAA", "gap_pct": -1.0}
    assert pr.exit_box_items(_payload([a], coverage=None), [], False)[1] is True
    assert pr.exit_box_items({"alerts": [a], "errors": []}, [], False)[1] is True
    assert pr.exit_box_items({"alerts": [], "reason": "no_holdings"}, [], False)[1] is False
    assert pr.box_rechecked(_payload([a])) is True


def test_a_rechecked_exit_item_carries_its_drawdown_from_the_deterioration_list():
    payload = _payload(
        [{"kind": "deterioration_exit", "ticker": "AAA", "pnl_pct": 2.0},
         {"kind": "risk_off_derisk", "ticker": "BBB"}],
        all_deterioration_signals=[{"ticker": "aaa", "tier": "EXIT", "dd_from_peak_pct": 27.5},
                                   {"ticker": "BBB", "tier": "WATCH", "dd_from_peak_pct": 9.0}])
    by = {i["ticker"]: i for i in pr.exit_box_items(payload, [], False)[0]}
    assert by["AAA"]["dd_from_peak_pct"] == 27.5
    assert by["BBB"]["dd_from_peak_pct"] is None        # a risk-off trim is not a drawdown exit


# ── Batch 3: broker-only positions in Batch 1's decision ─────────────────────

def BO(t="NEWCO"):
    return {"ticker": t, "line": f"Not protected: Robinhood showed 3 shares of {t}"}


def test_broker_only_items_are_pseudo_alerts_and_never_raise():
    assert pr.broker_only_items(None) == [] and pr.broker_only_items([]) == []
    assert pr.broker_only_items([BO("a"), {"line": "x"}, "junk", None]) == [
        {"kind": "broker_only", "ticker": "A"}]


def test_a_broker_only_position_is_resent_every_trading_day_with_a_day_number():
    items = pr.broker_only_items([BO()])
    d1 = _decide(items, today=MON, last_date=None, last_fp=None, fp="x", prior=None)
    assert d1["send"] is True and d1["reason"] == "new_set"
    assert d1["open"]["broker_only:NEWCO"]["shares"] is None
    d2 = _decide(items, today=TUE, last_date=MON.isoformat(), prior=d1["open"])
    assert d2["send"] is True and d2["reason"] == "still_open"
    assert d2["day_n"] == {"broker_only:NEWCO": 2}
    # the same day, same set: once
    d3 = _decide(items, today=TUE, last_date=TUE.isoformat(), prior=d2["open"])
    assert d3["send"] is False and d3["reason"] == "unchanged_today"


def test_a_cleared_broker_only_position_drops_out_of_the_open_map():
    items = pr.broker_only_items([BO()])
    d = _decide(items, today=MON, last_date=None, last_fp=None, fp="x", prior=None)
    cleared = _decide([], today=TUE, last_date=MON.isoformat(), last_fp="x", fp="none",
                      prior=d["open"])
    assert "broker_only:NEWCO" not in cleared["open"]


def test_premarket_sends_when_a_broker_only_position_is_all_it_has(monkeypatch):
    payload = _pm_payload([], broker_only=[BO()])
    rc, sent, saved, renders, notified = _run_pm(monkeypatch, payload)
    assert rc == 0 and len(sent) == 1 and notified == []          # U4: never a red lane
    assert renders[0]["broker_only"] == [BO()]
    assert renders[0]["resend_reason"] == "new_set"
    fp = cr._fingerprint([{"kind": "broker_only", "ticker": "NEWCO"}])
    assert [s for s in saved if s[2] == 1][0][1] == fp
    assert "broker_only:NEWCO" in pr.decode_open([s for s in saved if s[2] == 10][0][1])


def test_premarket_resends_a_broker_only_position_the_next_trading_day(monkeypatch):
    fp = cr._fingerprint([{"kind": "broker_only", "ticker": "NEWCO"}])
    prior = pr.encode_open({"broker_only:NEWCO": {"since": MON.isoformat(), "shares": None}})
    states = {1: _state(fp, MON.isoformat()), 10: {"last_emailed_date": MON.isoformat(),
                                                     "last_fingerprint": prior}}
    _rc, sent, _s, renders, _n = _run_pm(monkeypatch, _pm_payload([], broker_only=[BO()]),
                                         states=states)
    assert len(sent) == 1 and renders[0]["resend_reason"] == "still_open"
    assert renders[0]["day_n"] == {"broker_only:NEWCO": 2}
    # and the same day it is not sent twice
    states2 = {1: _state(fp, TUE.isoformat()), 10: {"last_emailed_date": TUE.isoformat(),
                                                      "last_fingerprint": prior}}
    _rc, sent2, _s2, _r2, _n2 = _run_pm(monkeypatch, _pm_payload([], broker_only=[BO()]),
                                        states=states2)
    assert sent2 == []


def test_premarket_broker_only_joins_the_fingerprint_beside_a_hard_alert(monkeypatch):
    alert = {"kind": "stop_breach", "ticker": "AAPL", "shares": 10.0}
    states = {1: _state(cr._fingerprint([alert]), TUE.isoformat())}
    _rc, sent, _s, renders, _n = _run_pm(
        monkeypatch, _pm_payload([alert], broker_only=[BO()]), states=states)
    assert len(sent) == 1 and renders[0]["resend_reason"] == "new_set"


def test_premarket_a_check_that_couldnt_run_sends_nothing_by_itself_and_is_not_red(monkeypatch):
    rc, sent, _s, _r, notified = _run_pm(monkeypatch, _pm_payload([], broker_only=None))
    assert rc == 0 and sent == [] and notified == []


def test_premarket_unchecked_line_rides_in_the_footer_only_when_the_payload_has_it(monkeypatch):
    alert = {"kind": "stop_breach", "ticker": "AAPL", "shares": 10.0}
    line = ("Robinhood's share count couldn't be checked this morning; counts above are "
            "from your journal.")
    _rc, _sent, _s, renders, _n = _run_pm(
        monkeypatch, _pm_payload([alert], broker_only=None, broker_unchecked_line=line))
    assert renders[0]["footer_lines"][-1] == line
    _rc, _sent, _s, renders2, _n = _run_pm(monkeypatch, _pm_payload([alert]))
    assert line not in renders2[0]["footer_lines"]
    assert renders2[0]["broker_only"] is None


def test_premarket_wiring_reads_the_pseudo_alerts_in_all_three_places():
    src = _lane_source("_run_premarket")
    assert "_bo_items = _protective_resend.broker_only_items(" in src
    assert "+ _bo_items" in src
    assert re.search(r"_nothing_to_send = not \(alerts or velocity_alerts or split_withheld"
                     r" or _footer_items\s+or _bo_items\)", src)
    assert re.search(r"_protective_resend\.decide\(\s*alerts \+ _bo_items", src)


def test_scan_lane_feeds_the_box_its_hysteresis_inputs():
    src = _lane_source("_run_scan")
    assert "_protective_resend.open_breach_tickers(" in src
    assert "db.load_alert_state(_PROTECTIVE_OPEN_ROW)" in src
    assert "_protective_resend.book_gaps(" in src
    assert "breached_today=_bx_breached, gaps=_bx_gaps" in src
    assert "_protective_resend.box_rechecked(_box_payload)" in src


# ── Batch 3: the alert email ─────────────────────────────────────────────────

def test_email_prints_a_card_broker_line_escaped_and_omitting_it_is_byte_identical():
    a = _alert("stop_breach", "AAPL")
    _s, plain = notify.render_alert_email([a], _BUILT)
    _s2, same = notify.render_alert_email([{**a, "broker_line": None}], _BUILT, broker_only=[])
    assert plain == same
    line = "Robinhood showed 9 shares of AAPL at Fri Nov 27, 4:15 PM ET <b>x</b> & more"
    _s3, with_line = notify.render_alert_email([{**a, "broker_line": line}], _BUILT)
    assert ("Robinhood showed 9 shares of AAPL at Fri Nov 27, 4:15 PM ET "
            "&lt;b&gt;x&lt;/b&gt; &amp; more") in with_line
    assert "<b>x</b>" not in with_line


def test_email_broker_only_only_run_has_its_own_subject_subtitle_and_section():
    subj, html = notify.render_alert_email(
        [], _BUILT, broker_only=[{"ticker": "NEWCO", "line": "⚠️ Not protected: <script>x</script>"}],
        resend_reason="new_set")
    assert subj == "DRISHTA · Robinhood position not protected — NEWCO"
    assert "NOT PROTECTED" in html and "1 Robinhood position not protected" in html
    assert "&lt;script&gt;" in html and "<script>" not in html
    assert "border-left:3px solid #6b7280" in html          # neutral, like split_withheld


def test_email_broker_only_beside_alerts_leaves_the_subject_and_shows_the_day():
    subj, html = notify.render_alert_email(
        [_alert("stop_breach", "AAPL")], _BUILT, broker_only=[BO()],
        day_n={"broker_only:NEWCO": 3}, first_emailed={"broker_only:NEWCO": "2026-11-23"},
        resend_reason="new_set")
    assert subj.startswith("DRISHTA · 1 protective action today")
    assert "NOT PROTECTED" in html and "day 3" in html and "first emailed Mon Nov 23" in html


def test_email_broker_only_does_not_displace_the_split_or_footer_subjects():
    subj, _h = notify.render_alert_email([], _BUILT, split_withheld=["AAA"])
    assert subj == "DRISHTA · signal withheld — AAA"
    subj2, _h2 = notify.render_alert_email([], _BUILT, footer_tickers=["ANT"])
    assert subj2 == "DRISHTA · stop notes — ANT"


# ── fix round: the 09:45 box discloses a partial check, unpriced names kept ──

def test_book_gaps_adds_held_names_the_priced_frame_lacks_as_unknown():
    df = pd.DataFrame([{"Ticker": "AAA", "Gap to Stop (%)": 2.0, "P&L (%)": 1.0}])
    g = pr.book_gaps(df, held_tickers=["aaa", "ZZZ", "", None])
    assert g["AAA"] == {"gap_pct": 2.0, "pnl_pct": 1.0}          # a priced name keeps its gap
    assert g["ZZZ"] == {"gap_pct": None, "pnl_pct": None}
    assert set(g) == {"AAA", "ZZZ"}
    assert pr.book_gaps(df) == pr.book_gaps(df, held_tickers=None) and set(pr.book_gaps(df)) == {"AAA"}
    assert set(pr.book_gaps(None, held_tickers=["ZZZ"])) == {"ZZZ"}


def test_a_breached_name_that_cant_be_priced_at_0945_stays_in_the_box():
    df = pd.DataFrame([{"Ticker": "BBB", "Gap to Stop (%)": 9.0, "P&L (%)": 1.0}])
    gaps = pr.book_gaps(df, held_tickers=["AAA", "BBB"])          # AAA dropped out of the frame
    items, _u = pr.exit_box_items(_payload([]), [], False, breached_today={"AAA", "BBB"}, gaps=gaps)
    assert [i["ticker"] for i in items] == ["AAA"]               # BBB recovered; AAA unknown: kept
    # without the held-name union the unpriced name would read as gone (the old behaviour)
    gone, _u2 = pr.exit_box_items(_payload([]), [], False, breached_today={"AAA"},
                                  gaps=pr.book_gaps(df))
    assert gone == []


def _action_email(items, **kw):
    top = {"ticker": "ZZZ", "composite_score": 80.0, "sizing": {}}
    return notify.render_daily_action_email(top, items, [], "2026-11-24T09:45:00-05:00", **kw)


def test_exit_box_with_items_and_an_unavailable_check_carries_the_disclosure_and_footer():
    items = [{"ticker": "AAA", "signal_type": "STOP BREACHED", "pnl_pct": 1.0}]
    _s, plain = _action_email(items, exit_check_unavailable=True, exits_rechecked=True)
    _s2, partial = _action_email(items, exit_check_unavailable=True, exits_rechecked=True,
                                 exits_partial=True)
    assert "the list above may be incomplete" not in plain          # omitted kwarg: unchanged
    assert "Some exit checks couldn&#x27;t run" in partial or "Some exit checks couldn't run" in partial
    assert "Check 🏠 Home before buying." in partial
    assert "are partial (some could not run" in partial
    assert "re-checked at this run's prices" not in partial and "8am premarket run" not in partial
    _s3, p8 = _action_email(items, exit_check_unavailable=True, exits_partial=True)
    assert "are partial (some could not run" in p8 and "8am premarket run" not in p8
    assert "STOP BREACHED" in partial and "HANDLE EXITS BEFORE ENTERING" in partial


def test_exits_partial_omitted_is_byte_identical_and_an_empty_box_keeps_its_banner():
    items = [{"ticker": "AAA", "signal_type": "EXIT"}]
    a = _action_email(items, exit_check_unavailable=True)
    b = _action_email(items, exit_check_unavailable=True, exits_partial=False)
    assert a == b
    _s, empty = _action_email([], exit_check_unavailable=True, exits_partial=True)
    assert "COULD NOT CHECK FOR EXITS TODAY" in empty
    assert "the list above may be incomplete" not in empty and "are partial (" not in empty


def test_scan_lane_passes_exits_partial_and_discloses_an_unreadable_open_row():
    src = _lane_source("_run_scan")
    assert re.search(r"if exit_alerts and exit_check_unavailable:\s+_unpriced_kw\[\"exits_partial\"\] = True", src)
    assert "_bx_state = db.load_alert_state(_PROTECTIVE_OPEN_ROW)" in src
    assert re.search(r"if _bx_state is None:.*?exit_check_unavailable = True", src, re.S)
    assert "held_tickers=_scan_ctx.get(\"held_tickers\")" in src
    assert "open-breach read raised" not in src                     # the dead except is gone

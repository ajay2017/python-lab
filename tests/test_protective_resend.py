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
        result = hae.compute_protective_alerts(D(2026, 7, 27), ctx=ctx)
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
    assert by["deterioration_exit"]["shares"] is None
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
    return {"alerts": alerts, "errors": [], **kw}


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
    assert len({cr._PROTECTIVE_ROW, cr._EOD_ROW, cr._BUY_ROW, cr._INTRADAY_ROW, cr._DB_OUTAGE_ROW,
                cr._BROKER_FAILURE_ROW, cr._WATCHLIST_ENTRIES_ROW, cr._ACCT_REPAIR_REFUSAL_ROW,
                cr._PROTECTIVE_OPEN_ROW}) == 9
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
    ("_run_scan", "morning_action_email_not_delivered", "failures"),
    ("_run_scan", "watchlist_entries_email_not_delivered", "failures"),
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
    assert re.search(r"compute_protective_alerts\(today=now_et\.date\(\), ctx=_scan_ctx\)", src)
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

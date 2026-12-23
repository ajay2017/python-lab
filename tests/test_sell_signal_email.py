"""SellSignalEitherOr C5 (TDD step 1, FAILING TESTS ONLY): the 08:00 protective email carries the
Strong Sell pre-earnings exit (kind "sell_signal_exit"), the risk-off trim skips a name Home exits,
and the deterioration EXIT email says "Sell all N shares" under the same D2 name as the app.

Covers T-E1..T-E7. Spec: scratchpad sell_signal_build_spec.md section 5 and the adversarial note
(D2: the email matches the app; the Sell TRIM is never emailed, Q8). Engine harness modelled on
tests/test_b1_c2_conditional_ownership.py `_engine`.

T-E5 is expected to PASS at HEAD (see the test): `protective_resend.decide` already guards
`old is not None`, so a None -> N share change is not "worse" today; the test pins it for the new kind.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from unittest.mock import patch

import pytest

from stock_analyzer import constants as C
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import notify
from stock_analyzer import protective_resend as pr
from stock_analyzer import risk_off_session as ros
from stock_analyzer.market_time import ET
from tests.conftest import make_port_df

TODAY = date(2026, 12, 7)                              # a Monday
MON_PRE = ET.localize(datetime(2026, 12, 7, 8, 0))     # the 08:00 premarket lane
FRI = "2026-12-04"


def _pct() -> float:
    return C.SELL_SIGNAL_TRIM_PCT


def _iso(days):
    return (TODAY + timedelta(days=days)).isoformat()


def _fmt(d) -> str:
    return ros._fmt_date(d)


def _bundle(iso=None, when="", state="date"):
    b = {"earnings": iso}
    if state == "date":
        res = {"state": "date", "date": iso, "disagree": None}
        if when:
            res["when"] = when
    else:
        res = {"state": state, "date": None}
    b["earnings_resolved"] = res
    return b


def _det(tier, t="AAA", shares=100):
    return {"tier": tier, "ticker": t, "shares": shares, "dd_from_peak_pct": 22.0,
            "peak": 130.0, "trend_ma": 50, "below_ma_count": 3, "rel_strength": -4.0,
            "trim_floor": 10.0, "exit_floor": 20.0, "pnl_pct": -5.0, "weight_pct": 14.0,
            "price": 100.0, "dollar_risk": 10000.0, "peak_basis": "entry"}


def _port(rows, *, last_close=105.0, gap=None, exact=None):
    df = make_port_df(rows)
    df["Stop Last Close"] = last_close
    df["Stop Last Session"] = FRI
    if exact is not None:
        df["Shares Exact"] = exact
    return df


def _row(t="AAA", signal="Strong Sell", score=25.0, shares=100, gap=None, **kw):
    return {"ticker": t, "signal": signal, "score": score, "shares": shares, "weight": 9.0,
            "pnl_pct": -6.0, "gap_to_stop": gap, "stop": 100.0, "price": 100.0, **kw}


def _engine(df, held, det=(), now=MON_PRE):
    ctx = {"ok": True, "errors": [], "port_df": df, "held_data": held, "fragility": None,
           "spy_6mo": None, "spy_1y": None, "vix": None}
    seen: dict = {}

    def _risk_off(*a, **kw):
        seen.update(kw)
        return []

    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.headless_alert_engine.deterioration_signals",
               return_value=[dict(d) for d in det]), \
         patch("stock_analyzer.headless_alert_engine.db.load_broker_position_snapshot",
               return_value=None), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", side_effect=_risk_off):
        res = hae.compute_protective_alerts(TODAY, now_et=now)
    return res["alerts"], seen


def _of(alerts, t="AAA"):
    return [a for a in alerts if a.get("ticker") == t]


# ── T-E1 ─────────────────────────────────────────────────────────────────────────────────

def test_t_e1_the_0800_email_carries_the_exit_with_an_exact_count():
    df = _port([_row()])
    alerts, _ = _engine(df, {"AAA": _bundle(_iso(4))})
    (a,) = _of(alerts)
    assert a["kind"] == "sell_signal_exit"
    assert a["action"] == "SELL — Sell signal before earnings"
    assert a["directive"] == (
        "Sell all 100 shares of AAA at today's open: its composite score is in the Strong Sell "
        f"zone and it reports in 4d ({_fmt(TODAY + timedelta(days=4))}).")
    assert a["trigger"] == (
        "A Strong Sell is not held through its report. If any of it is still held after the "
        f"report and it still reads Sell, the rule is the {_pct():.0f}% trim.")
    assert a["shares"] == 100


def test_t_e1_a_fractional_holding_is_sold_exactly():
    df = _port([_row(shares=12)], exact=12.5)
    alerts, _ = _engine(df, {"AAA": _bundle(_iso(4))})
    (a,) = _of(alerts)
    assert a["shares"] == 12.5 and a["directive"].startswith("Sell all 12.5 shares of AAA at today's open:")


def test_t_e1_only_a_strong_sell_inside_the_window_with_a_confirmed_date_is_emailed():
    df = _port([_row("AAA"), _row("BBB"), _row("CCC"), _row("DDD")])
    held = {"AAA": _bundle(_iso(4)),                                   # emailed
            "BBB": _bundle(_iso(C.EARNINGS_IMMINENT_DAYS + 1)),        # out of the window
            "CCC": _bundle(_iso(4), state="failed"),                   # an unconfirmed date is never an exit
            "DDD": _bundle(_iso(4), when="bmo")}
    alerts, _ = _engine(df, held)
    got = {a["ticker"] for a in alerts if a["kind"] == "sell_signal_exit"}
    assert got == {"AAA", "DDD"}                       # DDD: a BMO report 4 days out is still ahead of today's open


# ── T-E2 ─────────────────────────────────────────────────────────────────────────────────

def test_t_e2_no_second_alert_for_a_name_a_deterioration_exit_already_sells():
    df = _port([_row("AAA"), _row("BBB")])
    held = {"AAA": _bundle(_iso(4)), "BBB": _bundle(_iso(4))}
    alerts, _ = _engine(df, held, det=[_det("EXIT", "AAA")])
    assert [a["kind"] for a in _of(alerts)] == ["deterioration_exit"]
    assert [a["kind"] for a in _of(alerts, "BBB")] == ["sell_signal_exit"]      # control: the other name


def test_t_e2_no_second_alert_for_a_name_a_definite_stop_breach_already_sells():
    df = _port([_row(gap=-2.0), _row("BBB")], last_close=95.0)   # AAA's last close is below its stop
    df.loc[df["Ticker"] == "BBB", "Gap to Stop (%)"] = 8.0
    held = {"AAA": _bundle(_iso(4)), "BBB": _bundle(_iso(4))}
    alerts, _ = _engine(df, held)
    assert [a["kind"] for a in _of(alerts)] == ["stop_breach"]
    assert [a["kind"] for a in _of(alerts, "BBB")] == ["sell_signal_exit"]      # control: the other name


def test_t_e2_a_conditional_stop_does_not_claim_the_name_the_exit_does_and_carries_its_sentence():
    df = _port([_row(gap=-2.0)], last_close=105.0)     # below the stop only on today's live price
    alerts, _ = _engine(df, {"AAA": _bundle(_iso(4))})
    (a,) = _of(alerts)
    assert a["kind"] == "sell_signal_exit"
    assert a["stop_watch"]["text"] in a["trigger"]


# ── T-E3 ─────────────────────────────────────────────────────────────────────────────────

def test_t_e3_the_risk_off_trim_excludes_the_name_the_email_exits():
    df = _port([_row(), _row("BBB", signal="Hold", score=60.0)])
    _, seen = _engine(df, {"AAA": _bundle(_iso(4)), "BBB": _bundle(**{"iso": None, "state": "no_date"})})
    assert "AAA" in {str(t).upper() for t in seen["exclude_tickers"]}
    assert "BBB" not in {str(t).upper() for t in seen["exclude_tickers"]}


# ── T-E4 ─────────────────────────────────────────────────────────────────────────────────

def test_t_e4_the_box_label_and_the_card_style():
    assert pr._BOX_LABEL["sell_signal_exit"] == "SELL BEFORE EARNINGS"
    accent, label = notify._KIND_STYLE["sell_signal_exit"]
    assert label == "📉 SELL BEFORE EARNINGS" and accent.startswith("#")


def test_t_e4_the_0945_box_lists_the_exit_and_the_email_card_headline_reads_it():
    alert = {"kind": "sell_signal_exit", "ticker": "AAA", "action": "SELL — Sell signal before earnings",
             "directive": "Sell all 100 shares of AAA at today's open: x.", "why": "w", "trigger": "t",
             "weight": 9.0, "pnl_pct": -6.0, "shares": 100}
    items, _unavailable = pr.exit_box_items({"alerts": [alert]}, [], False)
    (item,) = [i for i in items if i["ticker"] == "AAA"]
    assert item["kind"] == "sell_signal_exit" and item["signal_type"] == "SELL BEFORE EARNINGS"
    _subject, html = notify.render_alert_email([alert], "2026-12-07T08:00:00-05:00")
    assert "SELL BEFORE EARNINGS" in html


# ── T-E5 ─────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind", ["sell_signal_exit", "deterioration_exit"])
def test_t_e5_an_exit_going_from_no_count_to_an_exact_count_is_not_worse(kind):
    # EXPECTED TO PASS AT HEAD: decide() only reads "worse" when BOTH the old and the new count are
    # known (`old is not None`), so the spec's concern is already handled. Pinned for both kinds so
    # the A4 change (a deterioration EXIT gaining a count) cannot make a re-send.
    key = f"{kind}:AAA"
    alert = {"kind": kind, "ticker": "AAA", "shares": 100}
    out = pr.decide([alert], today=TODAY, last_emailed_date=TODAY, last_fp="fp", fp="fp",
                    prior_open={key: {"since": TODAY.isoformat(), "shares": None}},
                    sessions_between=lambda a, b: 0)
    assert out["send"] is False and out["reason"] == pr.REASON_UNCHANGED


# ── T-E6 ─────────────────────────────────────────────────────────────────────────────────

def test_t_e6_a_sell_trim_is_never_emailed_only_the_exit_is():
    df = _port([_row("AAA"), _row("BBB", signal="Sell", score=40.0),
                _row("CCC", signal="Sell", score=40.0)])
    held = {"AAA": _bundle(_iso(4)),
            "BBB": _bundle(_iso(4)),                                     # a Sell in the window: 50% trim
            "CCC": _bundle(**{"iso": None, "state": "no_date"})}          # a Sell outside it: 25% trim
    alerts, _ = _engine(df, held)
    assert {a["ticker"] for a in alerts if a["kind"] == "sell_signal_exit"} == {"AAA"}
    assert not [a for a in alerts if a["kind"] == "sell_signal"]
    assert _of(alerts, "BBB") == [] and _of(alerts, "CCC") == []


# ── T-E7 ─────────────────────────────────────────────────────────────────────────────────

def test_t_e7_the_deterioration_exit_email_says_sell_all_n_shares_under_the_d2_name():
    df = _port([_row("AAA", signal="Hold", score=60.0)])
    alerts, _ = _engine(df, {"AAA": _bundle(**{"iso": None, "state": "no_date"})}, det=[_det("EXIT")])
    (a,) = [x for x in _of(alerts) if x["kind"] == "deterioration_exit"]
    assert a["action"] == "SELL — Deterioration Exit"        # SC7: the app and the email read the same
    assert a["directive"] == "Sell all 100 shares of AAA: down 22.0% from its peak and below its 50-day trend."
    assert a["trigger"] == "Deterioration exit: sell at today's open."
    assert a["shares"] == 100
    for text in (a["directive"], a["trigger"], a["action"]):
        assert "reduce" not in text.lower()


def test_t_e7_an_unreadable_count_says_sell_all_of_and_sizes_nothing():
    df = _port([_row("AAA", signal="Hold", score=60.0, shares=0)])
    alerts, _ = _engine(df, {"AAA": _bundle(**{"iso": None, "state": "no_date"})}, det=[_det("EXIT", shares=0)])
    (a,) = [x for x in _of(alerts) if x["kind"] == "deterioration_exit"]
    assert a["directive"] == "Sell all of AAA: down 22.0% from its peak and below its 50-day trend."
    assert a["shares"] is None


# ── fix round 1, N6: an unreadable earnings view is a visible error, not a silent no-exit ──

def _engine_result(df, held, now=MON_PRE):
    ctx = {"ok": True, "errors": [], "port_df": df, "held_data": held, "fragility": None,
           "spy_6mo": None, "spy_1y": None, "vix": None}
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.headless_alert_engine.deterioration_signals", return_value=[]), \
         patch("stock_analyzer.headless_alert_engine.db.load_broker_position_snapshot",
               return_value=None), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", return_value=[]):
        return hae.compute_protective_alerts(TODAY, now_et=now)


def test_n6_an_unreadable_earnings_view_adds_an_error_line_naming_the_unchecked_exit():
    df = _port([_row()])
    with patch("stock_analyzer.headless_alert_engine.sell_signal_trim.read_view",
               return_value=None):
        res = _engine_result(df, {"AAA": _bundle(_iso(4))})
    assert not _of(res["alerts"])
    assert ("sell-signal earnings read failed: a Strong Sell's pre-report exit couldn't be "
            "checked") in res["errors"]
    # a readable view adds no such line
    res2 = _engine_result(df, {"AAA": _bundle(_iso(4))})
    assert not [e for e in res2["errors"] if "sell-signal earnings read failed" in e]

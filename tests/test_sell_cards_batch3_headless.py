"""Sell-cards Batch 3, the 08:00 protective email's engine side (SellSizeJournalShares,
BrokerOnlyUnprotected): `compute_protective_alerts` reads the same filtered drift verdict
Home shows, isolated so a snapshot fault never aborts the alerts.
"""
import datetime as _real
from datetime import date
from unittest.mock import patch

import pandas as pd
import pytest

from stock_analyzer import broker_qty_check as bq
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import notify

pytestmark = pytest.mark.fast

TODAY = date(2026, 11, 30)                    # a Monday: Friday's snapshot is stale
SYNC = "2026-11-27T16:15:00-05:00"


class _FakeDT(_real.datetime):
    """"Now" is Monday 2026-11-30 08:00 ET (Friday's 4:15 PM snapshot is 63 h old: stale)."""
    @classmethod
    def now(cls, tz=None):
        return hae._ET.localize(_real.datetime(2026, 11, 30, 8, 0))


def _row(t, gap=5.0, shares=10, price=100.0):
    return {"Ticker": t, "Gap to Stop (%)": gap, "Price": price, "Shares": shares, "Stop": 90.0,
            "Weight (%)": 10.0, "P&L (%)": 1.0, "Score": 60.0, "Signal": "Hold"}


def _run(rows, holdings, snapshot, *, det=None, trades=None, trades_read=True, snap_exc=None):
    ctx = {"ok": True, "errors": [], "port_df": pd.DataFrame(rows), "held_data": {},
           "fragility": None, "spy_6mo": None, "spy_1y": None, "vix": None,
           "holdings_df": pd.DataFrame([{"Ticker": t, "Shares": s} for t, s in holdings]),
           "trades_df": trades, "trades_read": trades_read}

    def _load():
        if snap_exc is not None:
            raise snap_exc
        return snapshot
    with patch("stock_analyzer.headless_alert_engine.deterioration_signals", return_value=det or []), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", return_value=[]), \
         patch.object(hae.db, "load_broker_position_snapshot", side_effect=_load), \
         patch.object(hae, "datetime", _FakeDT):
        return hae.compute_protective_alerts(TODAY, ctx=ctx)


def _snap(positions):
    return {"positions": positions, "captured_at": SYNC, "all_accounts_ok": True}


def _breach(r):
    return next(a for a in r["alerts"] if a["kind"] == "stop_breach")


def test_a_breach_card_gets_the_dated_robinhood_line_and_the_size_stays_the_journals():
    r = _run([_row("AAA", gap=-2.0, shares=4)], [("AAA", 4)], _snap({"AAA": 10.0}))
    a = _breach(r)
    assert a["shares"] == 4.0 and "4" in a["directive"]
    assert a["broker_line"].startswith("Robinhood showed 10 shares of AAA at Fri Nov 27, 4:15 PM ET")
    assert "(not re-checked since)" in a["broker_line"]          # a Friday snapshot read Monday
    assert "sell every share you hold" in a["broker_line"]
    assert r["broker_only"] == [] and r["broker_unchecked_line"] is None


def test_a_clean_snapshot_prints_no_line_and_no_matches_claim():
    r = _run([_row("AAA", gap=-2.0, shares=4)], [("AAA", 4)], _snap({"AAA": 4.0}))
    assert _breach(r)["broker_line"] is None
    assert r["broker_only"] == []


def test_a_robinhood_only_position_is_listed_and_adds_no_card_or_size():
    r = _run([_row("AAA")], [("AAA", 4)], _snap({"AAA": 4.0, "NEWCO": 3.0}))
    assert r["alerts"] == []
    assert [b["ticker"] for b in r["broker_only"]] == ["NEWCO"]
    assert "Robinhood showed 3 shares of NEWCO" in r["broker_only"][0]["line"]
    assert "no stop, deterioration or risk-off check runs on those shares" in r["broker_only"][0]["line"]


def test_no_snapshot_is_not_checked_never_clean_and_the_footer_line_needs_a_sized_alert():
    sized = _run([_row("AAA", gap=-2.0, shares=4)], [("AAA", 4)], None)
    assert sized["broker_only"] is None
    assert "couldn't be checked this morning" in sized["broker_unchecked_line"]
    assert _breach(sized)["broker_line"] is None
    det = [{"ticker": "AAA", "tier": "EXIT", "dd_from_peak_pct": 30.0, "trend_ma": 50,
            "exit_floor": 20.0, "pnl_pct": 1.0, "weight_pct": 10.0}]
    # re-pinned (SellSignalEitherOr A4): a deterioration EXIT now prints its exact count, so the
    # unsized alert needs a book count that can't be read (0 shares and none in the payload)
    unsized = _run([_row("AAA", shares=0)], [("AAA", 4)], None, det=det)
    assert unsized["broker_only"] is None and unsized["broker_unchecked_line"] is None
    quiet = _run([_row("AAA")], [("AAA", 4)], None)
    assert quiet["alerts"] == [] and quiet["broker_unchecked_line"] is None


def test_a_snapshot_load_that_raises_never_aborts_the_alerts():
    r = _run([_row("AAA", gap=-2.0, shares=4)], [("AAA", 4)], None, snap_exc=RuntimeError("db down"))
    assert [a["kind"] for a in r["alerts"]] == ["stop_breach"]
    assert r["broker_only"] is None
    assert any("broker share-count check failed" in e for e in r["errors"])
    assert "couldn't be checked this morning" in r["broker_unchecked_line"]


def test_a_raising_card_line_never_drops_a_card():
    with patch.object(bq, "card_line", side_effect=RuntimeError("boom")):
        r = _run([_row("AAA", gap=-2.0, shares=4)], [("AAA", 4)], _snap({"AAA": 10.0}))
    assert [a["kind"] for a in r["alerts"]] == ["stop_breach"]
    assert r["alerts"][0]["broker_line"] is None


def test_a_trade_logged_after_the_snapshot_never_makes_a_line_but_an_unreadable_journal_excuses_nothing():
    trades = pd.DataFrame([{"ticker": "AAA", "action": "BUY", "shares": 6.0, "price": 10.0,
                            "traded_at": "2026-11-27T17:00:00-05:00",
                            "traded_at_time_kind": "fill"}])
    rows, hold = [_row("AAA", gap=-2.0, shares=10)], [("AAA", 10)]
    excused = _run(rows, hold, _snap({"AAA": 4.0}), trades=trades)
    assert _breach(excused)["broker_line"] is None
    unreadable = _run(rows, hold, _snap({"AAA": 4.0}), trades=trades, trades_read=False)
    assert _breach(unreadable)["broker_line"] is not None


def test_the_alert_email_prints_the_card_line_and_the_section_end_to_end():
    r = _run([_row("AAA", gap=-2.0, shares=4)], [("AAA", 4)], _snap({"AAA": 10.0, "NEWCO": 3.0}))
    _s, html = notify.render_alert_email(r["alerts"], r["built_at"], broker_only=r["broker_only"])
    assert "Robinhood showed 10 shares of AAA" in html
    assert "NOT PROTECTED" in html and "NEWCO" in html

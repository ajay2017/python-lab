"""RiskOffCompoundsAcrossSessions, C2 of RiskOffRepeatsAfterLog (docs/plans/risk-off-repeats.md
"C2 build spec"): after a name's risk-off trim is sold on session S, a later risk-off session
proposes the next trim of that name only when SPY's latest close is at or below S's close x
(100 - RISK_OFF_RETRIM_SPY_DROP_PCT) / 100, or once the sale is more than
RISK_OFF_RETRIM_MAX_SESSIONS sessions old. Otherwise the name gets no card and a "no further
trim on T yet" line (risk_off_done), and stays add-paused as a hold entry.

Owner 2026-12-22: Q2 = (b) 5% / 40 sessions; Q-E = E3 (a 200-day reclaim never ends the hold);
Q-B a BUY of T after S voids the anchor; Q-H held names write no exit_signals row.

Live case 2026-12-21 / 22: the owner sold 1 OKTA (of 6) on Monday's risk-off card; Tuesday's
Home build proposed "Trim 1 share of OKTA (≈20% …)" again (Monday's sale is outside Tuesday's
C1 sale window). Written FIRST by the lead; fails at `5ed4da68` (no `risk_off_pace` module).
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pandas as pd

from stock_analyzer import daily_briefing as db
from stock_analyzer import data
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import risk_off_pace as rop
from tests.test_batch_1d_sell_card_text import _tiny_port
from tests.test_brief_consolidation_c2 import _held

_ET = ZoneInfo("America/New_York")
_MON = date(2026, 12, 21)
_TUE = date(2026, 12, 22)
_TUE_EVENING = datetime(2026, 12, 22, 20, 0, tzinfo=_ET)


def _sessions_ending(end, n):
    out, d = [], end
    while len(out) < n:
        if data.is_trading_day(d):
            out.append(d)
        d -= timedelta(days=1)
    return list(reversed(out))


def _spy(end=_TUE, n=230, overrides=None):
    """A dated, fresh, steadily falling SPY frame (below its 200-day), last bar on `end`,
    with exact closes pinned on the given session dates."""
    days = _sessions_ending(end, n)
    closes = [700.0 - 0.4 * i for i in range(n)]
    for d, c in (overrides or {}).items():
        closes[days.index(d)] = c
    idx = pd.DatetimeIndex(pd.to_datetime(days)).tz_localize(_ET)
    return pd.DataFrame({"Close": closes}, index=idx)


def _log(*rows):
    """Trade journal rows: (ticker, action, shares, traded_at ISO)."""
    return pd.DataFrame([{"ticker": t, "action": a, "shares": s, "price": 100.0, "traded_at": ts}
                         for t, a, s, ts in rows])


def _sigs(*rows):
    """exit_signals rows: (ticker, signal_date ISO, signal_type)."""
    return pd.DataFrame([{"ticker": t, "signal_date": d, "signal_type": k} for t, d, k in rows])


_OKTA_SOLD_MON = _log(("AAA", "SELL", 1.0, "2026-12-21T15:05:00+00:00"))
_OKTA_ROW_MON = _sigs(("AAA", "2026-12-21", "RISK_OFF"))


def _card(t="AAA", shares=1):
    return {"kind": "risk_off_derisk", "ticker": t, "trim_shares": shares,
            "position_shares": 5.0, "directive": f"Trim {shares} share of {t}.",
            "why": "Your book is fragile.", "trigger": "generic"}


def _pace(cards, *, trades_df=_OKTA_SOLD_MON, signals_df=_OKTA_ROW_MON, spy_df=None,
          today=_TUE, journal_unread=False, signals_unread=False):
    return rop.pace(cards, trades_df=trades_df, journal_unread=journal_unread,
                    signals_df=signals_df, signals_unread=signals_unread,
                    spy_df=_spy(overrides={_MON: 600.0, _TUE: 590.0}) if spy_df is None else spy_df,
                    today=today)


# -- the live case, Home's Brief ---------------------------------------------------------------

def _brief(port, **kw):
    return db.build_daily_briefing(
        port, [], [], [], [], _held(), None, 10000.0, _TUE,
        fragility={"severity": "fragile"},
        spy_trend_df=_spy(overrides={_MON: 600.0, _TUE: 590.0}), vix_level=14.0,
        now_et=_TUE_EVENING, **kw)


def _ro(res):
    return [i for i in res["act_today"] if i.get("kind") == "risk_off_derisk"]


def test_a_trim_sold_yesterday_is_held_today_while_spy_is_not_5pct_lower():
    res = _brief(_tiny_port({"AAA": 5.0}), trades_df=_OKTA_SOLD_MON,
                 risk_off_signals=_OKTA_ROW_MON, risk_off_signals_unread=False)
    assert [c["ticker"] for c in _ro(res)] == ["BBB", "CCC"]        # no AAA, no DDD backfill
    assert res["risk_off_held_tickers"] == ["AAA"]
    assert "no further trim on AAA yet" in res["risk_off_done"]
    assert "570.00" in res["risk_off_done"]                          # 600 x 95 / 100
    assert any(h.get("ticker") == "AAA" and h.get("kind") == "risk_off_done"
               for h in res["risk_off_hold_items"])


def test_not_wired_leaves_the_brief_as_c1_built_it():
    res = _brief(_tiny_port({"AAA": 5.0}), trades_df=_OKTA_SOLD_MON)
    assert [c["ticker"] for c in _ro(res)] == ["AAA", "BBB", "CCC"]
    assert res["risk_off_held_tickers"] is None


# -- the same case, the 08:00 engine ----------------------------------------------------------

def _engine(port, trades_df, signals_df, signals_read=True):
    ctx = {"ok": True, "errors": [], "port_df": port.copy(), "held_data": _held(),
           "fragility": {"severity": "fragile"}, "spy_6mo": None,
           "spy_1y": _spy(overrides={_MON: 600.0, _TUE: 590.0}), "vix": 14.0,
           "trades_df": trades_df, "trades_read": True,
           "risk_off_signals": signals_df, "risk_off_signals_read": signals_read}
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.headless_alert_engine.deterioration_signals", return_value=[]):
        return hae.compute_protective_alerts(_TUE)


def test_the_engine_holds_the_name_and_writes_no_risk_off_row_for_it():
    res = _engine(_tiny_port({"AAA": 5.0}), _OKTA_SOLD_MON, _OKTA_ROW_MON)
    assert "AAA" not in [a["ticker"] for a in res["alerts"] if a["kind"] == "risk_off_derisk"]
    assert "AAA" not in [s.get("ticker") for s in res.get("risk_off_signals") or []]
    assert res["risk_off_held_tickers"] == ["AAA"]
    assert "no further trim on AAA yet" in res["risk_off_done"]


# -- pace(): the deepening boundary -----------------------------------------------------------

def test_at_the_level_the_next_trim_comes_with_the_deepened_sentence():
    out, held, _ = _pace([_card()], spy_df=_spy(overrides={_MON: 600.0, _TUE: 570.0}))
    assert [c["ticker"] for c in out] == ["AAA"] and held == []
    assert "This is the next risk-off trim of AAA" in out[0]["why"]


def test_a_cent_above_the_level_holds():
    out, held, _ = _pace([_card()], spy_df=_spy(overrides={_MON: 600.0, _TUE: 570.01}))
    assert out == [] and [h["ticker"] for h in held] == ["AAA"]
    assert held[0]["level"] == 570.0


# -- the 40-session cap -----------------------------------------------------------------------

def _sale_n_sessions_back(n):
    d = _TUE
    for _ in range(n):
        d = data.previous_trading_day(d)
    return d


def test_forty_sessions_holds_and_forty_one_frees():
    for n, expect_held in ((40, True), (41, False)):
        s = _sale_n_sessions_back(n)
        assert data.trading_sessions_between(s, _TUE) == n
        out, held, _ = _pace(
            [_card()], trades_df=_log(("AAA", "SELL", 1.0, f"{s.isoformat()}T16:00:00+00:00")),
            signals_df=_sigs(("AAA", s.isoformat(), "RISK_OFF")),
            spy_df=_spy(overrides={s: 600.0, _TUE: 590.0}))
        assert bool(held) is expect_held, n


# -- E3: a VIX-only episode and a 200-day reclaim never end the hold --------------------------

def test_vix_only_episode_holds_with_spy_above_its_200_day():
    days = _sessions_ending(_TUE, 230)
    rising = pd.DataFrame({"Close": [400.0 + 0.5 * i for i in range(230)]},
                          index=pd.DatetimeIndex(pd.to_datetime(days)).tz_localize(_ET))
    rising.loc[rising.index[-2], "Close"] = 600.0            # Mon
    rising.loc[rising.index[-1], "Close"] = 594.0            # Tue, -1%
    out, held, _ = _pace([_card()], spy_df=rising)
    assert out == [] and [h["ticker"] for h in held] == ["AAA"]


# -- Q-B: a buy-back after the sale voids the anchor ------------------------------------------

def test_a_buy_after_the_anchor_voids_it():
    trades = _log(("AAA", "SELL", 1.0, "2026-12-18T16:00:00+00:00"),
                  ("AAA", "BUY", 2.0, "2026-12-21T16:00:00+00:00"))
    out, held, _ = _pace([_card()], trades_df=trades,
                         signals_df=_sigs(("AAA", "2026-12-18", "RISK_OFF")),
                         spy_df=_spy(overrides={date(2026, 12, 18): 600.0, _TUE: 590.0}))
    assert [c["ticker"] for c in out] == ["AAA"] and held == []


# -- the anchor needs a risk-off row on S or the session before -------------------------------

def test_a_sale_with_no_risk_off_row_is_no_anchor():
    out, held, _ = _pace([_card()], signals_df=_sigs(("AAA", "2026-12-17", "RISK_OFF")))
    assert [c["ticker"] for c in out] == ["AAA"] and held == []


def test_a_row_on_the_session_before_the_sale_counts():
    out, held, _ = _pace([_card()], signals_df=_sigs(("AAA", "2026-12-18", "RISK_OFF")))
    assert out == [] and [h["ticker"] for h in held] == ["AAA"]


# -- time matrix ------------------------------------------------------------------------------

def test_saturday_after_a_holiday_holds_a_monday_anchor():
    sat = date(2026, 12, 26)                                 # Fri 12-25 is a holiday
    out, held, _ = _pace([_card()], today=sat,
                         spy_df=_spy(end=date(2026, 12, 24),
                                     overrides={_MON: 600.0, date(2026, 12, 24): 590.0}))
    assert out == [] and [h["ticker"] for h in held] == ["AAA"]


def test_a_sale_inside_todays_window_is_left_to_c1():
    # Tuesday's own sale belongs to C1's settle, never to pace.
    out, held, _ = _pace([_card()],
                         trades_df=_log(("AAA", "SELL", 1.0, "2026-12-22T15:00:00+00:00")),
                         signals_df=_sigs(("AAA", "2026-12-22", "RISK_OFF")))
    assert [c["ticker"] for c in out] == ["AAA"] and held == []


def test_an_after_hours_utc_timestamp_counts_on_its_et_session():
    # 20:30 ET Monday = 01:30Z Tuesday: a Monday sale, so Tuesday holds.
    out, held, _ = _pace([_card()],
                         trades_df=_log(("AAA", "SELL", 1.0, "2026-12-22T01:30:00+00:00")))
    assert out == [] and [h["ticker"] for h in held] == ["AAA"]


def test_a_saturday_dated_sale_counts_as_friday():
    fri, sat = date(2026, 12, 18), "2026-12-19T15:00:00+00:00"
    out, held, _ = _pace([_card()], trades_df=_log(("AAA", "SELL", 1.0, sat)),
                         signals_df=_sigs(("AAA", fri.isoformat(), "RISK_OFF")),
                         spy_df=_spy(overrides={fri: 600.0, _TUE: 590.0}))
    assert out == [] and held[0]["anchor"] == fri


# -- unread inputs fail toward the protective sale, with a rider ------------------------------

def test_an_unread_journal_keeps_the_card_with_rider_a():
    out, held, _ = _pace([_card()], trades_df=None, journal_unread=True)
    assert [c["ticker"] for c in out] == ["AAA"] and held == []
    assert "(the trade journal couldn't be read to check)" in out[0]["directive"]


def test_unread_signals_keep_a_would_be_held_card_with_rider_b():
    out, held, _ = _pace([_card()], signals_df=None, signals_unread=True)
    assert [c["ticker"] for c in out] == ["AAA"] and held == []
    assert ("the record of risk-off trims couldn't be read to check" in out[0]["directive"])


def test_an_undated_spy_frame_keeps_the_card_with_rider_c():
    out, held, _ = _pace([_card()], spy_df=pd.DataFrame({"Close": [600.0 - i for i in range(230)]}))
    assert [c["ticker"] for c in out] == ["AAA"] and held == []
    assert "closes since then couldn't be read to check" in out[0]["directive"]


def test_not_wired_is_byte_identical():
    cards = [_card()]
    out, held, _ = rop.pace(cards, trades_df=None, journal_unread=False, signals_df=_OKTA_ROW_MON,
                            signals_unread=False, spy_df=_spy(), today=_TUE)
    assert out == cards and held == []


# -- the sub-share line keeps its own wording -------------------------------------------------

def test_a_zero_share_card_passes_through_untouched():
    cards = [_card(shares=0)]
    out, held, _ = _pace(cards)
    assert out == cards and held == []


# -- junk never raises, inputs are not mutated ------------------------------------------------

def test_junk_never_raises_and_inputs_are_not_mutated():
    cards = [_card(), "junk", None, {"ticker": None}]
    before = [dict(c) if isinstance(c, dict) else c for c in cards]
    rop.pace(cards, trades_df=pd.DataFrame({"x": [1]}), journal_unread=False,
             signals_df=pd.DataFrame({"y": [2]}), signals_unread=False, spy_df="junk", today=_TUE)
    assert cards == before


# ======================================================================================
# Additions by the C2 engine build: the remaining spec cases
# ======================================================================================

import pytest

from stock_analyzer import decision_bucket as dbk
from stock_analyzer import risk_off_session as ros
from stock_analyzer.constants import (RISK_OFF_RETRIM_MAX_SESSIONS, RISK_OFF_RETRIM_SPY_DROP_PCT,
                                      RISK_OFF_TRIM_PCT)

_WED = date(2026, 12, 23)
_THU = date(2026, 12, 24)
_MON28 = date(2026, 12, 28)


def _spy_for(day, close, *, last=None, base=600.0):
    """A fresh SPY frame ending on `last` (default `day`+...): `day` pinned at `base`, last bar `close`."""
    last = last or _TUE
    return _spy(end=last, overrides={day: base, last: close})


# -- the constants ------------------------------------------------------------------------

def test_the_two_constants_are_the_owner_values():
    assert RISK_OFF_RETRIM_SPY_DROP_PCT == 5.0 and RISK_OFF_RETRIM_MAX_SESSIONS == 40


# -- late-log directions (a sale's session is the journal date's ET session) ----------------

def test_a_monday_sale_journaled_tuesday_goes_to_c1_on_tuesday_and_is_held_on_wednesday():
    trades = _log(("AAA", "SELL", 1.0, "2026-12-22T15:00:00+00:00"))        # journaled Tue
    sigs = _sigs(("AAA", "2026-12-21", "RISK_OFF"))                          # the Monday card
    out, held, _ = _pace([_card()], trades_df=trades, signals_df=sigs, today=_TUE,
                         spy_df=_spy_for(_TUE, 590.0))
    assert [c["ticker"] for c in out] == ["AAA"] and held == []              # C1's window, not pace
    out, held, _ = _pace([_card()], trades_df=trades, signals_df=sigs, today=_WED,
                         spy_df=_spy_for(_TUE, 590.0, last=_WED))
    assert out == [] and [h["ticker"] for h in held] == ["AAA"]              # Tue session < Wed


def test_a_tuesday_sale_journaled_monday_is_held_on_tuesday():
    trades = _log(("AAA", "SELL", 1.0, "2026-12-21T15:00:00+00:00"))        # journaled Mon
    out, held, _ = _pace([_card()], trades_df=trades,
                         signals_df=_sigs(("AAA", "2026-12-21", "RISK_OFF")))
    assert out == [] and held[0]["anchor"] == _MON


# -- DST: 04:30Z on Sat 2027-03-13 is Fri 23:30 EST, the day before spring-forward ------------

def test_dst_eve_sale_counts_on_friday_and_is_held_on_monday():
    fri, mon = date(2027, 3, 12), date(2027, 3, 15)
    assert data.is_trading_day(fri) and data.is_trading_day(mon)
    out, held, _ = _pace([_card()], today=mon,
                         trades_df=_log(("AAA", "SELL", 1.0, "2027-03-13T04:30:00+00:00")),
                         signals_df=_sigs(("AAA", fri.isoformat(), "RISK_OFF")),
                         spy_df=_spy(end=mon, overrides={fri: 600.0, mon: 590.0}))
    assert out == [] and held[0]["anchor"] == fri


# -- Monday 12-28 after a Thursday 12-24 sale (Fri 12-25 is the holiday) ----------------------

@pytest.mark.parametrize("row,expect_held", [
    ("2026-12-24", True),     # a row on the sale session
    ("2026-12-23", True),     # a row on the session before it
    ("2026-12-22", False),    # only Tuesday: two sessions before the sale, no anchor
])
def test_monday_after_a_thursday_sale_by_row_date(row, expect_held):
    out, held, _ = _pace([_card()], today=_MON28,
                         trades_df=_log(("AAA", "SELL", 1.0, "2026-12-24T16:00:00+00:00")),
                         signals_df=_sigs(("AAA", row, "RISK_OFF")),
                         spy_df=_spy(end=_MON28, overrides={_THU: 600.0, _MON28: 590.0}))
    assert bool(held) is expect_held
    assert (out == []) is expect_held


# -- pace never holds a name whose only SELL is inside today's window ---------------------------

def test_a_sale_inside_a_weekend_window_is_left_to_c1():
    sat = date(2026, 12, 26)                       # window = Thu 12-24 .. Sat 12-26
    out, held, _ = _pace([_card()], today=sat,
                         trades_df=_log(("AAA", "SELL", 1.0, "2026-12-24T16:00:00+00:00")),
                         signals_df=_sigs(("AAA", "2026-12-24", "RISK_OFF")),
                         spy_df=_spy(end=_THU, overrides={_THU: 590.0}))
    assert [c["ticker"] for c in out] == ["AAA"] and held == []


# -- the trigger rides every paced card; the deepened sentence and the wording -----------------

def test_a_paced_card_carries_the_trigger_and_not_wired_keeps_the_old_one():
    out, _, _ = _pace([_card()], trades_df=_log(("ZZZ", "SELL", 1.0, "2026-12-21T15:00:00+00:00")))
    assert out[0]["trigger"] == rop.trigger_text("AAA")
    assert "5% or more below its close on the day you start selling it" in out[0]["trigger"]
    assert out[0]["trigger"] == (
        "After this trim, the next risk-off trim of AAA comes only when the S&P 500 is 5% or more "
        "below its close on the day you start selling it, or more than 40 sessions after you "
        "finish it, if the de-risk still names AAA.")
    out, _, _ = rop.pace([_card()], trades_df=None, journal_unread=False, signals_df=None,
                         signals_unread=False, spy_df=None, today=_TUE)
    assert out[0]["trigger"] == "generic"


def test_the_held_line_and_the_deepened_sentence_are_the_specified_text():
    _, held, _ = _pace([_card()])
    assert held[0]["level"] == 570.0 and held[0]["anchor_close"] == 600.0
    assert held[0]["free_from"] == rop.first_free_session(_MON)
    assert rop.held_line(held[0]) == (
        "Risk-off de-risk: no further trim on AAA yet: you sold AAA on Mon Dec 21, and the "
        "S&P 500 isn't 5% below that day's close. Hold the rest. Next trim of AAA, if the "
        "de-risk still names it: when SPY, the S&P 500 fund, is at or below 570.00, or from "
        f"{held[0]['free_from']:%a %b} {held[0]['free_from'].day}.")
    out, _, _ = _pace([_card()], spy_df=_spy(overrides={_MON: 600.0, _TUE: 570.0}))
    assert out[0]["why"] == ("Your book is fragile. This is the next risk-off trim of AAA: the "
                             "S&P 500 is 5% or more below its Mon Dec 21 close, the day your "
                             "last risk-off trim of AAA began.")


def test_the_forty_first_session_is_the_first_free_one():
    f = rop.first_free_session(_MON)
    assert data.trading_sessions_between(_MON, f) == RISK_OFF_RETRIM_MAX_SESSIONS + 1
    assert data.trading_sessions_between(_MON, data.previous_trading_day(f)) == 40
    assert rop.first_free_session("junk") is None


def test_the_lookback_reaches_the_row_before_the_oldest_anchor():
    d = _TUE
    for _ in range(RISK_OFF_RETRIM_MAX_SESSIONS + 1):
        d = data.previous_trading_day(d)
    assert (_TUE - d).days <= rop.signals_lookback_days(_TUE) - 1


# -- the four riders ----------------------------------------------------------------------------

def test_rider_a_text_when_the_journal_is_unread():
    out, held, checked = _pace([_card()], trades_df=None, journal_unread=True)
    assert held == [] and checked is False
    assert out[0]["directive"].endswith(
        "If you sold AAA for the risk-off in the last 40 sessions and the S&P 500 isn't 5% below "
        "that day's close, skip this trim (the trade journal couldn't be read to check).")


def test_rider_b_text_when_signals_are_unread():
    out, _, checked = _pace([_card()], signals_df=None, signals_unread=True)
    assert checked is False
    assert out[0]["directive"].endswith(
        "If your Mon Dec 21 sale of AAA was the risk-off trim, skip this trim: the S&P 500 isn't "
        "5% below that day's close (the record of risk-off trims couldn't be read to check).")


def test_rider_c_text_when_spy_is_unread_and_rider_d_when_signals_are_too():
    bad = pd.DataFrame({"Close": [600.0 - i for i in range(230)]})           # undated
    out, held, checked = _pace([_card()], spy_df=bad)
    assert held == [] and checked is True
    assert out[0]["directive"].endswith(
        "If the S&P 500 isn't 5% below its Mon Dec 21 close, skip this trim: that day you sold "
        "AAA on a risk-off trim (the S&P 500's closes since then couldn't be read to check).")
    out, _, _ = _pace([_card()], spy_df=bad, signals_df=None, signals_unread=True)
    assert out[0]["directive"].endswith(
        "If your Mon Dec 21 sale of AAA was the risk-off trim and the S&P 500 isn't 5% below that "
        "day's close, skip this trim (the record of risk-off trims and the S&P 500's closes since "
        "then couldn't be read to check).")


def test_a_stale_spy_frame_and_a_missing_anchor_bar_read_as_spy_unread():
    stale = _spy(end=date(2026, 12, 17), overrides={date(2026, 12, 17): 590.0})
    out, held, _ = _pace([_card()], spy_df=stale)
    assert held == [] and "closes since then couldn't be read" in out[0]["directive"]
    no_bar = _spy(overrides={_TUE: 590.0})                                    # Monday 600 not pinned
    assert rop.spy_read(no_bar, _TUE)["by_session"][_MON] != 600.0
    sparse = no_bar.drop(no_bar.index[-2])                                    # no Monday bar at all
    out, held, _ = _pace([_card()], spy_df=sparse)
    assert held == [] and "closes since then couldn't be read" in out[0]["directive"]


def test_unread_signals_with_a_deepened_spy_keep_the_card_without_the_sentence_or_a_rider():
    out, held, _ = _pace([_card()], signals_df=None, signals_unread=True,
                         spy_df=_spy(overrides={_MON: 600.0, _TUE: 560.0}))
    assert held == [] and "next risk-off trim" not in out[0]["why"]
    assert out[0]["directive"] == "Trim 1 share of AAA."


def test_unread_signals_with_no_sale_in_the_cap_leave_the_card_alone():
    out, held, _ = _pace([_card()], signals_df=None, signals_unread=True,
                         trades_df=_log(("AAA", "BUY", 1.0, "2026-12-21T15:00:00+00:00")))
    assert held == [] and out[0]["directive"] == "Trim 1 share of AAA."


# -- Q-B / not-wired / no-backfill ----------------------------------------------------------------

def test_a_buy_before_the_sale_is_ignored_and_a_same_day_net_buy_voids_it():
    # RiskOffRepeats carry-the-rest: the replay nets each session (sell - buy), so a BUY on the
    # sale's own session that is bigger than the sale is a net buy: it voids, a fresh card.
    before = _log(("AAA", "SELL", 1.0, "2026-12-21T15:00:00+00:00"),
                  ("AAA", "BUY", 2.0, "2026-12-18T14:00:00+00:00"))
    out, held, _ = _pace([_card()], trades_df=before)
    assert out == [] and [h["ticker"] for h in held] == ["AAA"]
    same_day = _log(("AAA", "SELL", 1.0, "2026-12-21T15:00:00+00:00"),
                    ("AAA", "BUY", 2.0, "2026-12-21T14:00:00+00:00"))
    out, held, _ = _pace([_card()], trades_df=same_day)
    assert held == [] and [c["ticker"] for c in out] == ["AAA"]
    assert rop.risk_off_session.CARRY_KEY not in out[0]


def test_a_held_name_is_dropped_and_the_next_card_keeps_its_place_with_no_backfill():
    out, held, checked = _pace([_card("AAA"), _card("BBB"), _card("CCC")])
    assert [c["ticker"] for c in out] == ["BBB", "CCC"] and checked is True
    assert [h["ticker"] for h in held] == ["AAA"]


def test_pace_checked_flag():
    assert _pace([_card()])[2] is True
    assert _pace([_card()], signals_df=None, signals_unread=True)[2] is False
    assert _pace([_card()], trades_df=None, journal_unread=True)[2] is False
    assert _pace([_card()], signals_df=pd.DataFrame({"y": [1]}))[2] is False   # no columns
    assert rop.pace([_card()], trades_df=None, journal_unread=False, signals_df=None,
                    signals_unread=False, spy_df=None, today=_TUE)[2] is False


def test_pace_never_raises_on_a_non_list_or_bad_today():
    assert rop.pace(None, trades_df=None, journal_unread=False, signals_df=None,
                    signals_unread=False, spy_df=None, today=_TUE) == ([], [], False)
    cards = [_card()]
    out, held, _ = rop.pace(cards, trades_df=_OKTA_SOLD_MON, journal_unread=False,
                            signals_df=_OKTA_ROW_MON, signals_unread=False,
                            spy_df=_spy(), today="not a date")
    assert held == [] and [c["ticker"] for c in out] == ["AAA"]


# -- the pure readers ------------------------------------------------------------------------------

def test_trade_flows_states_and_session_mapping():
    assert rop.trade_flows(None, _TUE) is None
    assert rop.trade_flows("junk", _TUE) is None
    assert rop.trade_flows(pd.DataFrame(), _TUE) == ({}, set())
    assert rop.trade_flows(pd.DataFrame({"x": [1]}), _TUE) is None
    got, bad = rop.trade_flows(_log(("aaa", "sell", 1.0, "2026-12-19T15:00:00+00:00"),
                                    ("AAA", "BUY", 1.0, "2026-12-22T15:00:00+00:00")), _TUE)
    assert got == {"AAA": {date(2026, 12, 18): {"sold": 1.0, "bought": 0.0},     # Saturday -> Friday
                           _TUE: {"sold": 0.0, "bought": 1.0}}} and bad == set()
    got, bad = rop.trade_flows(_log(("AAA", "SELL", 1.0, "not a time")), _TUE)
    assert got == {} and bad == {"AAA"}                          # the row is skipped, its name is bad
    got, bad = rop.trade_flows(_log(("AAA", "SPLIT", 1.0, "not a time"),
                                    (None, "SELL", 1.0, "not a time")), _TUE)
    assert got == {} and bad == set()                            # an action nobody asked about / no ticker


def test_trade_flows_counts_unknown_and_net_of_precedence():
    got, _ = rop.trade_flows(_log(("AAA", "SELL", float("nan"), "2026-12-21T15:00:00+00:00"),
                                  ("AAA", "SELL", 2.0, "2026-12-21T16:00:00+00:00"),
                                  ("BBB", "BUY", 0.0, "2026-12-21T15:00:00+00:00"),
                                  ("CCC", "SELL", 3.0, "2026-12-21T15:00:00+00:00"),
                                  ("CCC", "BUY", 1.0, "2026-12-21T16:00:00+00:00")), _TUE)
    assert got["AAA"][_MON]["sold"] is rop.UNKNOWN                 # one unknown SELL spoils the cell
    assert rop.net_of(got["AAA"][_MON]) == rop.SOLD_UNKNOWN
    assert got["BBB"][_MON]["bought"] is rop.UNKNOWN               # a zero count is unknown
    assert rop.net_of(got["BBB"][_MON]) == rop.BUY_UNKNOWN
    assert rop.net_of(got["CCC"][_MON]) == 2.0
    assert rop.net_of({"sold": rop.UNKNOWN, "bought": rop.UNKNOWN}) == rop.BUY_UNKNOWN   # BUY wins
    assert rop.net_of({"sold": 1.0, "bought": 3.0}) == -2.0


def test_trade_flows_window_starts_two_max_sessions_back():
    first = rop.window_start(_TUE)
    assert data.trading_sessions_between(first, _TUE) == 2 * RISK_OFF_RETRIM_MAX_SESSIONS
    old = data.previous_trading_day(first)
    got, _ = rop.trade_flows(_log(("AAA", "SELL", 1.0, f"{old.isoformat()}T15:00:00+00:00"),
                                  ("AAA", "SELL", 1.0, f"{first.isoformat()}T15:00:00+00:00")), _TUE)
    assert list(got["AAA"]) == [first]                             # a sale older than 2 x MAX is ignored


def test_signal_sessions_states():
    assert rop.signal_sessions(None) is None
    assert rop.signal_sessions(pd.DataFrame()) == {}
    assert rop.signal_sessions(pd.DataFrame({"y": [1]})) is None
    got = rop.signal_sessions(_sigs(("AAA", "2026-12-21", "RISK_OFF"), ("AAA", "2026-12-18", "TRIM"),
                                    ("BBB", "oops", "RISK_OFF")))
    assert got == {"AAA": {date(2026, 12, 21)}}


def test_retrim_level_exact_form():
    assert rop.retrim_level(600.0, 5.0) == 570.0


# -- pace_memo_term -------------------------------------------------------------------------------

def test_the_memo_term_changes_when_a_held_name_turns_deepened_and_not_on_raw_closes():
    held_t = rop.pace_memo_term(_OKTA_SOLD_MON, _OKTA_ROW_MON, _spy(overrides={_MON: 600.0, _TUE: 590.0}), _TUE)
    again = rop.pace_memo_term(_OKTA_SOLD_MON, _OKTA_ROW_MON, _spy(overrides={_MON: 600.0, _TUE: 585.5}), _TUE)
    deep = rop.pace_memo_term(_OKTA_SOLD_MON, _OKTA_ROW_MON, _spy(overrides={_MON: 600.0, _TUE: 570.0}), _TUE)
    assert held_t == again and deep != held_t
    assert dict(held_t)["spy"] == (("AAA", "2026-12-21", False),)
    assert dict(deep)["spy"] == (("AAA", "2026-12-21", True),)
    assert dict(held_t)["flows"] == (("AAA", "2026-12-21", 1.0, 0.0),)
    assert dict(held_t)["rows"] == (("AAA", "2026-12-21"),)


def test_the_memo_term_sentinels_and_spy_unread_and_voided_and_empty():
    spy = _spy(overrides={_MON: 600.0, _TUE: 590.0})
    assert rop.pace_memo_term(_OKTA_SOLD_MON, None, spy, _TUE) == ("signals-unread",)
    assert rop.pace_memo_term(None, _OKTA_ROW_MON, spy, _TUE) == ("journal-unread",)
    assert rop.pace_memo_term(_OKTA_SOLD_MON, pd.DataFrame({"y": [1]}), spy, _TUE) == ("signals-unread",)
    assert dict(rop.pace_memo_term(_OKTA_SOLD_MON, _OKTA_ROW_MON, None, _TUE))["spy"] == (
        ("AAA", "2026-12-21", None),)                                 # spy unread: None per sale
    empty = rop.pace_memo_term(pd.DataFrame(), _OKTA_ROW_MON, spy, _TUE)
    assert dict(empty) == {"flows": (), "rows": (), "spy": (), "bad": (), "splits": ()}
    # a later BUY changes the flows, so the memo re-decides
    bought = _log(("AAA", "SELL", 1.0, "2026-12-18T16:00:00+00:00"),
                  ("AAA", "BUY", 1.0, "2026-12-21T16:00:00+00:00"))
    assert dict(rop.pace_memo_term(bought, _sigs(("AAA", "2026-12-18", "RISK_OFF")), spy, _TUE)
                )["flows"] == (("AAA", "2026-12-18", 1.0, 0.0), ("AAA", "2026-12-21", 0.0, 1.0))


def test_the_memo_term_never_raises():
    with patch.object(rop, "trade_flows", side_effect=RuntimeError("boom")):
        assert rop.pace_memo_term(_OKTA_SOLD_MON, _OKTA_ROW_MON, _spy(), _TUE) == ("err",)
    assert isinstance(rop.pace_memo_term("junk", "junk", "junk", "junk"), tuple)
    hash(rop.pace_memo_term(_OKTA_SOLD_MON, _OKTA_ROW_MON, _spy(), _TUE))


# -- hold items, combined text, the add pause --------------------------------------------------------

def test_held_hold_items_are_hold_entries_every_add_gate_already_reads():
    _, held, _ = _pace([_card()])
    items = rop.held_hold_items(held)
    assert len(items) == 1 and ros.is_hold_item(items[0])
    assert items[0]["action"] == "TRIM — Risk-Off (rest held)"
    assert items[0]["directive"] == rop.held_line(held[0]) == ros.done_directive(items[0])
    merged = ros.merge_reduce_calls({"BBB": {"ticker": "BBB", "kind": "stop_breach"}}, items)
    assert set(merged) == {"BBB", "AAA"}
    assert rop.held_hold_items(None) == [] and rop.held_hold_items(["junk", {}]) == []


def test_split_calls_puts_held_entries_in_done():
    _, held, _ = _pace([_card()])
    calls = ros.merge_reduce_calls({"BBB": {"ticker": "BBB", "kind": "stop_breach"}},
                                   rop.held_hold_items(held))
    active, done = ros.split_calls(calls)
    assert list(active) == ["BBB"] and list(done) == ["AAA"]
    assert ros.split_names(["AAA", "BBB"], calls) == (["BBB"], ["AAA"])


def test_combined_and_held_text():
    assert rop.combined_text(None, None) is None
    assert rop.combined_text("a", None) == "a" and rop.combined_text(None, "b") == "b"
    assert rop.combined_text("a", "b") == "a b"
    assert rop.held_text([]) is None and rop.held_text(None) is None
    _, held, _ = _pace([_card("AAA"), _card("BBB")],
                       trades_df=_log(("AAA", "SELL", 1.0, "2026-12-21T15:00:00+00:00"),
                                      ("BBB", "SELL", 1.0, "2026-12-21T15:00:00+00:00")),
                       signals_df=_sigs(("AAA", "2026-12-21", "RISK_OFF"),
                                        ("BBB", "2026-12-21", "RISK_OFF")))
    txt = rop.held_text(held)
    assert "no further trim on AAA yet" in txt and "no further trim on BBB yet" in txt
    assert "$" not in txt and "**" not in txt


def test_add_pause_text_is_one_text_on_any_day():
    want = "No add on AAA, BBB today: the trim is done and the rest is held."
    assert ros.add_pause_text(["AAA", "BBB"]) == want
    assert ros.add_pause_text(["AAA", "BBB"], _TUE) == want
    assert ros.add_pause_text(["AAA", "BBB"], date(2026, 12, 26)) == want


# -- add_blocking_cards(held=) --------------------------------------------------------------------

def test_add_blocking_cards_held_label_and_precedence():
    assert dbk.RISK_OFF_HOLD_LABEL == "Act Today · risk-off hold"
    assert dbk.add_blocking_cards(None, None, held={"aaa", "BBB"}) == {
        "AAA": dbk.RISK_OFF_HOLD_LABEL, "BBB": dbk.RISK_OFF_HOLD_LABEL}
    card = {"ticker": "AAA", "kind": "stop_breach", "action": "x"}
    out = dbk.add_blocking_cards([card], None, {"BBB"}, held=["AAA", "BBB", "CCC"])
    assert out["AAA"] != dbk.RISK_OFF_HOLD_LABEL          # a real card wins
    assert out["BBB"] == "sold today"                      # a sale today is the more specific one
    assert out["CCC"] == dbk.RISK_OFF_HOLD_LABEL
    assert dbk.add_blocking_cards([card], None) == dbk.add_blocking_cards([card], None, held=None)
    assert dbk.add_blocking_cards(None, None, held=()) == {}


def _grow(**kw):
    from stock_analyzer.constants import ADD_WINNER_MIN_GAP_PCT, COMPOSITE_BUY
    from tests.conftest import make_port_df_with_book as make_port_df   # RiskAdvisorElevatedVsRoom: G-16 reads the raw share of the frame
    rows = [{"ticker": "HELDX", "weight": 5.0, "sector": "SecA", "score": COMPOSITE_BUY + 15,
             "signal": "Strong Buy", "gap_to_stop": ADD_WINNER_MIN_GAP_PCT + 2, "price": 100.0}]
    ctx = {"tone": "bull", "sp500_pct": 0.8, "nasdaq_pct": 0.9, "leading_sectors": []}

    class _FixedDT(datetime):
        @classmethod
        def now(cls, tz=None):
            naive = datetime(2026, 10, 15, 7, 0)
            return tz.localize(naive) if tz is not None else naive
    with patch.object(db, "_dt", _FixedDT):
        return db._grow_today(make_port_df(rows), None, [], {}, date(2026, 10, 15), 100_000.0, ctx,
                              composites={}, **kw)


def test_a_held_name_is_add_paused_with_a_card_row_that_reads_act_today():
    base = _grow()
    assert [a["ticker"] for a in base["add_positions"]] == ["HELDX"]            # the control
    held = _grow(risk_off_held={"HELDX"})
    assert held["add_positions"] == []
    row = next(r for r in held["card_blocked_adds"] if r["ticker"] == "HELDX")
    assert row["where"] == "Act Today" and row["card_label"] == dbk.RISK_OFF_HOLD_LABEL


def test_a_held_name_is_not_added_to_the_sold_today_set():
    # The Brief passes held names as their own set, never through `sold_today`.
    held = _grow(risk_off_held={"HELDX"})
    assert all(r["where"] != "sold" for r in held["card_blocked_adds"])


# -- the Brief: wiring, unread modes, the not-wired identity ----------------------------------------

def test_the_brief_pace_merges_the_held_hold_item_beside_c1s():
    trades = _log(("AAA", "SELL", 1.0, "2026-12-21T15:00:00+00:00"),
                  ("BBB", "SELL", 1.0, "2026-12-22T15:00:00+00:00"))
    res = _brief(_tiny_port({"AAA": 5.0, "BBB": 5.0}), trades_df=trades,
                 risk_off_signals=_OKTA_ROW_MON, risk_off_signals_unread=False)
    kinds = {h["ticker"]: h["action"] for h in res["risk_off_hold_items"]}
    assert kinds.get("AAA") == "TRIM — Risk-Off (rest held)"
    assert res["risk_off_held_tickers"] == ["AAA"]
    assert "no further trim on AAA yet" in res["risk_off_done"]


def test_an_unread_signals_brief_keeps_the_card_with_rider_b_and_lists_no_held_names():
    res = _brief(_tiny_port({"AAA": 5.0}), trades_df=_OKTA_SOLD_MON,
                 risk_off_signals=None, risk_off_signals_unread=True)
    aaa = next(c for c in _ro(res) if c["ticker"] == "AAA")
    assert "the record of risk-off trims couldn't be read to check" in aaa["directive"]
    assert res["risk_off_held_tickers"] is None


def test_an_unread_journal_brief_keeps_the_card_with_rider_a():
    res = _brief(_tiny_port({"AAA": 5.0}), trades_df=None, trades_unread=True,
                 risk_off_signals=_OKTA_ROW_MON, risk_off_signals_unread=False)
    aaa = next(c for c in _ro(res) if c["ticker"] == "AAA")
    assert "(the trade journal couldn't be read to check)" in aaa["directive"]
    assert res["risk_off_held_tickers"] is None


def test_not_wired_output_equals_the_c1_output_apart_from_the_new_key():
    port = _tiny_port({"AAA": 5.0})
    a = _brief(port, trades_df=_OKTA_SOLD_MON)
    b = _brief(port, trades_df=_OKTA_SOLD_MON, risk_off_signals=None, risk_off_signals_unread=False)
    assert a == b
    for k in ("risk_off_done", "risk_off_hold_items", "risk_off_done_tickers"):
        assert a[k] == b[k]
    assert a["risk_off_held_tickers"] is None


def test_a_pace_failure_keeps_every_card():
    with patch.object(rop, "pace", side_effect=RuntimeError("boom")):
        res = _brief(_tiny_port({"AAA": 5.0}), trades_df=_OKTA_SOLD_MON,
                     risk_off_signals=_OKTA_ROW_MON, risk_off_signals_unread=False)
    assert [c["ticker"] for c in _ro(res)] == ["AAA", "BBB", "CCC"]
    assert res["risk_off_held_tickers"] is None


def test_a_held_only_brief_points_risk_analysis_at_the_held_line():
    port = _tiny_port({"AAA": 5.0})
    res = _brief(port, trades_df=_OKTA_SOLD_MON, risk_off_signals=_OKTA_ROW_MON,
                 risk_off_signals_unread=False)
    only = {**res, "act_today": [c for c in res["act_today"] if c.get("kind") != "risk_off_derisk"]}
    lvl, txt = ros.posture_pointer(only)
    assert lvl == "info" and txt == res["risk_off_done"]
    assert "no further trim on AAA yet" in txt


# -- the engine: wiring, unread, not wired -----------------------------------------------------------

def _engine_alerts(res):
    return [a["ticker"] for a in res["alerts"] if a["kind"] == "risk_off_derisk"]


def test_the_engine_ctx_without_the_signals_key_is_not_wired():
    ctx = {"ok": True, "errors": [], "port_df": _tiny_port({"AAA": 5.0}).copy(), "held_data": _held(),
           "fragility": {"severity": "fragile"}, "spy_6mo": None,
           "spy_1y": _spy(overrides={_MON: 600.0, _TUE: 590.0}), "vix": 14.0,
           "trades_df": _OKTA_SOLD_MON, "trades_read": True}
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.headless_alert_engine.deterioration_signals", return_value=[]):
        res = hae.compute_protective_alerts(_TUE)
    assert _engine_alerts(res) == ["AAA", "BBB", "CCC"] and res["risk_off_held_tickers"] is None


def test_the_engine_unread_signals_keep_the_card_with_rider_b():
    res = _engine(_tiny_port({"AAA": 5.0}), _OKTA_SOLD_MON, None, signals_read=False)
    aaa = next(a for a in res["alerts"] if a["kind"] == "risk_off_derisk" and a["ticker"] == "AAA")
    assert "the record of risk-off trims couldn't be read to check" in aaa["directive"]
    assert aaa["trigger"] == rop.trigger_text("AAA")
    assert res["risk_off_held_tickers"] is None


def test_the_engine_held_name_is_not_in_the_signals_rows_and_others_are():
    res = _engine(_tiny_port({"AAA": 5.0}), _OKTA_SOLD_MON, _OKTA_ROW_MON)
    assert [s["ticker"] for s in res["risk_off_signals"]] == ["BBB", "CCC"]


def test_build_context_reads_the_signals_once_and_flags_unread():
    src = Path(hae.__file__).read_text(encoding="utf-8")
    assert "risk_off_signals_read" in src and "load_exit_signals_or_none" in src


# -- the cron footer ---------------------------------------------------------------------------------

def test_the_held_line_rides_the_footer_but_is_no_failure_and_no_send_reason(monkeypatch):
    from tests.test_sell_check_3c_c5 import _BREACH, _payload, _run_pm
    _, held, _ = _pace([_card()])
    line = rop.held_text(held)
    rc, sent, _saved, renders, notified = _run_pm(
        monkeypatch, _payload(alerts=[_BREACH], risk_off_done=line, risk_off_held_tickers=["AAA"]))
    assert rc == 0 and len(sent) == 1 and notified == []
    assert "🛡️ " + line in renders[0][1]["footer_lines"]
    rc, sent, _saved, renders, notified = _run_pm(
        monkeypatch, _payload(risk_off_done=line, risk_off_held_tickers=["AAA"]))
    assert rc == 0 and sent == [] and renders == [] and notified == []


def test_the_cron_log_label_is_the_neutral_one():
    src = (Path(__file__).resolve().parents[1] / "cron_runner.py").read_text(encoding="utf-8")
    assert '"RISK-OFF NO FURTHER TRIM: "' in src and "(sold today)" not in src.split(
        "RISK-OFF NO FURTHER TRIM")[1][:40]


# -- forward_sim invariant: every Fragility Scan scenario is deeper than the re-trim level ---------------

def test_every_stress_scenario_moves_spy_at_least_the_retrim_drop():
    from stock_analyzer.stress_test import SCENARIOS
    for sc in SCENARIOS:
        assert sc["spy_move"] <= -RISK_OFF_RETRIM_SPY_DROP_PCT, sc["id"]


# -- gate-file membership is added by the lead with the _GATE_FILES entry; here only the module ----------

def test_module_is_pure_no_streamlit():
    src = Path(rop.__file__).read_text(encoding="utf-8")
    assert "import streamlit" not in src and "date.today" not in src and "utcnow" not in src


# ======================================================================================
# Review-fix additions (Opus FIX-FIRST): riders survive settle, per-ticker unreadable rows,
# weekend-dated rows, the lookback, one voice per name
# ======================================================================================

_SAT = date(2026, 12, 26)
_STALE_SPY = _spy(end=date(2026, 12, 17), overrides={date(2026, 12, 17): 590.0})
_TWO_SALES = _log(("AAA", "SELL", 1.0, "2026-12-21T15:00:00+00:00"),     # Monday: the anchor
                  ("AAA", "SELL", 1.0, "2026-12-22T15:00:00+00:00"))     # today: C1's window
_UNPARSEABLE_AAA = _log(("AAA", "SELL", 1.0, "2026-12-21T15:00:00+00:00"),
                        ("AAA", "SELL", 1.0, "not a time"),
                        ("AAA", "SELL", 1.0, "2026-12-22T15:00:00+00:00"))


def _brief_with(port, spy=None, **kw):
    return db.build_daily_briefing(
        port, [], [], [], [], _held(), None, 10000.0, _TUE,
        fragility={"severity": "fragile"},
        spy_trend_df=_spy(overrides={_MON: 600.0, _TUE: 590.0}) if spy is None else spy,
        vix_level=14.0, now_et=_TUE_EVENING, **kw)


def _aaa(res):
    return next(c for c in _ro(res) if c["ticker"] == "AAA")


def _engine_with(port, trades_df, signals_df, spy, signals_read=True):
    ctx = {"ok": True, "errors": [], "port_df": port.copy(), "held_data": _held(),
           "fragility": {"severity": "fragile"}, "spy_6mo": None, "spy_1y": spy, "vix": 14.0,
           "trades_df": trades_df, "trades_read": True,
           "risk_off_signals": signals_df, "risk_off_signals_read": signals_read}
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.headless_alert_engine.deterioration_signals", return_value=[]):
        return hae.compute_protective_alerts(_TUE)


def _aaa_alert(res):
    return next(a for a in res["alerts"] if a["kind"] == "risk_off_derisk" and a["ticker"] == "AAA")


# -- 1. a pace rider survives C1's remainder clause ----------------------------------------------

def test_keep_riders_unit():
    rider = "If X, skip."
    card = {"ticker": "AAA", "directive": "Trim 1 more share of AAA.", rop.RIDER_KEY: rider}
    out = rop.keep_riders([card, {"ticker": "BBB", "directive": "d"}, "junk", None])
    assert out[0]["directive"] == f"Trim 1 more share of AAA. {rider}"
    assert out[1] == {"ticker": "BBB", "directive": "d"} and out[2:] == ["junk", None]
    assert card["directive"] == "Trim 1 more share of AAA."                # input untouched
    again = rop.keep_riders(out)
    assert again[0]["directive"] == out[0]["directive"]                     # idempotent
    assert rop.keep_riders(None) == [] and rop.keep_riders("x") == []


# Mon sold 1 + today sold 1 of a 10-share position: Monday's trim is 3 shares (12 x 25%) and still
# OPEN, so a name with unread signals gets rider B' (the open one). A covered Monday (3 sold) is
# what rider C / B need.
_MON3_TUE1 = _log(("AAA", "SELL", 3.0, "2026-12-21T15:00:00+00:00"),
                  ("AAA", "SELL", 1.0, "2026-12-22T15:00:00+00:00"))


def test_the_brief_remainder_keeps_rider_b_prime_when_signals_are_unread_and_the_trim_is_open():
    res = _brief_with(_tiny_port({"AAA": 10.0}), trades_df=_TWO_SALES,
                      risk_off_signals=None, risk_off_signals_unread=True)
    c = _aaa(res)
    assert c["directive"].startswith("Trim 1 more share of AAA")
    assert c["directive"].endswith(rop._rider_b_prime("AAA", _MON, 3, 1.0, RISK_OFF_TRIM_PCT))
    assert c[rop.RIDER_KEY] == rop._rider_b_prime("AAA", _MON, 3, 1.0, RISK_OFF_TRIM_PCT)


def test_the_brief_remainder_keeps_rider_b_when_signals_are_unread_and_the_trim_is_covered():
    res = _brief_with(_tiny_port({"AAA": 10.0}), trades_df=_MON3_TUE1,
                      risk_off_signals=None, risk_off_signals_unread=True)
    c = _aaa(res)
    assert c["directive"].startswith("Trim 1 more share of AAA")
    assert c["directive"].endswith(rop._rider_b("AAA", _MON, 5.0))


def test_the_brief_remainder_keeps_rider_c_when_spy_is_stale():
    res = _brief_with(_tiny_port({"AAA": 10.0}), spy=_STALE_SPY, trades_df=_MON3_TUE1,
                      risk_off_signals=_OKTA_ROW_MON, risk_off_signals_unread=False)
    c = _aaa(res)
    assert c["directive"].startswith("Trim 1 more share of AAA")
    assert c["directive"].endswith(rop._rider_c("AAA", _MON, 5.0))


def test_the_brief_remainder_keeps_rider_a_for_an_unparseable_journal_row():
    res = _brief_with(_tiny_port({"AAA": 10.0}), trades_df=_UNPARSEABLE_AAA,
                      risk_off_signals=_OKTA_ROW_MON, risk_off_signals_unread=False)
    c = _aaa(res)
    assert c["directive"].startswith("Trim 1 more share of AAA")
    assert c["directive"].endswith(rop._rider_a("AAA", 5.0, 40))


def test_the_engine_remainder_keeps_rider_b_c_and_a():
    port = _tiny_port({"AAA": 10.0})
    spy = _spy(overrides={_MON: 600.0, _TUE: 590.0})
    bp = _aaa_alert(_engine_with(port, _TWO_SALES, None, spy, signals_read=False))
    assert bp["directive"].startswith("Trim 1 more share of AAA")
    assert bp["directive"].endswith(rop._rider_b_prime("AAA", _MON, 3, 1.0, RISK_OFF_TRIM_PCT))
    b = _aaa_alert(_engine_with(port, _MON3_TUE1, None, spy, signals_read=False))
    assert b["directive"].endswith(rop._rider_b("AAA", _MON, 5.0))
    c = _aaa_alert(_engine_with(port, _MON3_TUE1, _OKTA_ROW_MON, _STALE_SPY))
    assert c["directive"].endswith(rop._rider_c("AAA", _MON, 5.0))
    a = _aaa_alert(_engine_with(port, _UNPARSEABLE_AAA, _OKTA_ROW_MON, spy))
    assert a["directive"].startswith("Trim 1 more share of AAA")
    assert a["directive"].endswith(rop._rider_a("AAA", 5.0, 40))


def test_a_remainder_with_no_pace_rider_is_unchanged_by_keep_riders():
    res = _brief_with(_tiny_port({"AAA": 10.0}), trades_df=_log(
        ("AAA", "SELL", 1.0, "2026-12-22T15:00:00+00:00")),
        risk_off_signals=_OKTA_ROW_MON, risk_off_signals_unread=False)
    c = _aaa(res)
    assert c["directive"] == ros.remainder_clause("AAA", 1, 1.0)
    assert rop.RIDER_KEY not in c


# -- 5. one bad legacy row only makes that name unreadable ------------------------------------------

def test_an_undatable_row_makes_only_that_name_unreadable():
    trades = _log(("AAA", "SELL", 1.0, "not a time"),
                  ("BBB", "SELL", 1.0, "2026-12-21T15:00:00+00:00"))
    sigs = _sigs(("AAA", "2026-12-21", "RISK_OFF"), ("BBB", "2026-12-21", "RISK_OFF"))
    out, held, checked = _pace([_card("AAA"), _card("BBB")], trades_df=trades, signals_df=sigs)
    assert [c["ticker"] for c in out] == ["AAA"] and [h["ticker"] for h in held] == ["BBB"]
    assert checked is True
    assert out[0]["directive"].endswith(rop._rider_a("AAA", 5.0, 40))


def test_a_brief_with_one_bad_row_keeps_the_held_list_a_list():
    trades = _log(("AAA", "SELL", 1.0, "not a time"),
                  ("BBB", "SELL", 1.0, "2026-12-21T15:00:00+00:00"))
    sigs = _sigs(("AAA", "2026-12-21", "RISK_OFF"), ("BBB", "2026-12-21", "RISK_OFF"))
    res = _brief_with(_tiny_port({"AAA": 5.0, "BBB": 5.0}), trades_df=trades,
                      risk_off_signals=sigs, risk_off_signals_unread=False)
    assert res["risk_off_held_tickers"] == ["BBB"]
    assert "(the trade journal couldn't be read to check)" in _aaa(res)["directive"]


def test_the_memo_term_names_an_unreadable_name_and_keeps_the_rest():
    trades = _log(("AAA", "SELL", 1.0, "not a time"),
                  ("BBB", "SELL", 1.0, "2026-12-21T15:00:00+00:00"))
    sigs = _sigs(("BBB", "2026-12-21", "RISK_OFF"))
    t = rop.pace_memo_term(trades, sigs, _spy(overrides={_MON: 600.0, _TUE: 590.0}), _TUE)
    assert dict(t)["bad"] == ("AAA",)
    assert dict(t)["flows"] == (("BBB", "2026-12-21", 1.0, 0.0),)
    assert dict(t)["spy"] == (("BBB", "2026-12-21", False),)


# -- 6. a weekend-dated signal row counts on the session before it -------------------------------------

def test_a_saturday_dated_row_and_a_saturday_dated_sale_hold_on_tuesday():
    fri = date(2026, 12, 18)
    assert rop.signal_sessions(_sigs(("AAA", "2026-12-19", "RISK_OFF"))) == {"AAA": {fri}}
    out, held, _ = _pace([_card()], trades_df=_log(("AAA", "SELL", 1.0, "2026-12-19T15:00:00+00:00")),
                         signals_df=_sigs(("AAA", "2026-12-19", "RISK_OFF")),
                         spy_df=_spy(overrides={fri: 600.0, _TUE: 590.0}))
    assert out == [] and held[0]["anchor"] == fri


def test_a_saturday_row_matches_a_friday_sale_and_a_thursday_sale_through_the_session_before():
    fri, thu = date(2026, 12, 18), date(2026, 12, 17)
    for sale_day in (fri, thu):
        out, held, _ = _pace(
            [_card()], trades_df=_log(("AAA", "SELL", 1.0, f"{sale_day.isoformat()}T16:00:00+00:00")),
            signals_df=_sigs(("AAA", "2026-12-19", "RISK_OFF")),
            spy_df=_spy(overrides={sale_day: 600.0, _TUE: 590.0}))
        assert (out == []) is (sale_day == fri), sale_day       # Thu is two sessions before Fri's row


# -- 7. the lookback counts from the sale window's start ---------------------------------------------------

def test_the_lookback_on_a_saturday_still_reaches_the_row_before_the_oldest_anchor():
    first = ros.sale_window(_SAT)[0]
    assert first == date(2026, 12, 24)                         # Fri 12-25 is a holiday
    days = rop.signals_lookback_days(_SAT)
    d, oldest = _SAT, None
    for _ in range(120):
        d -= timedelta(days=1)
        if data.is_trading_day(d) and data.trading_sessions_between(d, _SAT) <= 40:
            oldest = d
    assert oldest is not None
    # reached WITHOUT the slack: counting from `today` (not the window start) falls a day short here
    assert (_SAT - data.previous_trading_day(oldest)).days <= days - rop._DATE_SLACK_DAYS
    assert rop.signals_lookback_days(_TUE) > 40


# -- 10. the percentage prints as a plain number -----------------------------------------------------------

def test_the_drop_pct_prints_without_a_trailing_zero():
    assert rop._pct_txt(5.0) == "5" and rop._pct_txt(2.5) == "2.5"
    _, held, _ = _pace([_card()])
    assert "isn't 5% below" in rop.held_line(held[0]) and "isn't 2.5% below" in rop.held_line(
        held[0], 2.5)


# -- 3. the Grow drop-off wording for a C2 hold entry --------------------------------------------------------

def test_grow_dropoff_words_a_held_name_as_done_and_held():
    from stock_analyzer import grow_dropoff
    _, held, _ = _pace([_card()])
    calls = ros.merge_reduce_calls({}, rop.held_hold_items(held))
    surfaced = [{"ticker": "AAA", "first_seen_at": "2026-12-22T14:00:00+00:00",
                 "composite_at_surface": 80.0}]
    out = {d["ticker"]: d for d in grow_dropoff.derive_dropoffs(surfaced, set(), {}, calls, set())}
    assert out["AAA"]["reason_code"] == "reduce_call"
    assert out["AAA"]["reason_text"] == ("the trim on AAA is done and the rest is held, "
                                         "so there is no add today")


# -- 11. one voice per name -------------------------------------------------------------------------------------

_DET_TRIM = {"kind": "deterioration_trim", "ticker": "AAA", "trim_shares": 3}


def test_names_with_other_sale_uses_the_sell_canon():
    watch = {"ticker": "CCC", "action": {"type": "WATCH"}}
    got = rop.names_with_other_sale([_DET_TRIM, {"kind": "critical_news", "ticker": "DDD"}], [watch],
                                    ["aaa", "BBB", "CCC", "DDD", "EEE", None])
    assert got == frozenset({"AAA"})
    assert rop.names_with_other_sale(None, None, ["AAA"]) == frozenset()
    assert rop.names_with_other_sale("junk", 5, ["AAA"]) == frozenset()
    assert rop.names_with_other_sale([{"kind": "stop_breach", "ticker": "BBB"}], [], ["BBB"]) == {"BBB"}


def test_settle_lines_with_no_other_sale_is_exactly_the_plain_result():
    _, held, _ = _pace([_card()])
    done = [{"ticker": "BBB", "sold": 1.0}]
    text, items = rop.settle_lines(done, held, frozenset())
    assert text == rop.combined_text(ros.done_text(done), rop.held_text(held))
    assert items == ros.hold_items(done) + rop.held_hold_items(held)
    assert rop.settle_lines(None, None, None) == (None, [])


def test_settle_lines_swaps_hold_the_rest_only_for_the_affected_name():
    trades = _log(("AAA", "SELL", 1.0, "2026-12-21T15:00:00+00:00"),
                  ("BBB", "SELL", 1.0, "2026-12-21T15:00:00+00:00"))
    sigs = _sigs(("AAA", "2026-12-21", "RISK_OFF"), ("BBB", "2026-12-21", "RISK_OFF"))
    _, held, _ = _pace([_card("AAA"), _card("BBB")], trades_df=trades, signals_df=sigs)
    text, items = rop.settle_lines([], held, {"AAA"})
    assert "The other sale of AAA on today's Brief stands." in text
    assert text.count("Hold the rest.") == 1                      # BBB keeps its own
    assert "Next trim of AAA, if the de-risk still names it" in text
    by = {i["ticker"]: i["directive"] for i in items}
    assert "Hold the rest." not in by["AAA"] and "Hold the rest." in by["BBB"]


def test_settle_lines_splits_an_affected_done_name_out_of_the_joined_line():
    done = [{"ticker": "AAA", "sold": 1.0}, {"ticker": "BBB", "sold": 1.0},
            {"ticker": "CCC", "sold": 1.0}]
    text, items = rop.settle_lines(done, [], {"BBB"})
    assert text.startswith("Risk-off de-risk: no further trim on AAA, CCC today: today's sales "
                           "cover each one's 25% trim. Hold the rest.")
    assert text.endswith("The other sale of BBB on today's Brief stands.")
    assert text.count("Hold the rest.") == 1
    assert "Hold the rest." not in {i["ticker"]: i["directive"] for i in items}["BBB"]
    one, _ = rop.settle_lines(done[:1], [], {"AAA"})
    assert one == ("Risk-off de-risk: no further trim on AAA today: the 1 share you sold today "
                   "covers today's 25% trim. The other sale of AAA on today's Brief stands.")
    assert "$" not in text and "**" not in text


def _patched_brief(monkeypatch, act, **kw):
    monkeypatch.setattr(db, "_act_today", lambda *a, **k: [dict(x) for x in act])
    monkeypatch.setattr(db, "_review_list", lambda *a, **k: [])
    monkeypatch.setattr(db, "_grow_today", lambda *a, **k: {})
    monkeypatch.setattr(db, "deterioration_signals", lambda *a, **k: [])
    return _brief_with(_tiny_port({"AAA": 5.0}), **kw)


def test_a_held_name_beside_a_deterioration_trim_says_the_other_sale_stands(monkeypatch):
    res = _patched_brief(monkeypatch, [_DET_TRIM], trades_df=_OKTA_SOLD_MON,
                         risk_off_signals=_OKTA_ROW_MON, risk_off_signals_unread=False)
    assert res["risk_off_held_tickers"] == ["AAA"]
    assert "Hold the rest." not in res["risk_off_done"]
    assert "The other sale of AAA on today's Brief stands." in res["risk_off_done"]
    assert "Hold the rest." not in next(
        h for h in res["risk_off_hold_items"] if h["ticker"] == "AAA")["directive"]


def test_a_done_name_beside_a_deterioration_trim_says_the_other_sale_stands(monkeypatch):
    res = _patched_brief(monkeypatch, [_DET_TRIM],
                         trades_df=_log(("AAA", "SELL", 1.0, "2026-12-22T15:00:00+00:00")))
    assert res["risk_off_done_tickers"] == ["AAA"]
    assert res["risk_off_done"] == (
        "Risk-off de-risk: no further trim on AAA today: the 1 share you sold today covers "
        "today's 25% trim. The other sale of AAA on today's Brief stands.")


def test_a_held_name_with_no_other_sale_keeps_hold_the_rest(monkeypatch):
    res = _patched_brief(monkeypatch, [], trades_df=_OKTA_SOLD_MON,
                         risk_off_signals=_OKTA_ROW_MON, risk_off_signals_unread=False)
    assert "Hold the rest." in res["risk_off_done"]
    assert "other sale" not in res["risk_off_done"]


def test_the_engine_payload_says_the_other_sale_stands_when_an_alert_sells_the_name():
    src = Path(hae.__file__).read_text(encoding="utf-8")
    assert "names_with_other_sale(" in src and "settle_lines(" in src
    res = _engine_with(_tiny_port({"AAA": 5.0}), _OKTA_SOLD_MON, _OKTA_ROW_MON,
                       _spy(overrides={_MON: 600.0, _TUE: 590.0}))
    assert "Hold the rest." in res["risk_off_done"]
    assert "other sale" not in res["risk_off_done"]


# -- app.py wiring pins (text; no test imports app.py) ---------------------------------------------

_APP_SRC = (Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")


def test_app_hands_the_signals_to_both_brief_builds():
    assert _APP_SRC.count("risk_off_signals = _ro_signals,") == 2
    assert _APP_SRC.count("risk_off_signals_unread = _ro_signals is None,") == 2


def test_the_user_guide_sentence_takes_its_numbers_from_the_constants():
    assert ("is {RISK_OFF_RETRIM_SPY_DROP_PCT}% below its close on the day the trim began, or more "
            "than {RISK_OFF_RETRIM_MAX_SESSIONS} sessions after you finished it") in _APP_SRC
    assert "is 5% below its close on the day the trim began" not in _APP_SRC
    assert ('.replace("{RISK_OFF_RETRIM_SPY_DROP_PCT}", f"{RISK_OFF_RETRIM_SPY_DROP_PCT:g}")'
            in _APP_SRC)
    assert ('.replace("{RISK_OFF_RETRIM_MAX_SESSIONS}", str(int(RISK_OFF_RETRIM_MAX_SESSIONS)))'
            in _APP_SRC)


def test_app_memo_signature_ends_with_the_pace_term():
    i = _APP_SRC.index("_synth_sig = (")
    j = _APP_SRC.index('_synth_cache = st.session_state.get("_home_synth_cache")', i)
    seg = _APP_SRC[i:j]
    assert "risk_off_pace.pace_memo_term(_brief_trades, _ro_signals, _regime_eff[\"spy\"]" in seg
    # the risk-off pace term's call closes with `,` (FixedPct C2 appended its own term after it)
    assert re.search(r"pace_memo_term\(_brief_trades, _ro_signals, _regime_eff\[\"spy\"\],\s*"
                     r"_sig_now\.date\(\)\),\s*", seg)
    # FixedPct C2: the fixed-trim pace term follows it and is the tuple's last element
    assert "fixed_trim_pace.memo_term(" in seg
    assert seg.index("risk_off_pace.pace_memo_term(") < seg.index("fixed_trim_pace.memo_term(")
    # SellSignalEitherOr: the Sell-signal term follows it
    assert re.search(r"fixed_trim_pace\.memo_term\(.*?_sig_now\.date\(\)\),\s*", seg, re.S)
    assert seg.index("fixed_trim_pace.memo_term(") < seg.index("sell_signal_trim.memo_term(")
    assert re.search(r"sell_signal_trim\.memo_term\(held_data, port_df\),\s*", seg)
    # XcheckStraddleStop S2b: the stop-dispute term follows it and is now the tuple's last element
    assert seg.index("sell_signal_trim.memo_term(") < seg.index("stop_price_dispute.memo_term(")
    assert re.search(r"stop_price_dispute\.memo_term\(_stop_disputes\),\s*\)\s*\n", seg)
    assert "risk_off_session.memo_term(" in seg and seg.index("risk_off_session.memo_term(") < seg.index(
        "risk_off_pace.pace_memo_term(")


def test_app_reads_the_signals_in_a_try_right_after_the_journal_alias():
    i = _APP_SRC.index("_brief_trades = _hd_trades")
    seg = _APP_SRC[i:i + 900]
    t = seg.index("try:")
    assert '"_exit_signals_cache", db.load_exit_signals_or_none' in seg[t:]
    assert "except Exception:\n        _ro_signals = None" in seg
    assert seg.index("_ro_signals = _day_cached_or_none(") > t


def test_app_imports_the_pace_module_and_the_user_guide_states_the_held_line():
    assert "from stock_analyzer import risk_off_pace" in _APP_SRC
    guide = _APP_SRC[_APP_SRC.index('elif page == "📖 User Guide":'):]
    assert "no further trim on X yet" in guide


# ── Opus review fixes: a journal SPLIT row, and rider A' ─────────────────────────────────────────
# A SPLIT row's `shares` is the post-split TOTAL (db.py Apply-Split), so a sale logged before the
# split can't be netted against today's share count: the replay reads only same-unit sessions and
# the card stands with a conditional rider when pre-split sales were dropped.

_FRI = date(2026, 12, 18)
_SPLIT_RIDER = ("If you finished a risk-off trim of AAA before its Mon Dec 21 split, in the last 40 "
                "sessions, and the S&P 500 isn't 5% below that day's close, skip this trim (sales "
                "before a split can't be counted against today's share count).")
_SPLIT_SPY = {_FRI: 600.0, _MON: 600.0, _TUE: 590.0}   # not deepened (570 is the level)


def _scard(shares, held, t="AAA"):
    return {"kind": "risk_off_derisk", "ticker": t, "trim_shares": shares,
            "position_shares": float(held), "directive": f"Trim {shares} shares of {t}.",
            "why": "Your book is fragile.", "trigger": "generic"}


def _spl(*rows):
    return _log(*rows)


def test_a_4_to_1_split_after_the_trim_does_not_carry_a_wrong_remainder():
    # 8 shares, 2 sold Friday (target 2: covered). 4:1 split Monday -> 24 shares today.
    trades = _spl(("AAA", "SELL", 2.0, "2026-12-18T15:00:00+00:00"),
                  ("AAA", "SPLIT", 32.0, "2026-12-21T15:00:00+00:00"))
    sigs = _sigs(("AAA", "2026-12-18", "RISK_OFF"))
    out, held, _ = _pace([_scard(6, 24)], trades_df=trades, signals_df=sigs,
                         spy_df=_spy(overrides=_SPLIT_SPY))
    assert held == [] and len(out) == 1
    c = out[0]
    assert "Trim 4 more" not in c["directive"]
    assert c["trim_shares"] == 6
    assert c["directive"] == f"Trim 6 shares of AAA. {_SPLIT_RIDER}"
    assert c[rop.RIDER_KEY] == _SPLIT_RIDER


def test_a_reverse_split_does_not_hold_a_trim_that_is_still_owed():
    # 20 shares, 4 sold Friday (target 5: under-covered). 1:4 reverse split Monday -> 4 shares.
    trades = _spl(("AAA", "SELL", 4.0, "2026-12-18T15:00:00+00:00"),
                  ("AAA", "SPLIT", 4.0, "2026-12-21T15:00:00+00:00"))
    sigs = _sigs(("AAA", "2026-12-18", "RISK_OFF"))
    out, held, _ = _pace([_scard(1, 4)], trades_df=trades, signals_df=sigs,
                         spy_df=_spy(overrides=_SPLIT_SPY))
    assert held == [] and [c["ticker"] for c in out] == ["AAA"]
    assert out[0]["directive"] == f"Trim 1 shares of AAA. {_SPLIT_RIDER}"


def test_a_split_before_the_trim_leaves_the_replay_unchanged():
    # Split Thursday; the trim (5 of 20) is all after it: covered -> held, no rider, as with no split.
    sale = ("AAA", "SELL", 5.0, "2026-12-21T15:00:00+00:00")
    sigs = _sigs(("AAA", "2026-12-21", "RISK_OFF"))
    spy = _spy(overrides=_SPLIT_SPY)
    plain = _pace([_scard(4, 15)], trades_df=_spl(sale), signals_df=sigs, spy_df=spy)
    split = _pace([_scard(4, 15)],
                  trades_df=_spl(("AAA", "SPLIT", 20.0, "2026-12-17T15:00:00+00:00"), sale),
                  signals_df=sigs, spy_df=spy)
    assert plain[0] == [] and [h["ticker"] for h in plain[1]] == ["AAA"]
    assert split == plain


def test_a_pre_split_sale_before_a_post_split_covered_trim_is_held_with_no_rider():
    trades = _spl(("AAA", "SELL", 1.0, "2026-12-16T15:00:00+00:00"),
                  ("AAA", "SPLIT", 20.0, "2026-12-17T15:00:00+00:00"),
                  ("AAA", "SELL", 5.0, "2026-12-21T15:00:00+00:00"))
    sigs = _sigs(("AAA", "2026-12-16", "RISK_OFF"), ("AAA", "2026-12-21", "RISK_OFF"))
    out, held, _ = _pace([_scard(4, 15)], trades_df=trades, signals_df=sigs,
                         spy_df=_spy(overrides=_SPLIT_SPY))
    assert out == [] and [h["ticker"] for h in held] == ["AAA"]


def test_a_sale_on_the_split_session_itself_counts_as_pre_split():
    for sale_ts, split_ts in (("2026-12-21T15:00:00+00:00", "2026-12-21T14:00:00+00:00"),
                              ("2026-12-21T14:00:00+00:00", "2026-12-21T15:00:00+00:00")):
        trades = _spl(("AAA", "SELL", 2.0, sale_ts), ("AAA", "SPLIT", 32.0, split_ts))
        sigs = _sigs(("AAA", "2026-12-21", "RISK_OFF"))
        out, held, _ = _pace([_scard(6, 24)], trades_df=trades, signals_df=sigs,
                             spy_df=_spy(overrides=_SPLIT_SPY))
        assert held == [] and out[0]["directive"] == f"Trim 6 shares of AAA. {_SPLIT_RIDER}"


def test_a_split_row_outside_the_window_changes_nothing():
    sigs = _OKTA_ROW_MON
    old = ("AAA", "SPLIT", 5.0, "2026-06-01T15:00:00+00:00")
    spy = _spy(overrides={_MON: 600.0, _TUE: 590.0})
    plain = _pace([_card()], trades_df=_OKTA_SOLD_MON, signals_df=sigs, spy_df=spy)
    with_old = _pace([_card()], trades_df=_spl(("AAA", "SELL", 1.0, "2026-12-21T15:05:00+00:00"), old),
                     signals_df=sigs, spy_df=spy)
    assert with_old == plain and plain[0] == []
    assert (rop.pace_memo_term(_OKTA_SOLD_MON, sigs, spy, _TUE)
            == rop.pace_memo_term(_spl(("AAA", "SELL", 1.0, "2026-12-21T15:05:00+00:00"), old),
                                  sigs, spy, _TUE))


def test_an_unparseable_split_date_gets_rider_a():
    trades = _spl(("AAA", "SELL", 1.0, "2026-12-21T15:05:00+00:00"),
                  ("AAA", "SPLIT", 20.0, "not a time"))
    out, held, _ = _pace([_card()], trades_df=trades)
    assert held == [] and out[0]["directive"].endswith(rop._rider_a("AAA", 5.0, 40))


def test_the_memo_term_changes_when_a_split_row_lands_in_the_window():
    spy = _spy(overrides={_MON: 600.0, _TUE: 590.0})
    sale = ("AAA", "SELL", 1.0, "2026-12-18T15:05:00+00:00")
    sigs = _sigs(("AAA", "2026-12-18", "RISK_OFF"))
    base = rop.pace_memo_term(_spl(sale), sigs, spy, _TUE)
    with_split = rop.pace_memo_term(
        _spl(sale, ("AAA", "SPLIT", 20.0, "2026-12-21T15:00:00+00:00")), sigs, spy, _TUE)
    assert base != with_split
    assert dict(with_split)["splits"] == (("AAA", "2026-12-21"),)


def test_the_split_rider_follows_another_rider_and_survives_keep_riders():
    # Pre-split sale Thursday (dropped); split Friday; post-split trim Monday covered, SPY unread -> rider C.
    trades = _spl(("AAA", "SELL", 1.0, "2026-12-17T15:00:00+00:00"),
                  ("AAA", "SPLIT", 20.0, "2026-12-18T15:00:00+00:00"),
                  ("AAA", "SELL", 5.0, "2026-12-21T15:00:00+00:00"))
    sigs = _sigs(("AAA", "2026-12-17", "RISK_OFF"), ("AAA", "2026-12-21", "RISK_OFF"))
    spy = pd.DataFrame({"Close": [600.0 - i for i in range(230)]})   # undated: spy_read -> None
    out, held, _ = _pace([_scard(4, 15)], trades_df=trades, signals_df=sigs, spy_df=spy)
    split_rider = ("If you finished a risk-off trim of AAA before its Fri Dec 18 split, in the last 40 "
                   "sessions, and the S&P 500 isn't 5% below that day's close, skip this trim (sales "
                   "before a split can't be counted against today's share count).")
    both = f"{rop._rider_c('AAA', _MON, 5.0)} {split_rider}"
    assert held == [] and out[0]["directive"].endswith(both) and out[0][rop.RIDER_KEY] == both
    wiped = dict(out[0], directive="Trim 1 more share of AAA.")
    assert rop.keep_riders([wiped])[0]["directive"] == f"Trim 1 more share of AAA. {both}"


def test_inputs_are_not_mutated_by_the_split_cut():
    trades = _spl(("AAA", "SELL", 2.0, "2026-12-18T15:00:00+00:00"),
                  ("AAA", "SPLIT", 32.0, "2026-12-21T15:00:00+00:00"))
    before = trades.copy(deep=True)
    card = _scard(6, 24)
    snap = dict(card)
    _pace([card], trades_df=trades, signals_df=_sigs(("AAA", "2026-12-18", "RISK_OFF")),
          spy_df=_spy(overrides=_SPLIT_SPY))
    assert trades.equals(before) and card == snap


# -- rider A': a count problem is not a journal read problem ---------------------------------------

_RIDER_A_PRIME = ("If you sold AAA for the risk-off in the last 40 sessions and the S&P 500 isn't "
                  "5% below that day's close, skip this trim (a share count in the trade journal "
                  "or on the holding couldn't be read to check).")


def test_an_open_trim_with_an_unusable_holding_gets_rider_a_prime():
    card = dict(_card(), position_shares=None)
    out, held, _ = _pace([card])
    assert held == [] and out[0]["directive"].endswith(_RIDER_A_PRIME)
    assert out[0][rop.RIDER_KEY] == _RIDER_A_PRIME


def test_rider_a_keeps_its_journal_wording_and_a_prime_differs():
    a = rop._rider_a("AAA", 5.0, 40)
    assert a.endswith("(the trade journal couldn't be read to check).")
    assert rop._rider_a_counts("AAA", 5.0, 40) == _RIDER_A_PRIME
    assert a != _RIDER_A_PRIME


def test_a_pre_split_sale_with_no_risk_off_row_adds_no_split_rider():
    # Opus round 3: only a dropped sale that qualifies as a risk-off trim (a RISK_OFF row dated its
    # session or the one before) marks the name split-cut; an unrelated sale decides nothing.
    trades = _spl(("AAA", "SELL", 2.0, "2026-12-18T15:00:00+00:00"),
                  ("AAA", "SPLIT", 32.0, "2026-12-21T15:00:00+00:00"))
    sigs = _sigs(("BBB", "2026-12-18", "RISK_OFF"))
    out, held, _ = _pace([_scard(6, 24)], trades_df=trades, signals_df=sigs,
                         spy_df=_spy(overrides=_SPLIT_SPY))
    assert held == [] and len(out) == 1
    assert "split" not in out[0]["directive"] and rop.RIDER_KEY not in out[0]


def test_an_unread_record_keeps_the_split_rider_for_a_pre_split_sale():
    trades = _spl(("AAA", "SELL", 2.0, "2026-12-18T15:00:00+00:00"),
                  ("AAA", "SPLIT", 32.0, "2026-12-21T15:00:00+00:00"))
    out, held, _ = _pace([_scard(6, 24)], trades_df=trades, signals_df=None, signals_unread=True,
                         spy_df=_spy(overrides=_SPLIT_SPY))
    assert held == [] and len(out) == 1
    assert out[0]["directive"].endswith(_SPLIT_RIDER)


def test_cut_at_splits_marks_only_qualifying_sales():
    flows = {"AAA": {_FRI: {"sold": 2.0, "bought": 0.0}}}
    assert rop.cut_at_splits(flows, {"AAA": _MON}, {"AAA": set()})[1] == {}
    assert rop.cut_at_splits(flows, {"AAA": _MON}, {"AAA": {_FRI}})[1] == {"AAA": _MON}
    assert rop.cut_at_splits(flows, {"AAA": _MON}, None)[1] == {"AAA": _MON}

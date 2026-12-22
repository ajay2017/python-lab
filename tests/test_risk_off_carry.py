"""RiskOffCompoundsAcrossSessions C2, carry the rest (docs/plans/risk-off-repeats.md "C2
carry-the-rest spec"; owner 2026-12-22): a part-followed risk-off trim carries its remainder to
the next session, and the hold starts only once the trim is covered. Sales net same-session
buys; a later net-buy session voids the episode; the next trim's 5% is measured from the day
the trim began (E), the 40-session clock from the day it was finished (C).

Written FIRST by the lead; fails at the pre-carry tree (which holds a 2-of-10 part sale).
"""
from __future__ import annotations

from datetime import date, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from stock_analyzer import data
from stock_analyzer import risk_off_pace as rop
from stock_analyzer import risk_off_session as ros

_ET = ZoneInfo("America/New_York")
_MON, _TUE, _WED, _THU = (date(2026, 12, 21), date(2026, 12, 22),
                          date(2026, 12, 23), date(2026, 12, 24))


def _sessions_ending(end, n):
    out, d = [], end
    while len(out) < n:
        if data.is_trading_day(d):
            out.append(d)
        d -= timedelta(days=1)
    return list(reversed(out))


def _spy(end, overrides=None, n=230):
    days = _sessions_ending(end, n)
    closes = [700.0 - 0.4 * i for i in range(n)]
    for d, c in (overrides or {}).items():
        closes[days.index(d)] = c
    return pd.DataFrame({"Close": closes},
                        index=pd.DatetimeIndex(pd.to_datetime(days)).tz_localize(_ET))


def _log(*rows):
    """(ticker, action, shares, ET session date, hour UTC)."""
    return pd.DataFrame([{"ticker": t, "action": a, "shares": s, "price": 100.0,
                          "traded_at": f"{d.isoformat()}T{h:02d}:00:00+00:00"}
                         for t, a, s, d, h in rows])


def _rows(*dates):
    return pd.DataFrame([{"ticker": "AAA", "signal_date": d.isoformat(), "signal_type": "RISK_OFF"}
                         for d in dates])


def _card(held, pct_shares=None):
    shares = int(held * 0.25) if pct_shares is None else pct_shares
    return {"kind": "risk_off_derisk", "ticker": "AAA", "trim_shares": shares,
            "position_shares": float(held), "directive": f"Trim {shares} shares of AAA.",
            "why": "Your book is fragile.", "trigger": "generic"}


def _pace(card, trades, rows, today, spy_over=None):
    return rop.pace([card], trades_df=trades, journal_unread=False, signals_df=rows,
                    signals_unread=False,
                    spy_df=_spy(today if data.is_trading_day(today) else data.previous_trading_day(today),
                                spy_over or {_MON: 600.0}),
                    today=today)


# -- 1. the reviewer's 2-of-10 case ------------------------------------------------------------

def test_a_part_sale_carries_the_rest_to_the_next_session():
    # 40 held at Monday's open; sold 2 of Monday's 10; 38 held on Tuesday.
    out, held, _ = _pace(_card(38), _log(("AAA", "SELL", 2.0, _MON, 16)), _rows(_MON), _TUE)
    assert held == [] and len(out) == 1
    c = out[0]
    assert c["trim_shares"] == 8
    assert c["directive"].startswith(
        "Trim 8 more shares of AAA: the rest of the 25% risk-off trim of Mon Dec 21 "
        "(10 shares; you have sold 2 of them).")
    assert c[ros.CARRY_KEY]["target"] == 10 and c[ros.CARRY_KEY]["anchor"] == _MON
    assert "more than 40 sessions after you finish this trim" in c["trigger"]


# -- 2. a chain finished on Wednesday is held from Thursday, 5% from Monday --------------------

def test_a_chain_finished_on_wednesday_is_held_on_thursday_measured_from_monday():
    trades = _log(("AAA", "SELL", 2.0, _MON, 16), ("AAA", "SELL", 3.0, _TUE, 16),
                  ("AAA", "SELL", 5.0, _WED, 16))
    out, held, _ = _pace(_card(30), trades, _rows(_MON, _TUE), _THU,
                         spy_over={_MON: 600.0, _WED: 650.0, _THU: 640.0})
    assert out == [] and len(held) == 1
    h = held[0]
    assert h["anchor"] == _MON and h["covered_on"] == _WED
    assert h["level"] == 570.0                                   # Monday's close x 95 / 100
    assert h["free_from"] == rop.first_free_session(_WED, 40)


def test_the_middle_of_the_chain_carries_what_is_left():
    trades = _log(("AAA", "SELL", 2.0, _MON, 16), ("AAA", "SELL", 3.0, _TUE, 16))
    out, held, _ = _pace(_card(35), trades, _rows(_MON, _TUE), _WED)
    assert held == [] and out[0]["trim_shares"] == 5


# -- 3. C1's evening answer == C2's next-session answer ---------------------------------------

def test_c1_evening_equals_c2_next_session_for_every_part_sale():
    for base in range(4, 61):
        target = int(base * 0.25)
        for sold in range(1, target + 1):
            held_after = float(base - sold)
            if int(held_after * 0.25) == 0:
                continue       # a 0-share card is the sub-share line's, never paced
            trades = _log(("AAA", "SELL", float(sold), _MON, 16))
            c1_cards, c1_done = ros.settle([_card(held_after, target)], {"AAA": float(sold)})
            out, held, _ = _pace(_card(held_after), trades, _rows(_MON), _TUE)
            if c1_done:
                assert out == [] and len(held) == 1, (base, sold)
            else:
                assert held == [] and out[0]["trim_shares"] == c1_cards[0]["trim_shares"], (base, sold)


# -- 4. same-session buys net ------------------------------------------------------------------

def test_a_same_day_buy_back_is_no_sale_and_the_next_session_is_fresh():
    trades = _log(("AAA", "SELL", 2.0, _MON, 15), ("AAA", "BUY", 2.0, _MON, 18))
    out, held, _ = _pace(_card(40), trades, _rows(_MON), _TUE)
    assert held == [] and out[0]["trim_shares"] == 10
    assert ros.CARRY_KEY not in out[0]


def test_a_same_day_partial_buy_back_nets():
    trades = _log(("AAA", "SELL", 3.0, _MON, 15), ("AAA", "BUY", 1.0, _MON, 18))
    out, held, _ = _pace(_card(38), trades, _rows(_MON), _TUE)
    assert held == [] and out[0]["trim_shares"] == 8


# -- 5. later buys ----------------------------------------------------------------------------

def test_a_later_net_buy_voids_the_episode():
    trades = _log(("AAA", "SELL", 2.0, _MON, 16), ("AAA", "BUY", 1.0, _TUE, 16))
    out, held, _ = _pace(_card(39), trades, _rows(_MON), _WED)
    assert held == [] and out[0]["trim_shares"] == 9                # fresh floor(39 x 0.25)
    assert ros.CARRY_KEY not in out[0]


def test_a_later_mixed_session_counts_its_net_sale():
    trades = _log(("AAA", "SELL", 2.0, _MON, 16),
                  ("AAA", "SELL", 5.0, _TUE, 15), ("AAA", "BUY", 2.0, _TUE, 18))
    out, held, _ = _pace(_card(35), trades, _rows(_MON), _WED)
    assert held == [] and out[0]["trim_shares"] == 5                # 10 - (2 + 3)


# -- 6. dust ----------------------------------------------------------------------------------

def test_a_dust_sale_starts_nothing():
    out, held, _ = _pace(_card(40), _log(("AAA", "SELL", 0.5, _MON, 16)), _rows(_MON), _TUE)
    assert held == [] and out[0]["trim_shares"] == 10 and ros.CARRY_KEY not in out[0]


# -- 7. C1's same-day carry branch -------------------------------------------------------------

def test_c1_nets_todays_sale_against_a_carried_remainder():
    card = dict(_card(35, 8))
    card[ros.CARRY_KEY] = {"anchor": _MON, "target": 10, "sold_before": 2.0}
    cards, done = ros.settle([card], {"AAA": 3.0})
    assert done == [] and cards[0]["trim_shares"] == 5
    assert cards[0]["directive"].startswith(
        "Trim 5 more shares of AAA: the rest of the 25% risk-off trim of Mon Dec 21 "
        "(10 shares; you have sold 5 of them, 3 today).")


def test_c1_finishing_a_carried_remainder_gives_the_carried_done_line():
    card = dict(_card(30, 8))
    card[ros.CARRY_KEY] = {"anchor": _MON, "target": 10, "sold_before": 2.0}
    cards, done = ros.settle([card], {"AAA": 8.0})
    assert cards == [] and len(done) == 1
    assert ros.done_text(done) == (
        "Risk-off de-risk: no further trim on AAA today: the 8 shares you sold today finish "
        "the 25% risk-off trim of Mon Dec 21. Hold the rest.")


def test_net_shares_sold_between_subtracts_same_window_buys():
    from stock_analyzer import sold_today
    trades = _log(("AAA", "SELL", 3.0, _MON, 15), ("AAA", "BUY", 1.0, _MON, 18))
    assert sold_today.net_shares_sold_between(trades, _MON, _MON)["AAA"] == 2.0


# ======================================================================================
# The rest of the carry-the-rest spec's cases (implementer round 3)
# ======================================================================================

def _nth_after(d, n):
    """The n-th trading session after `d` (n >= 0)."""
    while n:
        d += timedelta(days=1)
        if data.is_trading_day(d):
            n -= 1
    return d


def _nan_row(t, action, d, h=16):
    return (t, action, float("nan"), d, h)


# -- fractions ------------------------------------------------------------------------------------

def test_a_fractional_sale_that_leaves_under_a_share_covers_the_trim():
    # 10 held now + 1.5 sold = 11.5 at Monday's open -> a 2-share trim; 0.5 of a share left = done.
    out, held, _ = _pace(_card(10), _log(("AAA", "SELL", 1.5, _MON, 16)), _rows(_MON), _TUE)
    assert out == [] and held[0]["covered_on"] == _MON


def test_a_fractional_sale_carries_the_whole_shares_left_and_names_the_fraction():
    # 10.5 held now + 1.5 sold = 12.0 -> a 3-share trim; floor(3 - 1.5) = 1 whole share left.
    out, held, _ = _pace(_card(10.5, 2), _log(("AAA", "SELL", 1.5, _MON, 16)), _rows(_MON), _TUE)
    assert held == [] and out[0]["trim_shares"] == 1
    assert out[0]["directive"].startswith(
        "Trim 1 more share of AAA: the rest of the 25% risk-off trim of Mon Dec 21 "
        "(3 shares; you have sold 1.5 of them).")


# -- expiry: OPEN counts from E, COVERED from C, a holiday inside -----------------------------------

def test_an_open_episode_lapses_the_session_after_forty_from_its_first_sale():
    last, first_free = _nth_after(_MON, 40), _nth_after(_MON, 41)
    assert data.trading_sessions_between(_MON, last) == 40
    assert any(not data.is_trading_day(_MON + timedelta(days=i)) and
               (_MON + timedelta(days=i)).weekday() < 5 for i in range(1, (last - _MON).days))
    trades, rows = _log(("AAA", "SELL", 2.0, _MON, 16)), _rows(_MON)
    out, held, _ = _pace(_card(38), trades, rows, last)
    assert held == [] and out[0]["trim_shares"] == 8 and out[0][ros.CARRY_KEY]["anchor"] == _MON
    out, held, _ = _pace(_card(38), trades, rows, first_free)
    assert held == [] and ros.CARRY_KEY not in out[0] and out[0]["trim_shares"] == 9


def test_a_covered_episode_is_held_through_forty_from_the_sale_that_covered_it():
    last, first_free = _nth_after(_MON, 40), _nth_after(_MON, 41)
    trades, rows = _log(("AAA", "SELL", 10.0, _MON, 16)), _rows(_MON)
    out, held, _ = _pace(_card(30), trades, rows, last)
    assert out == [] and held[0]["free_from"] == first_free
    out, held, _ = _pace(_card(30), trades, rows, first_free)
    assert held == [] and ros.CARRY_KEY not in out[0] and out[0]["trim_shares"] == 7


def test_the_forty_session_clock_of_a_chain_runs_from_the_covering_sale_not_the_first_one():
    # E = Monday, finished on Wednesday: still held 41 sessions after Monday (39 after Wednesday).
    trades = _log(("AAA", "SELL", 2.0, _MON, 16), ("AAA", "SELL", 8.0, _WED, 16))
    rows = _rows(_MON)
    today = _nth_after(_MON, 41)
    assert data.trading_sessions_between(_WED, today) == 39
    out, held, _ = _pace(_card(30), trades, rows, today)
    assert out == [] and held[0]["anchor"] == _MON and held[0]["covered_on"] == _WED
    today = _nth_after(_WED, 41)
    out, held, _ = _pace(_card(30), trades, rows, today)
    assert held == [] and len(out) == 1


def test_a_sale_older_than_two_max_sessions_is_ignored():
    first = rop.window_start(_TUE)
    old = data.previous_trading_day(first)
    out, held, _ = _pace(_card(38), _log(("AAA", "SELL", 2.0, old, 16)), _rows(old), _TUE)
    assert held == [] and ros.CARRY_KEY not in out[0] and out[0]["trim_shares"] == 9


# -- deepening --------------------------------------------------------------------------------------

def test_a_deepened_spy_while_the_trim_is_open_adds_the_open_sentence_to_the_carried_card():
    out, held, _ = _pace(_card(38), _log(("AAA", "SELL", 2.0, _MON, 16)), _rows(_MON), _TUE,
                         spy_over={_MON: 600.0, _TUE: 560.0})
    assert held == [] and out[0]["trim_shares"] == 8
    assert out[0]["why"].endswith(
        "The S&P 500 is already 5% or more below its Mon Dec 21 close, so once this trim is done "
        "the next one is due from the next session while it stays there.")


def test_the_session_after_the_cover_a_deepened_spy_proposes_the_next_trim_from_monday():
    out, held, _ = _pace(_card(30), _log(("AAA", "SELL", 10.0, _MON, 16)), _rows(_MON), _TUE,
                         spy_over={_MON: 600.0, _TUE: 570.0})
    assert held == [] and ros.CARRY_KEY not in out[0] and out[0]["trim_shares"] == 7
    assert out[0]["why"].endswith(
        "This is the next risk-off trim of AAA: the S&P 500 is 5% or more below its Mon Dec 21 "
        "close, the day your last risk-off trim of AAA began.")


# -- rows -------------------------------------------------------------------------------------------

def test_a_continuation_sale_needs_no_row_of_its_own():
    trades = _log(("AAA", "SELL", 2.0, _MON, 16), ("AAA", "SELL", 3.0, _TUE, 16))
    out, held, _ = _pace(_card(35), trades, _rows(_MON), _WED)       # no row on Tuesday
    assert held == [] and out[0]["trim_shares"] == 5


def test_while_covered_a_sale_whose_only_row_is_the_covering_ones_stays_held():
    trades = _log(("AAA", "SELL", 10.0, _MON, 16), ("AAA", "SELL", 1.0, _TUE, 16))
    out, held, _ = _pace(_card(29), trades, _rows(_MON), _WED)
    assert out == [] and held[0]["anchor"] == _MON


def test_a_row_after_the_cover_starts_a_new_episode():
    trades = _log(("AAA", "SELL", 10.0, _MON, 16), ("AAA", "SELL", 2.0, _WED, 16))
    out, held, _ = _pace(_card(28), trades, _rows(_MON, _WED), _THU,
                         spy_over={_MON: 600.0, _WED: 640.0, _THU: 640.0})
    assert held == [] and out[0][ros.CARRY_KEY]["anchor"] == _WED
    assert out[0]["trim_shares"] == 5                                # floor(30 x 0.25) = 7, less 2


# -- unknown counts ---------------------------------------------------------------------------------

def test_an_unreadable_sell_count_on_the_first_session_reads_as_covered():
    out, held, _ = _pace(_card(30), _log(_nan_row("AAA", "SELL", _MON)), _rows(_MON), _TUE)
    assert out == [] and held[0]["covered_on"] == _MON


def test_an_unreadable_sell_count_mid_chain_covers_the_trim_on_that_session():
    trades = _log(("AAA", "SELL", 2.0, _MON, 16), _nan_row("AAA", "SELL", _TUE))
    out, held, _ = _pace(_card(30), trades, _rows(_MON), _WED)
    assert out == [] and held[0]["anchor"] == _MON and held[0]["covered_on"] == _TUE


def test_an_unreadable_buy_count_after_the_first_session_voids_the_episode():
    trades = _log(("AAA", "SELL", 2.0, _MON, 16), _nan_row("AAA", "BUY", _TUE))
    out, held, _ = _pace(_card(38), trades, _rows(_MON), _WED)
    assert held == [] and ros.CARRY_KEY not in out[0]


def test_an_unreadable_buy_count_today_leaves_the_card_fresh():
    trades = _log(("AAA", "SELL", 2.0, _MON, 16), _nan_row("AAA", "BUY", _WED))
    out, held, _ = _pace(_card(38), trades, _rows(_MON), _WED)
    assert held == [] and ros.CARRY_KEY not in out[0]


# -- the time matrix, with a part sale --------------------------------------------------------------

def test_saturday_26th_carries_a_wednesday_part_sale():
    # Fri 12-25 is a holiday, so Saturday's session is Thu 12-24; Wednesday's sale is before it.
    sat = date(2026, 12, 26)
    out, held, _ = _pace(_card(38), _log(("AAA", "SELL", 2.0, _WED, 16)), _rows(_WED), sat,
                         spy_over={_WED: 600.0})
    assert held == [] and out[0]["trim_shares"] == 8 and out[0][ros.CARRY_KEY]["anchor"] == _WED


def test_a_thursday_part_sale_is_c1s_on_saturday_and_carried_on_monday():
    sat, mon = date(2026, 12, 26), date(2026, 12, 28)
    trades, rows = _log(("AAA", "SELL", 2.0, _THU, 16)), _rows(_THU)
    out, held, _ = _pace(_card(38), trades, rows, sat, spy_over={_THU: 600.0})
    assert held == [] and ros.CARRY_KEY not in out[0]               # inside Saturday's C1 window
    out, held, _ = _pace(_card(38), trades, rows, mon, spy_over={_THU: 600.0})
    assert held == [] and out[0]["trim_shares"] == 8 and out[0][ros.CARRY_KEY]["anchor"] == _THU


def test_a_sale_logged_just_before_the_dst_change_carries_on_the_monday_after():
    fri, mon = date(2026, 3, 6), date(2026, 3, 9)                   # clocks went forward Sun 3-8
    late = pd.DataFrame([{"ticker": "AAA", "action": "SELL", "shares": 2.0, "price": 100.0,
                          "traded_at": "2026-03-09T03:30:00+00:00"}])   # Sun 23:30 EDT -> Fri's session
    rows = pd.DataFrame([{"ticker": "AAA", "signal_date": "2026-03-06", "signal_type": "RISK_OFF"}])
    out, held, _ = _pace(_card(38), late, rows, mon, spy_over={fri: 600.0})
    assert held == [] and out[0][ros.CARRY_KEY]["anchor"] == fri and out[0]["trim_shares"] == 8


def test_a_sale_logged_late_at_night_utc_belongs_to_the_et_day_before():
    late = pd.DataFrame([{"ticker": "AAA", "action": "SELL", "shares": 2.0, "price": 100.0,
                          "traded_at": "2026-12-22T01:30:00+00:00"}])   # Mon 20:30 ET
    out, held, _ = _pace(_card(38), late, _rows(_MON), _TUE)
    assert held == [] and out[0][ros.CARRY_KEY]["anchor"] == _MON


def test_a_buy_back_logged_a_day_late_flips_the_next_answer_from_carry_to_fresh():
    sale = _log(("AAA", "SELL", 2.0, _MON, 16))
    out, _, _ = _pace(_card(38), sale, _rows(_MON), _TUE)
    assert out[0]["trim_shares"] == 8
    both = _log(("AAA", "SELL", 2.0, _MON, 16), ("AAA", "BUY", 2.0, _MON, 18))   # the buy, logged Tue
    out, held, _ = _pace(_card(40), both, _rows(_MON), _WED)
    assert held == [] and ros.CARRY_KEY not in out[0] and out[0]["trim_shares"] == 10


# -- C1 wording for several carried names -------------------------------------------------------------

def test_several_carried_names_each_get_their_own_done_sentence():
    cr = {"anchor": _MON, "target": 10}
    done = [{"ticker": "AAA", "sold": 3.0, "carry": cr}, {"ticker": "BBB", "sold": 1.0, "carry": cr},
            {"ticker": "CCC", "sold": 1.0}]
    text = ros.done_text(done)
    assert text.count("Hold the rest.") == 3
    assert ("no further trim on AAA today: the 3 shares you sold today finish the 25% risk-off "
            "trim of Mon Dec 21. Hold the rest.") in text
    assert ("no further trim on BBB today: the 1 share you sold today finishes the 25% risk-off "
            "trim of Mon Dec 21. Hold the rest.") in text
    closed = ros.done_text(done[:1], when=ros.SINCE_LAST_SESSION)
    assert closed == ("Risk-off de-risk: no further trim on AAA: the 3 shares you sold since the "
                      "last session finish the 25% risk-off trim of Mon Dec 21. Hold the rest.")
    items = ros.hold_items(done[:2])
    assert [i["ticker"] for i in items] == ["AAA", "BBB"]
    assert all("finish" in i["directive"] for i in items)


# -- engine parity ----------------------------------------------------------------------------------

def test_the_engine_payload_carries_the_carried_card():
    from tests.test_risk_off_pace import _OKTA_ROW_MON, _engine, _log as _plog, _tiny_port
    trades = _plog(("AAA", "SELL", 1.0, "2026-12-21T15:00:00+00:00"))
    res = _engine(_tiny_port({"AAA": 10.0}), trades, _OKTA_ROW_MON)
    card = next(c for c in res["risk_off_signals"] if c["ticker"] == "AAA")
    assert card[ros.CARRY_KEY] == {"anchor": _MON, "target": 2, "sold_before": 1.0}
    alert = next(a for a in res["alerts"] if a["kind"] == "risk_off_derisk" and a["ticker"] == "AAA")
    assert alert["directive"] == (
        "Trim 1 more share of AAA: the rest of the 25% risk-off trim of Mon Dec 21 "
        "(2 shares; you have sold 1 of them).")
    assert "AAA" not in (res.get("risk_off_held_tickers") or [])


# -- memo term --------------------------------------------------------------------------------------

def test_the_memo_term_changes_with_a_new_sale_a_buy_and_a_new_row_but_not_a_raw_close():
    rows = _rows(_MON)
    spy = _spy(_TUE, {_MON: 600.0, _TUE: 590.0})
    base = rop.pace_memo_term(_log(("AAA", "SELL", 2.0, _MON, 16)), rows, spy, _TUE)
    assert base == rop.pace_memo_term(_log(("AAA", "SELL", 2.0, _MON, 16)), rows,
                                      _spy(_TUE, {_MON: 600.0, _TUE: 585.0}), _TUE)
    assert base != rop.pace_memo_term(_log(("AAA", "SELL", 3.0, _MON, 16)), rows, spy, _TUE)
    assert base != rop.pace_memo_term(
        _log(("AAA", "SELL", 2.0, _MON, 16), ("AAA", "BUY", 1.0, _MON, 18)), rows, spy, _TUE)
    assert base != rop.pace_memo_term(_log(("AAA", "SELL", 2.0, _MON, 16)),
                                      _rows(_MON, _TUE), spy, _TUE)
    assert base != rop.pace_memo_term(_log(("AAA", "SELL", 2.0, _MON, 16)), rows,
                                      _spy(_TUE, {_MON: 600.0, _TUE: 560.0}), _TUE)   # deepened

"""FixedPctTrimRepeatsAfterLog C2 (docs/plans/fixed-pct-trim-repeats.md §2; owner 2026-12-22 Q2
plus C2 Q1-Q3 and option (c)): a fixed-percent trim counts every net sale of the name since its
last high, not only today's. Written by the lead BEFORE the build; every test here fails until
`stock_analyzer/fixed_trim_pace.py` exists.

Calendar: Mon 2026-12-14 .. Fri 12-18, Mon 12-21 .. Thu 12-24, Fri 12-25 holiday, Sat 12-26.
"""
from __future__ import annotations

import math
from datetime import date

import pandas as pd
import pytest

from stock_analyzer import exit_advisor
from stock_analyzer import exit_signal_capture
from stock_analyzer import fixed_trim_pace as ftp
from stock_analyzer import fixed_trim_session as fts
from stock_analyzer import risk_off_session as ros
from stock_analyzer.constants import DETERIORATION_TRIM_SUGGESTED_PCT, STOP_PROFIT_LOCK_TRIM_PCT
from stock_analyzer.trim_sizing import fraction_trim_shares

_PCT = DETERIORATION_TRIM_SUGGESTED_PCT          # 25
_LOCK = STOP_PROFIT_LOCK_TRIM_PCT
_TUE = date(2026, 12, 22)
_PEAK = date(2026, 12, 14)                         # Mon Dec 14
_DET = fts.KIND_DETERIORATION
_PL = fts.KIND_PROFIT_LOCK


def _at(d: date, hh: int = 15) -> str:
    """An ISO UTC stamp on ET date `d` (15:00Z = 10:00 ET in winter)."""
    return f"{d.isoformat()}T{hh:02d}:00:00+00:00"


def _trades(*rows):
    """rows: (ticker, action, shares, traded_at)."""
    return pd.DataFrame([{"ticker": t, "action": a, "shares": sh, "price": 100.0,
                          "traded_at": ts} for t, a, sh, ts in rows])


def _ctx(trades_df, today=_TUE, unread=False):
    """The build's Ctx as daily_briefing will make it: C1's read, then the C2 pace slot."""
    c = fts.read(trades_df, unread, today)
    c.pace = ftp.read(trades_df, today)
    return c


def _net(trades_df, held, anchor=_PEAK, kind=_DET, today=_TUE, pct=_PCT, unread=False):
    return ftp.net(_ctx(trades_df, today, unread), "AAA", held, pct, anchor, kind)


# -- the Ctx slot --------------------------------------------------------------------------------

def test_ctx_has_a_pace_slot_and_fork_copies_it():
    c = fts.Ctx(sold={}, wired=True)
    assert c.pace is None
    c.pace = object()
    assert c.fork().pace is c.pace


# -- C1 fallback, byte-for-byte ------------------------------------------------------------------

def test_no_pace_falls_back_to_c1():
    df = _trades(("AAA", "SELL", 3, _at(_TUE)))
    c = fts.read(df, False, _TUE)              # pace never set
    got = ftp.net(c, "AAA", 9, _PCT, _PEAK, _DET)
    c1 = fts.net(c, "AAA", 9, _PCT)
    assert got["state"] == c1["state"] == fts.DONE
    assert got["sold"] == c1["sold"] and got["when"] == ros.TODAY


def test_no_anchor_falls_back_to_c1():
    df = _trades(("AAA", "SELL", 3, _at(date(2026, 12, 16))))
    got = _net(df, 9, anchor=None)
    assert got["state"] == fts.FRESH           # C1 sees no sale today
    assert got["when"] == ros.TODAY


def test_anchor_inside_todays_window_falls_back_to_c1():
    df = _trades(("AAA", "SELL", 3, _at(_TUE)))
    got = _net(df, 9, anchor=_TUE)
    assert got["state"] == fts.DONE and got["when"] == ros.TODAY


def test_only_todays_sales_since_anchor_keeps_c1_wording():
    """No net sale on an earlier session: the C1 decision and its "today" wording."""
    df = _trades(("AAA", "SELL", 1, _at(_TUE)))
    got = _net(df, 11)
    assert got["state"] == fts.REST and got["trim_shares"] == 2 and got["when"] == ros.TODAY


# -- sales since the high ------------------------------------------------------------------------

def test_earlier_sale_since_the_peak_covers_the_trim():
    df = _trades(("AAA", "SELL", 3, _at(date(2026, 12, 16))))
    got = _net(df, 9)                          # base 12, target 3, sold 3
    assert got["state"] == fts.DONE
    assert got["sold"] == 3
    assert got["when"] == "since its Mon Dec 14 peak"


def test_part_followed_trim_carries_the_rest():
    df = _trades(("AAA", "SELL", 1, _at(date(2026, 12, 16))))
    got = _net(df, 11)                         # base 12, target 3, k = 2
    assert got["state"] == fts.REST and got["trim_shares"] == 2 and got["target"] == 3
    text = fts.det_rest_directive("AAA", 2, 1, _PCT, got["when"], "")
    assert text == ("Trim 2 more shares of AAA into the weakness: the rest of the 25% "
                    "deterioration trim (you already sold 1 share of AAA since its Mon Dec 14 "
                    "peak).")


def test_sales_on_several_sessions_add_up_with_today():
    df = _trades(("AAA", "SELL", 1, _at(date(2026, 12, 16))),
                 ("AAA", "SELL", 2, "2026-12-22T22:30:00+00:00"))   # 17:30 ET today
    got = _net(df, 9)
    assert got["state"] == fts.DONE and got["sold"] == 3


def test_a_sale_before_the_peak_does_not_count():
    df = _trades(("AAA", "SELL", 3, _at(date(2026, 12, 11))))
    assert _net(df, 9)["state"] == fts.FRESH


def test_the_peak_session_itself_counts():
    df = _trades(("AAA", "SELL", 3, _at(_PEAK)))
    assert _net(df, 9)["state"] == fts.DONE


def test_late_logged_sale_dated_yesterday_counts():
    df = _trades(("AAA", "SELL", 3, _at(date(2026, 12, 21))))
    got = _net(df, 9)
    assert got["state"] == fts.DONE and got["when"] == "since its Mon Dec 14 peak"


def test_other_tickers_sales_do_not_count():
    df = _trades(("BBB", "SELL", 3, _at(date(2026, 12, 16))))
    assert _net(df, 9)["state"] == fts.FRESH


def test_profit_lock_names_the_high_close():
    df = _trades(("AAA", "SELL", 1, _at(date(2026, 12, 16))))
    got = _net(df, 11, kind=_PL, pct=_LOCK)
    assert got["when"] == "since its Mon Dec 14 high close"
    assert got["state"] in (fts.REST, fts.DONE)


# -- owner C2 Q1 (re-decided 2026-12-22 after the adversarial checks): a buy is netted against the
# sales BEFORE it, never against later ones (the running count never goes below zero); a material
# add (MATERIAL_ADD_RESET_THRESHOLD) re-arms by moving the peak anchor (exit_advisor decides it, never
# a second size test here); a BUY whose count can't be read restarts the count.

def test_a_buy_bigger_than_the_earlier_sales_cancels_them():
    df = _trades(("AAA", "SELL", 3, _at(date(2026, 12, 15))),
                 ("AAA", "BUY", 6, _at(date(2026, 12, 16))))
    assert _net(df, 15)["state"] == fts.FRESH


def test_sales_after_a_net_buy_count_from_the_buy():
    df = _trades(("AAA", "SELL", 3, _at(date(2026, 12, 15))),
                 ("AAA", "BUY", 6, _at(date(2026, 12, 16))),
                 ("AAA", "SELL", 1, _at(date(2026, 12, 17))))
    got = _net(df, 14)                         # window from Thu 12-17: base 15, target 3, k 2
    assert got["state"] == fts.REST and got["trim_shares"] == 2
    assert got["when"] == "since your Wed Dec 16 buy"


def test_small_buy_is_netted_against_earlier_sales():
    """Sell 10 of 40, override-buy 2: 8 net sold, base 40, target 10, so 2 more (not a fresh 8)."""
    df = _trades(("AAA", "SELL", 10, _at(date(2026, 12, 15))),
                 ("AAA", "BUY", 2, _at(date(2026, 12, 16))))
    got = _net(df, 32)
    assert got["state"] == fts.REST and got["trim_shares"] == 2 and got["sold"] == 8
    assert got["when"] == "since its Mon Dec 14 peak, net of your buys"


def test_a_buy_never_offsets_later_sales():
    """The running count floors at zero: a small add before the trim can't absorb the trim's own
    sale (else hold 100, add 20, sell 30 would ask for 15 more the next day)."""
    thu = date(2026, 12, 17)
    df = _trades(("AAA", "BUY", 20, _at(date(2026, 12, 15))),
                 ("AAA", "SELL", 30, _at(date(2026, 12, 16))))
    got = _net(df, 90, today=thu)               # base 120, target 30, sold 30
    assert got["state"] == fts.DONE and got["sold"] == 30
    assert got["when"] == "since your Tue Dec 15 buy"


def test_two_small_adds_after_a_trim_cancel_it():
    fri = date(2026, 12, 18)
    df = _trades(("AAA", "SELL", 25, _at(date(2026, 12, 15))),
                 ("AAA", "BUY", 15, _at(date(2026, 12, 16))),
                 ("AAA", "BUY", 15, _at(date(2026, 12, 17))))
    assert _net(df, 105, today=fri)["state"] == fts.FRESH


def test_a_buy_and_a_sale_on_the_same_session_net_in_the_cell():
    df = _trades(("AAA", "SELL", 5, _at(date(2026, 12, 16), 15)),
                 ("AAA", "BUY", 2, _at(date(2026, 12, 16), 18)))
    got = _net(df, 9)                          # net 3, base 12, target 3
    assert got["state"] == fts.DONE and got["sold"] == 3


@pytest.mark.parametrize("h", range(1, 41))
def test_following_every_proposal_never_sells_more_than_one_trim_since_the_anchor(h):
    """Negative nets in the window: the floor keeps k <= a fresh trim, and k + net sold never
    passes floor(base x pct)."""
    for buy in (1, 3, 7):
        for sold in (0, 2, 5):
            rows = [("AAA", "BUY", buy, _at(date(2026, 12, 15)))]
            if sold:
                rows.append(("AAA", "SELL", sold, _at(date(2026, 12, 16))))
            got = _net(_trades(*rows), h)
            k = got["trim_shares"] or 0
            assert k <= fraction_trim_shares(h, _PCT)


def test_unknown_buy_count_restarts_the_window():
    df = _trades(("AAA", "SELL", 3, _at(date(2026, 12, 15))),
                 ("AAA", "BUY", float("nan"), _at(date(2026, 12, 16))))
    assert _net(df, 9)["state"] == fts.FRESH


# -- owner C2 Q2: an unreadable earlier SELL count holds, and says which sale ---------------------

def test_unknown_earlier_sell_count_holds_and_names_the_sale():
    df = _trades(("AAA", "SELL", float("nan"), _at(date(2026, 12, 16))))
    got = _net(df, 9)
    assert got["state"] == fts.DONE_UNKNOWN
    assert got["unknown_on"] == date(2026, 12, 16)
    c = _ctx(df)
    c.record(_DET, "AAA", None, _PCT, when=got["when"])
    line = fts.done_text(c.done)
    assert "Wed Dec 16" in line and "(the share count couldn't be read)" in line
    assert "Hold the rest." in line
    # the way to clear it names the real UI path (a trade can't be edited, only deleted + re-logged)
    assert "Delete that sale under 📒 Trade Journal → 📋 Trade History" in line


# -- sub-share sales ------------------------------------------------------------------------------

def test_sub_share_sale_is_fresh():
    df = _trades(("AAA", "SELL", 0.5, _at(date(2026, 12, 16))))
    assert _net(df, 11.5)["state"] == fts.FRESH


def test_sub_share_sales_that_sum_to_a_share_count():
    df = _trades(("AAA", "SELL", 0.5, _at(date(2026, 12, 15))),
                 ("AAA", "SELL", 0.6, _at(date(2026, 12, 16))))
    got = _net(df, 10.9)                       # base 12, target 3, k = floor(1.9) = 1
    assert got["state"] == fts.REST and got["trim_shares"] == 1


# -- splits ---------------------------------------------------------------------------------------

def test_a_sale_before_a_split_is_dropped_with_a_rider():
    df = _trades(("AAA", "SELL", 3, _at(date(2026, 12, 15))),
                 ("AAA", "SPLIT", 18, _at(date(2026, 12, 16))))
    got = _net(df, 18)
    assert got["state"] == fts.FRESH
    assert "before its Wed Dec 16 split" in (got["rider"] or "")


def test_a_sale_after_a_split_counts_from_the_split():
    df = _trades(("AAA", "SPLIT", 24, _at(date(2026, 12, 15))),
                 ("AAA", "SELL", 6, _at(date(2026, 12, 16))))
    got = _net(df, 18)                         # base 24, target 6
    assert got["state"] == fts.DONE and got["when"] == "since its Tue Dec 15 split"


def test_a_split_today_still_nets_todays_sale_as_c1_with_the_rider():
    # Opus round 1, finding 2: a split on today's session must not drop today's sale (FRESH)
    df = _trades(("AAA", "SELL", 3, _at(date(2026, 12, 15))),
                 ("AAA", "SPLIT", 200, _at(_TUE, 14)),
                 ("AAA", "SELL", 50, _at(_TUE)))
    c = _ctx(df)
    got = ftp.net(c, "AAA", 150, _PCT, _PEAK, _DET)
    c1 = fts.net(c, "AAA", 150, _PCT)
    assert c1["state"] == fts.DONE                 # 50 sold of a floor(200 x 25%) = 50 trim
    assert got["state"] == c1["state"] and got["trim_shares"] == c1["trim_shares"]
    assert "before its Tue Dec 22 split" in (got["rider"] or "")


# -- unread / undatable ---------------------------------------------------------------------------

def test_unread_journal_with_an_earlier_anchor_gets_the_since_rider():
    got = _net(None, 12, unread=True)
    assert got["state"] == fts.UNREAD
    assert got["rider"] == ("If you already sold AAA since its Mon Dec 14 peak, count those "
                            "shares toward this 25% trim and sell only the rest (the trade "
                            "journal couldn't be read to check).")


def test_undatable_row_for_the_name_keeps_the_card_with_the_rider():
    df = _trades(("AAA", "SELL", 3, "not-a-date"),
                 ("AAA", "SELL", 1, _at(date(2026, 12, 16))))
    got = _net(df, 11)
    assert got["state"] == fts.UNREAD and "since its Mon Dec 14 peak" in got["rider"]


def test_pace_read_of_no_journal_is_none():
    assert ftp.read(None, _TUE) is None


# -- time-context matrix --------------------------------------------------------------------------

def test_weekend_after_the_holiday_counts_sales_since_the_peak():
    sat = date(2026, 12, 26)                   # Fri 12-25 is a holiday; session = Thu 12-24
    df = _trades(("AAA", "SELL", 3, _at(date(2026, 12, 23))))
    got = _net(df, 9, anchor=date(2026, 12, 21), today=sat)
    assert got["state"] == fts.DONE and got["when"] == "since its Mon Dec 21 peak"


def test_weekend_same_window_sale_keeps_c1_wording():
    sat = date(2026, 12, 26)
    df = _trades(("AAA", "SELL", 3, _at(date(2026, 12, 24))))
    got = _net(df, 9, anchor=date(2026, 12, 21), today=sat)
    assert got["state"] == fts.DONE and got["when"] == ros.SINCE_LAST_SESSION


def test_dst_sunday_stamp_maps_to_the_et_friday():
    """2027-03-13T04:30Z is Fri 2027-03-12 23:30 ET: after a Wed 03-10 peak, so it counts. A
    stamp of 2027-03-10T03:30Z is Tue 03-09 22:30 ET: before the peak, so it doesn't."""
    mon = date(2027, 3, 15)
    peak = date(2027, 3, 10)
    inside = _trades(("AAA", "SELL", 3, "2027-03-13T04:30:00+00:00"))
    before = _trades(("AAA", "SELL", 3, "2027-03-10T03:30:00+00:00"))
    assert _net(inside, 9, anchor=peak, today=mon)["state"] == fts.DONE
    assert _net(before, 9, anchor=peak, today=mon)["state"] == fts.FRESH


# -- the held line --------------------------------------------------------------------------------

def test_held_line_names_the_window_and_how_the_trim_resets():
    c = fts.Ctx(sold={}, wired=True)
    c.record(_DET, "AAA", 3, _PCT, when="since its Mon Dec 14 peak")
    line = fts.done_text(c.done)
    assert line == ("Deterioration trim: no further trim on AAA: the 3 shares you sold since its "
                    "Mon Dec 14 peak cover the 25% trim. Hold the rest. A new high, or an add of "
                    "25% or more of the position, resets this trim.")


def test_held_line_without_a_per_entry_when_is_c1_unchanged():
    c = fts.Ctx(sold={}, wired=True)
    c.record(_DET, "AAA", 3, _PCT)
    assert fts.done_text(c.done) == ("Deterioration trim: no further trim on AAA today: the 3 "
                                     "shares you sold today cover today's 25% trim. Hold the "
                                     "rest.")


def test_profit_lock_cover_text_reads_the_window():
    # Opus FIX-FIRST round 1, finding 3: a held profit-lock card says what resets it
    assert fts.lock_done_text("AAA", 3, _LOCK, "since its Mon Dec 14 high close") == (
        f"The 3 shares of AAA you sold since its Mon Dec 14 high close cover the {_LOCK:.0f}% "
        "profit-lock trim: raise the stop on the rest. A new high close or a buy of AAA resets "
        "this trim.")


def test_profit_lock_unread_count_earlier_says_how_to_fix_it_and_what_resets_it():
    assert fts.lock_done_text("AAA", None, _LOCK, "on Wed Dec 16") == (
        "You sold AAA on Wed Dec 16 (the share count couldn't be read): no further profit-lock "
        "trim; raise the stop on the rest. Delete that sale under 📒 Trade Journal → 📋 Trade "
        "History and log it again with its share count, and the app sizes the rest. A new high "
        "close or a buy of AAA resets this trim.")


def test_profit_lock_c1_cover_text_is_unchanged():
    assert fts.lock_done_text("AAA", 3, _LOCK, ros.TODAY) == (
        f"The 3 shares of AAA you sold today cover today's {_LOCK:.0f}% profit-lock trim: raise "
        "the stop on the rest.")


# -- the email's "k more" map carries deterioration remainders only (Opus round 1, finding 1) -----

def test_rest_map_keeps_only_the_deterioration_remainder():
    c = fts.Ctx(sold={}, wired=True)
    c.record_rest("AAA", 2, _PL)
    assert c.rest == {}
    c.record_rest("AAA", 3, _DET)
    c.record_rest("AAA", 1, _PL)               # a later profit-lock never overwrites it
    assert c.rest == {"AAA": 3}


# -- arithmetic: parity and the never-more-than-fresh invariant -----------------------------------

@pytest.mark.parametrize("h", range(1, 41))
def test_settle_never_asks_for_more_than_a_fresh_trim(h):
    for s in (1, 1.5, 2, 3, 5, 8, 13):
        state, k, target = fts.settle_count(h, s, _PCT)
        k = k or 0
        assert k <= fraction_trim_shares(h, _PCT)
        assert k + s <= max(s, math.floor((h + s) * _PCT / 100)) + 1e-9


def test_settle_count_matches_c1_net():
    for h in (3, 9, 11, 17, 40):
        for s in (1.0, 2.0, 3.0, 6.0):
            c = fts.Ctx(sold={"AAA": s}, wired=True)
            c1 = fts.net(c, "AAA", h, _PCT)
            state, k, target = fts.settle_count(h, s, _PCT)
            assert (state, k, target) == (c1["state"], c1["trim_shares"], c1["target"])


# -- the memo term --------------------------------------------------------------------------------

def test_memo_term_moves_on_back_dated_sell_buy_and_split():
    base = _trades(("AAA", "SELL", 1, _at(date(2026, 12, 16))))
    t0 = ftp.memo_term(base, {"AAA"}, _TUE)
    for row in (("AAA", "SELL", 1, _at(date(2026, 9, 1))),
                ("AAA", "BUY", 2, _at(date(2026, 9, 1))),
                ("AAA", "SPLIT", 20, _at(date(2026, 9, 1)))):
        assert ftp.memo_term(pd.concat([base, _trades(row)]), {"AAA"}, _TUE) != t0


def test_memo_term_ignores_names_not_held_and_never_raises():
    base = _trades(("AAA", "SELL", 1, _at(date(2026, 12, 16))))
    other = pd.concat([base, _trades(("ZZZ", "SELL", 1, _at(date(2026, 12, 16))))])
    assert ftp.memo_term(base, {"AAA"}, _TUE) == ftp.memo_term(other, {"AAA"}, _TUE)
    assert ftp.memo_term(None, {"AAA"}, _TUE) == ("journal-unread",)
    assert ftp.memo_term("garbage", {"AAA"}, _TUE) == ("err",)


# -- anchors --------------------------------------------------------------------------------------

def _closes(vals, start="2026-12-07"):
    idx = pd.bdate_range(start, periods=len(vals), tz="America/New_York")
    return pd.Series(vals, index=idx, dtype=float)


def test_peak_session_is_the_first_bar_at_the_peak_close():
    """Adversarial check 2026-12-22: an equal close is not a new high, so the anchor is the FIRST
    bar at the max (as held_stop's hw_session, idxmax), and the "a new high resets" line stays
    true on a tie."""
    s = _closes([10, 12, 11, 12, 9])          # Mon 12-07 .. Fri 12-11; max 12 on Tue and Thu
    assert exit_advisor._peak_close(s, None, date(2026, 12, 7)) == 12.0
    assert exit_advisor._peak_session(s, None, date(2026, 12, 7)) == "2026-12-08"


def test_a_sale_between_two_equal_peak_closes_counts():
    """Tie at the max on Tue 12-08 and Thu 12-10, a sale on Wed 12-09: the anchor is Tue, so the
    sale counts (an equal close on Thu re-arms nothing)."""
    df = _trades(("AAA", "SELL", 3, _at(date(2026, 12, 9))))
    got = _net(df, 9, anchor=date(2026, 12, 8))
    assert got["state"] == fts.DONE


def test_peak_session_uses_the_same_bars_as_peak_close():
    s = _closes([20, 12, 11, 13, 9])
    since = date(2026, 12, 8)                  # the 20 on Mon is before the entry
    assert exit_advisor._peak_close(s, None, since) == 13.0
    assert exit_advisor._peak_session(s, None, since) == "2026-12-10"


def test_peak_session_is_none_when_peak_close_is_none():
    s = _closes([10, 11])
    assert exit_advisor._peak_close(s, None, date(2027, 1, 4)) is None
    assert exit_advisor._peak_session(s, None, date(2027, 1, 4)) is None


# -- option (c): the tier is the record -----------------------------------------------------------

def test_covered_trim_payloads_three_states():
    assert exit_signal_capture.covered_trim_payloads({}) is None
    assert exit_signal_capture.covered_trim_payloads({"fixed_trim_tier_rows": None}) is None
    assert exit_signal_capture.covered_trim_payloads({"fixed_trim_tier_rows": []}) == []
    row = {"ticker": "aaa", "price": 50.0, "dd_from_peak_pct": -18.0, "pnl_pct": 4.0,
           "below_ma_count": 2, "rel_strength": -6.0}
    got = exit_signal_capture.covered_trim_payloads({"fixed_trim_tier_rows": [row, "junk"]})
    assert got == [{**row, "ticker": "AAA"}]


def test_record_keeps_the_deterioration_payload_for_the_tier_row():
    c = fts.Ctx(sold={}, wired=True)
    payload = {"price": 50.0, "dd_from_peak_pct": -18.0, "pnl_pct": 4.0,
               "below_ma_count": 2, "rel_strength": -6.0, "peak_session": "2026-12-14"}
    c.record(_DET, "aaa", 3, _PCT, when="since its Mon Dec 14 peak", payload=payload)
    assert fts.tier_rows(c.done) == [{"ticker": "AAA", "price": 50.0, "dd_from_peak_pct": -18.0,
                                      "pnl_pct": 4.0, "below_ma_count": 2,
                                      "rel_strength": -6.0}]
    c2 = fts.Ctx(sold={}, wired=True)
    c2.record(_PL, "BBB", 3, _LOCK)
    assert fts.tier_rows(c2.done) == []        # profit-lock is not a deterioration tier


# -- adversarial check 2026-12-22: Phase 1 bugs ---------------------------------------------------

def test_missing_shares_column_reads_as_an_unread_journal_not_a_silent_hold():
    """A journal with no `shares` column can't be counted: the card stays with the since-rider,
    never DONE_UNKNOWN on every name (a book-wide silent hold)."""
    df = pd.DataFrame([{"ticker": "AAA", "action": "SELL", "price": 100.0,
                        "traded_at": _at(date(2026, 12, 16))}])
    assert ftp.read(df, _TUE) is None
    got = _net(df, 9)
    assert got["state"] == fts.UNREAD
    assert "since its Mon Dec 14 peak" in (got["rider"] or "")


def test_unknown_sell_count_then_a_buy_with_an_unknown_count_is_fresh():
    df = _trades(("AAA", "SELL", float("nan"), _at(date(2026, 12, 15))),
                 ("AAA", "BUY", float("nan"), _at(date(2026, 12, 16))))
    assert _net(df, 9)["state"] == fts.FRESH


def test_held_entry_from_an_earlier_session_is_labelled_rest_held():
    c = fts.Ctx(sold={}, wired=True)
    c.record(_DET, "AAA", 3, _PCT, when="since its Mon Dec 14 peak")
    c.record(_DET, "BBB", 3, _PCT)
    acts = {i["ticker"]: i["action"] for i in fts.hold_items(c.done)}
    assert acts["AAA"] == fts.HELD_ACTION == "TRIM — rest held"
    assert acts["BBB"] == fts.HOLD_ACTION == "TRIM — done today"


def test_c1_done_on_day_e_equals_c2_held_on_the_next_session():
    """Invariant: a trim covered by Monday's sale (C1 DONE Monday evening) is still covered on
    Tuesday (C2 held), not proposed again."""
    df = _trades(("AAA", "SELL", 3, _at(date(2026, 12, 21))))
    mon = _net(df, 9, today=date(2026, 12, 21))
    tue = _net(df, 9, today=_TUE)
    assert mon["state"] == fts.DONE and tue["state"] == fts.DONE

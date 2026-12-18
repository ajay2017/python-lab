"""Tests for stock_analyzer/debrief_unprompted.py and its wiring into the weekly
debrief (R7 C6, DebriefEnterNow cause 3; docs/plans/r7-failed-reads.md).

Calendar: Fri 2026-12-04, Mon 2026-12-07 (a debrief week is Mon 12-07 .. Sun
12-13); Thanksgiving Thu 2026-11-26 (closed); the DST Sunday is 2027-03-14
(EDT = UTC-4 from 02:00 that day, EST = UTC-5 before it). Fixture times are UTC.
"""
from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest

from stock_analyzer import constants
from stock_analyzer import debrief_entry_calls
from stock_analyzer import entry_call_action as eca
from stock_analyzer import trade_time
from stock_analyzer import debrief_advisor as da
from stock_analyzer import debrief_unprompted as dun

D = date.fromisoformat

pytestmark = pytest.mark.fast


def trades(*rows):
    """rows: (ticker, action, traded_at UTC ISO[, extra columns dict])."""
    out = []
    for i, row in enumerate(rows):
        t, a, ts = row[:3]
        rec = {"id": i + 1, "ticker": t, "action": a, "traded_at": ts}
        if len(row) > 3:
            rec.update(row[3])
        out.append(rec)
    return pd.DataFrame(out, columns=["id", "ticker", "action", "traded_at"]
                        + sorted({k for r in out for k in r} - {"id", "ticker", "action", "traded_at"}))


def calls(*rows):
    """rows: (ticker, rec_date, rec_type)."""
    return pd.DataFrame([{"ticker": t, "rec_date": d, "rec_type": ty}
                         for t, d, ty in rows],
                        columns=["ticker", "rec_date", "rec_type"])


def signals(*rows):
    """rows: (ticker, signal_date, signal_type)."""
    return pd.DataFrame([{"ticker": t, "signal_date": d, "signal_type": ty}
                         for t, d, ty in rows],
                        columns=["ticker", "signal_date", "signal_type"])


def events(*rows):
    """rows: (rec_type, ticker, fired_date[, candidates])."""
    return [{"rec_type": r[0], "ticker": r[1], "fired_date": r[2],
             "candidates": r[3] if len(r) > 3 else None} for r in rows]


SELL_LINE = ("Sold {t} with no protective signal or trim card on record "
             "(stop breaches aren't logged)")
NO_CALLS = calls()
NO_SIGS = signals()


def run(tr, cl=NO_CALLS, sg=NO_SIGS, **kw):
    kw.setdefault("exit_unavailable", False)
    kw.setdefault("rec_events", [])
    kw.setdefault("suppressions", [])      # a readable, empty gate-hold ledger
    return dun.unprompted(tr, cl, sg, **kw)


def buys_of(res):
    return [r["ticker"] for r in res["buys"]]


def sells_of(res):
    return [r["ticker"] for r in res["sells"]]


# ── BUYs ────────────────────────────────────────────────────────────────────

def test_unmatched_buy_gets_the_bullet():
    res = run(trades(("NVDA", "BUY", "2026-12-08T15:00:00+00:00")))
    assert buys_of(res) == ["NVDA"] and res["buys"][0]["date"] == "2026-12-08"
    assert dun.lines(res) == [
        dun.HEADER, "• Bought NVDA with no app entry call in the days before."]


def test_monday_buy_against_a_friday_call_is_carried_over_the_weekend():
    # Fri call; window = Fri + 2 sessions = Tue. Mon is inside it.
    res = run(trades(("NVDA", "BUY", "2026-12-07T15:00:00+00:00")),
              calls(("NVDA", "2026-12-04", "enter_now")))
    assert res["buys"] == [] and res["buys_checked"] is True
    assert dun.lines(res) == []


def test_any_call_on_or_before_the_buy_skips_the_name_even_past_the_acted_window():
    # Mon call, Thu buy: past the 2-session window, but the app DID call it and the
    # entry block narrates that as "not acted on" -- never "no app entry call"
    cl = calls(("NVDA", "2026-12-07", "new_pick"))
    assert run(trades(("NVDA", "BUY", "2026-12-10T15:00:00+00:00")), cl)["buys"] == []
    # last week's call (still in the frame) skips a Monday buy too
    cl2 = calls(("AMD", "2026-12-01", "enter_now"))
    assert run(trades(("AMD", "BUY", "2026-12-07T15:00:00+00:00")), cl2)["buys"] == []
    # a call dated AFTER the buy does not
    cl3 = calls(("MU", "2026-12-09", "new_pick"))
    assert buys_of(run(trades(("MU", "BUY", "2026-12-08T15:00:00+00:00")), cl3)) == ["MU"]


def test_buy_before_the_call_is_unprompted():
    res = run(trades(("NVDA", "BUY", "2026-12-03T15:00:00+00:00")),
              calls(("NVDA", "2026-12-04", "new_pick")))
    assert buys_of(res) == ["NVDA"]


def test_only_entry_call_types_count_and_buy_candidate_is_not_a_call():
    res = run(trades(("NVDA", "BUY", "2026-12-08T15:00:00+00:00")),
              calls(("NVDA", "2026-12-08", "buy_candidate")))
    assert buys_of(res) == ["NVDA"]
    for rec_type in ("new_pick", "add_winner", "enter_now"):
        ok = run(trades(("NVDA", "BUY", "2026-12-08T15:00:00+00:00")),
                 calls(("NVDA", "2026-12-08", rec_type)))
        assert ok["buys"] == [], rec_type


def test_a_call_on_another_name_does_not_cover_the_buy():
    res = run(trades(("NVDA", "BUY", "2026-12-08T15:00:00+00:00")),
              calls(("AMD", "2026-12-08", "new_pick")))
    assert buys_of(res) == ["NVDA"]


def test_unreadable_calls_never_make_a_claim():
    tr = trades(("NVDA", "BUY", "2026-12-08T15:00:00+00:00"))
    for bad in (None, pd.DataFrame({"x": [1]})):
        res = run(tr, bad)
        assert res["buys"] == [] and res["buys_checked"] is False
        assert dun.lines(res) == []
    # a name with an undated call is not claimed either
    res = run(tr, calls(("NVDA", None, "new_pick")))
    assert res["buys"] == []


def test_one_bullet_per_name_at_its_earliest_unprompted_date():
    res = run(trades(("NVDA", "BUY", "2026-12-10T15:00:00+00:00"),
                     ("NVDA", "BUY", "2026-12-08T15:00:00+00:00")))
    assert [(r["ticker"], r["date"]) for r in res["buys"]] == [("NVDA", "2026-12-08")]


# ── SELLs ───────────────────────────────────────────────────────────────────

def test_sell_with_a_signal_inside_the_window_gets_no_bullet():
    res = run(trades(("TSLA", "SELL", "2026-12-09T15:00:00+00:00")),
              sg=signals(("TSLA", "2026-12-07", "TRIM")))
    assert res["sells"] == [] and res["sells_checked"] is True
    assert dun.lines(res) == []


def test_sell_without_a_signal_gets_the_bullet():
    res = run(trades(("TSLA", "SELL", "2026-12-09T15:00:00+00:00")))
    assert sells_of(res) == ["TSLA"]
    assert dun.lines(res) == [
        dun.HEADER, "• " + SELL_LINE.format(t="TSLA") + "."]


def test_the_window_is_the_constant_inclusive_both_ends_and_signal_day_counts():
    n = constants.EXIT_SIGNAL_ACT_WINDOW_DAYS
    assert n == 7                                    # the dates below assume it
    sell = "2026-12-14T15:00:00+00:00"               # Mon 12-14
    def one(sig_date):
        return run(trades(("TSLA", "SELL", sell)),
                   sg=signals(("TSLA", sig_date, "WATCH")))
    assert one("2026-12-07")["sells"] == []          # exactly N days before
    assert sells_of(one("2026-12-06")) == ["TSLA"]   # N + 1 days before
    assert one("2026-12-14")["sells"] == []          # the sell day itself
    assert sells_of(one("2026-12-15")) == ["TSLA"]   # after the sale is not a prompt


def test_a_signal_on_another_name_does_not_cover_the_sell():
    res = run(trades(("TSLA", "SELL", "2026-12-09T15:00:00+00:00")),
              sg=signals(("AMD", "2026-12-09", "EXIT")))
    assert sells_of(res) == ["TSLA"]


def test_unavailable_history_says_couldnt_check_never_none():
    tr = trades(("TSLA", "SELL", "2026-12-09T15:00:00+00:00"))
    res = run(tr, sg=None, exit_unavailable=True)
    assert res["sells"] == [] and res["sells_checked"] is False
    assert res["exit_unavailable"] is True and res["n_sells"] == 1
    out = dun.lines(res)
    assert out == [dun.HEADER,
                   "• couldn't check sells: protective-signal history unreadable."]
    assert not any("Sold" in x or "none" in x.lower() for x in out)


def test_the_flag_wins_over_a_supplied_frame():
    res = run(trades(("TSLA", "SELL", "2026-12-09T15:00:00+00:00")),
              sg=signals(("TSLA", "2026-12-09", "EXIT")), exit_unavailable=True)
    assert res["sells_checked"] is False and res["exit_unavailable"] is True
    assert dun.EXIT_UNAVAILABLE_LINE in " ".join(dun.lines(res))


def test_unavailable_with_no_sell_this_week_adds_no_line():
    res = run(trades(("NVDA", "BUY", "2026-12-08T15:00:00+00:00")),
              cl=calls(("NVDA", "2026-12-08", "new_pick")),
              sg=None, exit_unavailable=True)
    assert res["n_sells"] == 0 and dun.lines(res) == []


def test_frame_not_supplied_is_not_judged_and_not_called_unavailable():
    res = run(trades(("TSLA", "SELL", "2026-12-09T15:00:00+00:00")), sg=None)
    assert res["sells"] == [] and res["sells_checked"] is False
    assert res["exit_unavailable"] is False
    assert dun.lines(res) == []        # the legacy 'not supplied' note lives in debrief_advisor


def test_unreadable_signal_frame_reads_as_unavailable():
    res = run(trades(("TSLA", "SELL", "2026-12-09T15:00:00+00:00")),
              sg=pd.DataFrame({"x": [1]}))
    assert res["exit_unavailable"] is True and res["sells"] == []
    assert dun.EXIT_UNAVAILABLE_LINE in " ".join(dun.lines(res))


def test_sell_whose_window_starts_before_the_loaded_history_is_not_claimed():
    # history known from Mon 12-07; a Wed 12-09 sale looks back to Wed 12-02
    res = run(trades(("TSLA", "SELL", "2026-12-09T15:00:00+00:00"),
                     ("AMD", "SELL", "2026-12-14T15:00:00+00:00")),
              exit_covered_from=D("2026-12-07"))
    assert sells_of(res) == ["AMD"]                  # window starts 12-07: covered
    assert res["sells_unchecked"] == ["TSLA"]
    out = dun.lines(res)
    assert "• " + SELL_LINE.format(t="AMD") + "." in out
    assert any("couldn't check the sale of TSLA" in x for x in out)


def test_a_signal_row_with_an_unreadable_date_is_not_read_as_none():
    res = run(trades(("TSLA", "SELL", "2026-12-09T15:00:00+00:00")),
              sg=signals(("TSLA", None, "TRIM")))
    assert res["sells"] == [] and res["sells_unreadable"] == ["TSLA"]
    assert res["sells_unchecked"] == []
    out = " ".join(dun.lines(res))
    assert "couldn't check the sale of TSLA against the app's signals." in out
    assert "reach back" not in out


# ── time context ────────────────────────────────────────────────────────────

def test_dst_sunday_week_uses_the_et_day_not_a_fixed_offset():
    # Mon 2027-03-15 00:30 EDT = 04:30Z. Under a fixed UTC-5 it would read as
    # Sun 03-14 23:30, a day BEFORE the call, and look unprompted.
    cl = calls(("NVDA", "2027-03-15", "enter_now"))
    res = run(trades(("NVDA", "BUY", "2027-03-15T04:30:00+00:00")), cl)
    assert res["buys"] == []
    # the call is Fri before the DST Sunday; Tue 03-16 20:00 EDT (= Wed 00:00Z) is
    # its last window day, Wed 03-17 20:00 EDT is past it
    ev = events(("diversify_add", "AMD", "2027-03-12"))
    assert run(trades(("AMD", "BUY", "2027-03-17T00:00:00+00:00")), rec_events=ev)["buys"] == []
    assert buys_of(run(trades(("AMD", "BUY", "2027-03-18T00:00:00+00:00")),
                       rec_events=ev)) == ["AMD"]


def test_dst_sunday_week_for_a_sell_window():
    # Sell Mon 2027-03-15 00:30 EDT (04:30Z); a signal dated Sun 03-14 counts.
    res = run(trades(("TSLA", "SELL", "2027-03-15T04:30:00+00:00")),
              sg=signals(("TSLA", "2027-03-14", "TRIM")))
    assert res["sells"] == []
    # a signal dated Mon 03-15 also counts (same ET day); Tue 03-16 does not
    assert run(trades(("TSLA", "SELL", "2027-03-15T04:30:00+00:00")),
               sg=signals(("TSLA", "2027-03-15", "TRIM")))["sells"] == []
    assert sells_of(run(trades(("TSLA", "SELL", "2027-03-15T04:30:00+00:00")),
                        sg=signals(("TSLA", "2027-03-16", "TRIM")))) == ["TSLA"]


def test_thanksgiving_week_window_skips_the_closed_day():
    assert "2026-11-26" in constants.NYSE_HOLIDAYS
    ev = events(("diversify_add", "NVDA", "2026-11-25"))   # Wed; Thu closed, Fri=1, Mon=2
    assert run(trades(("NVDA", "BUY", "2026-11-30T15:00:00+00:00")), rec_events=ev)["buys"] == []
    assert buys_of(run(trades(("NVDA", "BUY", "2026-12-01T15:00:00+00:00")),
                       rec_events=ev)) == ["NVDA"]


def test_buy_logged_late_in_the_evening_et_day_before_the_call_is_unprompted():
    # Mon 12-07 22:00 EST = Tue 12-08 03:00Z. ET day Mon is BEFORE the Tue call;
    # reading the UTC date would have matched it.
    res = run(trades(("NVDA", "BUY", "2026-12-08T03:00:00+00:00")),
              calls(("NVDA", "2026-12-08", "new_pick")))
    assert buys_of(res) == ["NVDA"] and res["buys"][0]["date"] == "2026-12-07"


def test_buy_logged_late_in_the_evening_on_the_last_window_day_still_matches():
    # add card Mon 12-07, window_end Wed 12-09; Wed 20:00 EST = Thu 01:00Z (UTC date
    # Thu would have fallen outside the window); Thu 20:00 EST is outside it
    ev = events(("diversify_add", "NVDA", "2026-12-07"))
    assert run(trades(("NVDA", "BUY", "2026-12-10T01:00:00+00:00")), rec_events=ev)["buys"] == []
    assert buys_of(run(trades(("NVDA", "BUY", "2026-12-11T01:00:00+00:00")),
                       rec_events=ev)) == ["NVDA"]


def test_sell_logged_late_in_the_evening_before_the_signal_is_unprompted():
    # Mon 12-07 20:00 EST = Tue 12-08 01:00Z; the signal is dated Tue 12-08, i.e.
    # AFTER the ET sale (the UTC date would have called it the same day)
    res = run(trades(("TSLA", "SELL", "2026-12-08T01:00:00+00:00")),
              sg=signals(("TSLA", "2026-12-08", "EXIT")))
    assert sells_of(res) == ["TSLA"] and res["sells"][0]["date"] == "2026-12-07"


def test_sell_logged_late_in_the_evening_keeps_a_signal_exactly_n_days_back():
    # Mon 12-14 20:00 EST = Tue 12-15 01:00Z; a signal dated 12-07 is 7 ET days
    # back (the UTC date 12-15 would be 8 days and miss it)
    res = run(trades(("TSLA", "SELL", "2026-12-15T01:00:00+00:00")),
              sg=signals(("TSLA", "2026-12-07", "WATCH")))
    assert res["sells"] == []


def test_imported_midnight_utc_row_is_re_anchored_like_the_acted_rule():
    # an RH-import row stored at midnight UTC is the ET trade day itself, not the
    # evening before (trade_time.normalize_traded_at, the same as the acted rule)
    tr = pd.DataFrame([{"id": 1, "ticker": "NVDA", "action": "BUY",
                        "traded_at": "2026-12-08T00:00:00+00:00",
                        "notes": trade_time.NOTE_CSV_IMPORT, "broker_txn_id": None}])
    res = run(tr, calls(("NVDA", "2026-12-08", "new_pick")))
    assert res["buys"] == []


# ── wording: the suffix, and "against" ──────────────────────────────────────

def test_suffix_only_when_a_buy_call_on_the_name_is_dated_in_the_week():
    ws, we = D("2026-12-07"), D("2026-12-13")
    sell = trades(("NVDA", "SELL", "2026-12-10T15:00:00+00:00"))
    inweek = run(sell, calls(("NVDA", "2026-12-08", "new_pick")),
                 week_start=ws, week_ending=we)
    assert dun.lines(inweek) == [
        dun.HEADER,
        "• " + SELL_LINE.format(t="NVDA") + "; the app's last call on it "
        "this week was a buy."]
    # a call from the week before is not "this week's"
    prior = run(sell, calls(("NVDA", "2026-12-01", "new_pick")),
                week_start=ws, week_ending=we)
    assert dun.lines(prior) == [dun.HEADER, "• " + SELL_LINE.format(t="NVDA") + "."]
    # a buy_candidate is not a call
    cand = run(sell, calls(("NVDA", "2026-12-08", "buy_candidate")),
               week_start=ws, week_ending=we)
    assert "buy" not in " ".join(dun.lines(cand)).replace("Bought", "")


def test_suffix_also_reads_true_on_a_buy_when_a_later_call_is_in_the_week():
    ws, we = D("2026-12-07"), D("2026-12-13")
    res = run(trades(("NVDA", "BUY", "2026-12-08T15:00:00+00:00")),
              calls(("NVDA", "2026-12-10", "enter_now")), week_start=ws, week_ending=we)
    assert dun.lines(res) == [
        dun.HEADER,
        "• Bought NVDA with no app entry call in the days before; the app's last "
        "call on it this week was a buy."]


def test_the_word_against_is_never_written():
    ws, we = D("2026-12-07"), D("2026-12-13")
    res = run(trades(("NVDA", "SELL", "2026-12-10T15:00:00+00:00"),
                     ("AMD", "BUY", "2026-12-10T15:00:00+00:00")),
              calls(("NVDA", "2026-12-08", "new_pick"), ("AMD", "2026-12-12", "new_pick")),
              week_start=ws, week_ending=we)
    text = " ".join(dun.lines(res) + [dun.prompt_line(res)])
    assert "against" not in text.lower()


def test_prompt_line_names_the_trades_and_is_none_when_there_are_none():
    res = run(trades(("NVDA", "BUY", "2026-12-08T15:00:00+00:00"),
                     ("TSLA", "SELL", "2026-12-09T15:00:00+00:00")))
    line = dun.prompt_line(res)
    assert "bought NVDA" in line and "sold TSLA" in line
    assert dun.prompt_line(run(trades())) is None
    assert dun.prompt_line(None) is None


def test_no_dollar_or_bold_markup_in_any_line():
    res = run(trades(("NVDA", "BUY", "2026-12-08T15:00:00+00:00"),
                     ("TSLA", "SELL", "2026-12-09T15:00:00+00:00")),
              sg=None, exit_unavailable=True, exit_covered_from=D("2026-12-20"))
    for x in dun.lines(res) + [dun.FAILED_LINE]:
        assert "$" not in x and "**" not in x


def test_none_and_unreadable_trades_judge_nothing():
    for bad in (None, pd.DataFrame({"x": [1]}), "nope"):
        res = dun.unprompted(bad, NO_CALLS, NO_SIGS, exit_unavailable=False)
        assert res["buys"] == [] and res["sells"] == [] and dun.lines(res) == []


def test_failed_marker_renders_one_line():
    assert dun.lines({"failed": True}) == [dun.HEADER, f"• {dun.FAILED_LINE}."]
    assert dun.lines(None) == []


# ── the debrief wiring ──────────────────────────────────────────────────────

WEEK_END = D("2026-12-13")     # Mon 12-07 .. Sun 12-13


def _pkg(tr, cl=NO_CALLS, sg=NO_SIGS, **kw):
    kw.setdefault("rec_events", [])
    kw.setdefault("suppressions", [])      # a readable, empty gate-hold ledger
    return da.build_debrief_package(WEEK_END, None, cl, tr, exit_signals_df=sg, **kw)


def test_default_package_is_unchanged_without_the_opt_in():
    pkg = _pkg(trades(("NVDA", "BUY", "2026-12-08T15:00:00+00:00")))
    assert pkg["unprompted"] is None


def test_package_carries_the_check_when_opted_in():
    tr = trades(("NVDA", "BUY", "2026-12-08T15:00:00+00:00"),
                ("TSLA", "SELL", "2026-12-09T15:00:00+00:00"))
    pkg = _pkg(tr, unprompted_check=True,
               exit_signals_from=da.exit_signals_covered_from(D("2026-12-07")))
    assert buys_of(pkg["unprompted"]) == ["NVDA"]
    assert sells_of(pkg["unprompted"]) == ["TSLA"]


def test_sells_are_not_claimed_when_the_load_only_reaches_the_weeks_first_day():
    # default coverage = the week's first day (what signal_days_back loads)
    pkg = _pkg(trades(("TSLA", "SELL", "2026-12-09T15:00:00+00:00")),
               unprompted_check=True)
    assert pkg["unprompted"]["sells"] == []
    assert pkg["unprompted"]["sells_unchecked"] == ["TSLA"]


def test_trades_outside_the_et_week_are_ignored():
    # Sun 12-06 22:00 EST = Mon 12-07 03:00Z is the PRIOR week; Sun 12-13 20:00 EST
    # = Mon 12-14 01:00Z is still this one
    pkg = _pkg(trades(("AAA", "BUY", "2026-12-07T03:00:00+00:00"),
                      ("BBB", "BUY", "2026-12-14T01:00:00+00:00")),
               unprompted_check=True)
    assert buys_of(pkg["unprompted"]) == ["BBB"]


def test_failed_recs_read_does_not_judge_buys():
    pkg = _pkg(trades(("NVDA", "BUY", "2026-12-08T15:00:00+00:00")),
               cl=None, recs_unavailable=True, unprompted_check=True)
    assert pkg["unprompted"]["buys"] == [] and pkg["unprompted"]["buys_checked"] is False


def test_failed_protective_read_discloses_in_the_package():
    pkg = _pkg(trades(("TSLA", "SELL", "2026-12-09T15:00:00+00:00")),
               sg=None, exit_signals_unavailable=True, unprompted_check=True)
    assert pkg["unprompted"]["exit_unavailable"] is True
    assert dun.EXIT_UNAVAILABLE_LINE in " ".join(dun.lines(pkg["unprompted"]))


def test_a_raising_check_is_disclosed_not_dropped(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(da._dun, "unprompted", boom)
    pkg = _pkg(trades(("NVDA", "BUY", "2026-12-08T15:00:00+00:00")), unprompted_check=True)
    assert pkg["unprompted"] == {"failed": True}


def test_exit_signal_lookback_helpers_extend_signal_days_back_by_the_window():
    ws, today = D("2026-12-07"), D("2026-12-13")
    assert da.signal_days_back(today, ws) == 7
    assert da.exit_signal_days_back(today, ws) == 7 + constants.EXIT_SIGNAL_ACT_WINDOW_DAYS
    # the frame loaded that far back reaches exactly this date
    reach = today.toordinal() - da.exit_signal_days_back(today, ws)
    assert D("2026-12-07").fromordinal(reach) == da.exit_signals_covered_from(ws)


_RAW = ("**What happened**\nFacts text.\n\n**Decisions you made**\nDecisions text.\n\n"
        "**Patterns this week**\nPatterns text.\n\n**One thing to watch**\nWatch text.")


def _generate(pkg, monkeypatch):
    seen = {}

    def fake_complete(role, **kw):
        seen["prompt"] = kw["messages"][0]["content"]
        return SimpleNamespace(ok=True, text=_RAW, truncated=False)
    monkeypatch.setattr(da.llm, "complete", fake_complete)
    pkg = dict(pkg, narratable=True)
    return da.generate_debrief(pkg, "key"), seen["prompt"]


def test_generated_debrief_leads_with_the_app_written_bullets_and_tells_the_model(monkeypatch):
    tr = trades(("NVDA", "BUY", "2026-12-08T15:00:00+00:00"),
                ("TSLA", "SELL", "2026-12-09T15:00:00+00:00"))
    pkg = _pkg(tr, cl=calls(("TSLA", "2026-12-08", "new_pick")), unprompted_check=True,
               exit_signals_from=da.exit_signals_covered_from(D("2026-12-07")))
    result, prompt = _generate(pkg, monkeypatch)
    dec = result["section_decisions"]
    assert "• Bought NVDA with no app entry call in the days before." in dec
    assert ("• " + SELL_LINE.format(t="TSLA") + "; the app's last call on it "
            "this week was a buy.") in dec
    assert dec.index(dun.HEADER) < dec.index("Decisions text.")
    assert da.AI_DECISIONS_HEADING in dec
    assert "Trades made with no app signal or trim card on record this week (bought NVDA; sold TSLA)" in prompt
    assert "against" not in dec.lower()


def test_generated_debrief_carries_the_couldnt_check_line(monkeypatch):
    pkg = _pkg(trades(("TSLA", "SELL", "2026-12-09T15:00:00+00:00")),
               sg=None, exit_signals_unavailable=True, unprompted_check=True)
    result, _prompt = _generate(pkg, monkeypatch)
    assert "• couldn't check sells: protective-signal history unreadable." \
        in result["section_decisions"]
    assert da.PROTECTIVE_UNAVAILABLE_NOTE in result["section_decisions"]


def test_generated_debrief_without_the_opt_in_is_unchanged(monkeypatch):
    pkg = _pkg(trades(("NVDA", "BUY", "2026-12-08T15:00:00+00:00")))
    result, prompt = _generate(pkg, monkeypatch)
    assert dun.HEADER not in result["section_decisions"]
    assert "trim card on record" not in prompt


# ── owner-tagged trades are never bulleted ──────────────────────────────────

@pytest.mark.parametrize("tag", ["STOP_HIT", "REBAL_TRIM", "REBALANCE", "TAX_HARVEST",
                                 "RECOMMENDATION", "WATCHLIST_ENTRY", "DIVERSIFY_ADD",
                                 "tax_harvest", " stop_hit "])
def test_a_trade_tagged_as_prompted_is_never_bulleted(tag):
    res = run(trades(("TSLA", "SELL", "2026-12-09T15:00:00+00:00", {"trigger_type": tag}),
                     ("NVDA", "BUY", "2026-12-09T15:00:00+00:00", {"trigger_type": tag})))
    assert res["buys"] == [] and res["sells"] == []
    assert res["n_buys"] == 0 and res["n_sells"] == 0
    assert dun.lines(res) == []


@pytest.mark.parametrize("tag", ["MANUAL", "manual", "", None, float("nan")])
def test_manual_or_blank_trigger_is_still_bulleted(tag):
    res = run(trades(("TSLA", "SELL", "2026-12-09T15:00:00+00:00", {"trigger_type": tag})))
    assert sells_of(res) == ["TSLA"]


def test_followed_signal_yes_is_prompted_but_no_discretionary_blank_are_not():
    for v, bulleted in (("yes", False), (" YES", False), (True, False),
                        ("no", True), ("discretionary", True), ("", True), (None, True),
                        (False, True)):
        res = run(trades(("NVDA", "BUY", "2026-12-09T15:00:00+00:00", {"followed_signal": v})))
        assert bool(res["buys"]) is bulleted, v


def test_a_tagged_sale_does_not_trigger_the_couldnt_check_lines():
    res = run(trades(("TSLA", "SELL", "2026-12-09T15:00:00+00:00", {"trigger_type": "STOP_HIT"})),
              sg=None, exit_unavailable=True, rec_events=None)
    assert dun.lines(res) == []


# ── rec_events: trim / concentration / add cards ────────────────────────────

SELL_D = "2026-12-10T15:00:00+00:00"        # Thu 12-10


@pytest.mark.parametrize("rec_type", ["rebal_trim", "beta_trim", "single_name_concentration"])
def test_a_sell_ask_card_on_the_name_in_the_window_is_a_sell_call(rec_type):
    ev = events((rec_type, "TSLA", "2026-12-08"))
    assert run(trades(("TSLA", "SELL", SELL_D)), rec_events=ev)["sells"] == []


def test_a_sector_card_names_every_candidate_not_just_its_first_ticker():
    ev = events(("sector_concentration", "AAA", "2026-12-08", ["AAA", "TSLA", "ZZZ"]))
    for tk in ("AAA", "TSLA", "ZZZ"):
        assert run(trades((tk, "SELL", SELL_D)), rec_events=ev)["sells"] == [], tk
    assert sells_of(run(trades(("OTHER", "SELL", SELL_D)), rec_events=ev)) == ["OTHER"]


def test_candidates_stored_as_json_text_are_read():
    ev = events(("sector_concentration", "AAA", "2026-12-08", '["AAA", "TSLA"]'))
    assert run(trades(("TSLA", "SELL", SELL_D)), rec_events=ev)["sells"] == []


def test_a_card_outside_the_window_after_the_sale_or_on_another_name_is_not_a_call():
    for ev in (events(("rebal_trim", "TSLA", "2026-12-02")),    # 8 days before
               events(("rebal_trim", "TSLA", "2026-12-11")),    # after the sale
               events(("rebal_trim", "AMD", "2026-12-09")),     # another name
               events(("diversify_add", "TSLA", "2026-12-09"))):  # an add is not a sell ask
        assert sells_of(run(trades(("TSLA", "SELL", SELL_D)), rec_events=ev)) == ["TSLA"], ev
    # exactly N days before still counts
    assert run(trades(("TSLA", "SELL", SELL_D)),
               rec_events=events(("rebal_trim", "TSLA", "2026-12-03")))["sells"] == []


def test_a_diversify_add_card_in_the_window_is_a_buy_call_and_a_trim_card_is_not():
    buy = trades(("NVDA", "BUY", "2026-12-09T15:00:00+00:00"))
    assert run(buy, rec_events=events(("diversify_add", "NVDA", "2026-12-08")))["buys"] == []
    assert buys_of(run(buy, rec_events=events(("rebal_trim", "NVDA", "2026-12-08")))) == ["NVDA"]


def test_a_diversify_add_card_names_every_candidate_not_just_its_first_ticker():
    buy = trades(("BBB", "BUY", "2026-12-09T15:00:00+00:00"))
    for cands in (["AAA", "BBB"], '["AAA","BBB"]'):
        ev = events(("diversify_add", "AAA", "2026-12-08", cands))
        assert run(buy, rec_events=ev)["buys"] == [], cands
    # a name that is not listed is still unprompted
    ev = events(("diversify_add", "AAA", "2026-12-08", ["AAA", "CCC"]))
    assert buys_of(run(buy, rec_events=ev)) == ["BBB"]


def test_an_add_card_reaches_back_to_the_recs_load_start_like_an_entry_call():
    # week Mon 12-07: recs_load_start = Mon 11-30. Buy Tue 12-08; a card fired Tue
    # 12-01 is 3+ trading days before (outside the acted window) but is on an entry
    # call's reach, so it prompts the buy too.
    lo = debrief_entry_calls.recs_load_start(WS)
    assert lo == D("2026-11-30")
    buy = trades(("NVDA", "BUY", "2026-12-08T15:00:00+00:00"))
    ev = events(("diversify_add", "NVDA", "2026-12-01"))
    assert eca.window_end(D("2026-12-01"), None) < D("2026-12-08")
    assert run(buy, rec_events=ev, week_start=WS, week_ending=WE)["buys"] == []
    # exactly on recs_load_start still counts; the day before it does not
    ev_lo = events(("diversify_add", "NVDA", lo.isoformat()))
    assert run(buy, rec_events=ev_lo, week_start=WS, week_ending=WE)["buys"] == []
    ev_before = events(("diversify_add", "NVDA", (lo - timedelta(days=1)).isoformat()))
    assert buys_of(run(buy, rec_events=ev_before, week_start=WS, week_ending=WE)) == ["NVDA"]
    # a card dated after the buy never prompts it
    ev_after = events(("diversify_add", "NVDA", "2026-12-09"))
    assert buys_of(run(buy, rec_events=ev_after, week_start=WS, week_ending=WE)) == ["NVDA"]


def test_without_a_week_start_an_add_card_falls_back_to_the_acted_window():
    buy = trades(("NVDA", "BUY", "2026-12-08T15:00:00+00:00"))
    ev = events(("diversify_add", "NVDA", "2026-12-01"))     # outside the acted window
    assert buys_of(run(buy, rec_events=ev)) == ["NVDA"]
    assert buys_of(run(buy, rec_events=ev, week_start="not a date")) == ["NVDA"]
    # a card inside the acted window still prompts
    ev_in = events(("diversify_add", "NVDA", "2026-12-07"))
    assert run(buy, rec_events=ev_in)["buys"] == []


def test_rec_events_accept_a_frame_too():
    ev = pd.DataFrame(events(("rebal_trim", "TSLA", "2026-12-08")))
    assert run(trades(("TSLA", "SELL", SELL_D)), rec_events=ev)["sells"] == []


def test_unreadable_rec_events_judge_neither_side_and_say_so():
    tr = trades(("TSLA", "SELL", SELL_D), ("NVDA", "BUY", SELL_D))
    for bad in (None, "nope", pd.DataFrame({"x": [1]})):
        res = run(tr, rec_events=bad)
        assert res["buys"] == [] and res["sells"] == [], bad
        assert res["events_unavailable"] is True
        out = dun.lines(res)
        assert "• couldn't check sells against trim cards: trim-card history unreadable." in out
        assert "• couldn't check buys against add cards: card history unreadable." in out
        assert not any("Bought" in x or "Sold" in x for x in out)


def test_unreadable_rec_events_with_no_trade_of_a_side_add_no_line_for_it():
    res = run(trades(("TSLA", "SELL", SELL_D)), rec_events=None)
    assert dun.lines(res) == [dun.HEADER, f"• {dun.EVENTS_SELLS_LINE}."]


def test_a_card_with_an_unreadable_date_is_not_read_as_none():
    ev = events(("rebal_trim", "TSLA", None))
    res = run(trades(("TSLA", "SELL", SELL_D)), rec_events=ev)
    assert res["sells"] == [] and res["sells_unreadable"] == ["TSLA"]


def test_default_rec_events_is_unreadable_never_empty():
    res = dun.unprompted(trades(("TSLA", "SELL", SELL_D)), NO_CALLS, NO_SIGS)
    assert res["events_unavailable"] is True and res["sells"] == []


# ── the suffix claims an order ──────────────────────────────────────────────

WS, WE = D("2026-12-07"), D("2026-12-13")
SUFFIXED = "; the app's last call on it this week was a buy"


def _line(res):
    return dun.lines(res)[1]


def test_suffix_needs_the_call_strictly_later_than_the_latest_sell_signal_or_card():
    sell = trades(("TSLA", "SELL", "2026-12-11T15:00:00+00:00"))        # Fri
    call_tue = calls(("TSLA", "2026-12-08", "new_pick"))
    # call Tue, a TRIM signal Wed (inside the window, so no bullet at all)
    assert run(sell, call_tue, signals(("TSLA", "2026-12-09", "TRIM")),
               week_start=WS, week_ending=WE)["sells"] == []
    # signal BEFORE the window but in the week cannot exist for a Fri sale (7 days); use a
    # signal AFTER the sale instead (Sat 12-12): the call is older than it -> no suffix
    res = run(sell, call_tue, signals(("TSLA", "2026-12-12", "TRIM")),
              week_start=WS, week_ending=WE)
    assert sells_of(res) == ["TSLA"] and SUFFIXED not in _line(res)
    # a call dated AFTER that signal -> suffix
    res = run(sell, calls(("TSLA", "2026-12-12", "enter_now")),
              signals(("TSLA", "2026-12-12", "TRIM")), week_start=WS, week_ending=WE)
    assert SUFFIXED not in _line(res)        # same-day: can't be ordered -> no claim
    # one day later than the signal -> suffix
    res = run(sell, calls(("TSLA", "2026-12-13", "enter_now")),
              signals(("TSLA", "2026-12-12", "TRIM")), week_start=WS, week_ending=WE)
    assert SUFFIXED in _line(res)
    # a sell card later than the call -> no suffix; earlier than it -> suffix
    res = run(sell, call_tue, rec_events=events(("rebal_trim", "TSLA", "2026-12-12")),
              week_start=WS, week_ending=WE)
    assert SUFFIXED not in _line(res)
    res = run(sell, calls(("TSLA", "2026-12-13", "new_pick")),
              rec_events=events(("rebal_trim", "TSLA", "2026-12-12")),
              week_start=WS, week_ending=WE)
    assert SUFFIXED in _line(res)


def test_no_suffix_when_an_input_behind_the_order_was_not_read():
    sell = trades(("TSLA", "SELL", "2026-12-11T15:00:00+00:00"))
    cl = calls(("TSLA", "2026-12-08", "new_pick"))
    assert SUFFIXED in _line(run(sell, cl, week_start=WS, week_ending=WE))   # all read
    # a buy: exit frame not supplied -> the buy is still judged but no order is claimed
    buy = trades(("NVDA", "BUY", "2026-12-08T15:00:00+00:00"))
    later = calls(("NVDA", "2026-12-10", "enter_now"))
    res = dun.unprompted(buy, later, None, rec_events=[], week_start=WS, week_ending=WE)
    assert buys_of(res) == ["NVDA"] and SUFFIXED not in _line(res)
    res = dun.unprompted(buy, later, NO_SIGS, rec_events=[], week_start=WS, week_ending=WE)
    assert SUFFIXED in _line(res)
    # an undated signal row on the name -> no order
    res = run(sell, cl, signals(("TSLA", None, "TRIM")), week_start=WS, week_ending=WE)
    assert "TSLA" not in sells_of(res)


def test_buy_suffix_comes_only_from_a_call_after_the_buy():
    buy = trades(("NVDA", "BUY", "2026-12-08T15:00:00+00:00"))
    res = run(buy, calls(("NVDA", "2026-12-10", "enter_now")), week_start=WS, week_ending=WE)
    assert dun.lines(res) == [
        dun.HEADER, "• Bought NVDA with no app entry call in the days before" + SUFFIXED + "."]
    # a call on or before the buy skips the name entirely (blocking 2), so no suffix
    res = run(buy, calls(("NVDA", "2026-12-08", "enter_now")), week_start=WS, week_ending=WE)
    assert res["buys"] == []
    # no call at all: no suffix
    assert SUFFIXED not in _line(run(buy, week_start=WS, week_ending=WE))


# ── debrief wiring: rec_events, protective ET read, model-bullet drop ───────

def test_package_passes_rec_events_through():
    tr = trades(("TSLA", "SELL", "2026-12-10T15:00:00+00:00"))
    ev = events(("rebal_trim", "TSLA", "2026-12-08"))
    pkg = _pkg(tr, unprompted_check=True, rec_events=ev,
               exit_signals_from=da.exit_signals_covered_from(WS))
    assert pkg["unprompted"]["sells"] == []
    pkg = _pkg(tr, unprompted_check=True, rec_events=None,
               exit_signals_from=da.exit_signals_covered_from(WS))
    assert pkg["unprompted"]["events_unavailable"] is True
    assert dun.EVENTS_SELLS_LINE in " ".join(dun.lines(pkg["unprompted"]))


def test_the_protective_sold_flag_reads_an_imported_midnight_utc_monday_sell():
    # RH-import row stored at 00:00Z Mon 12-07: raw ET date is Sun 12-06 (the PRIOR
    # week); re-anchored it is Monday's trade day, so TRIM -> "sold"
    tr = pd.DataFrame([{"id": 1, "ticker": "TSLA", "action": "SELL",
                        "traded_at": "2026-12-07T00:00:00+00:00",
                        "notes": trade_time.NOTE_CSV_IMPORT, "broker_txn_id": None}])
    sg = signals(("TSLA", "2026-12-07", "TRIM"))
    sg["pnl_pct"], sg["dd_from_peak_pct"] = -3.0, -5.0
    pkg = da.build_debrief_package(WEEK_END, None, NO_CALLS, tr, exit_signals_df=sg)
    assert [p["ticker"] for p in pkg["protective_signals"]] == ["TSLA"]
    assert pkg["protective_signals"][0]["sold"] is True


def test_model_bullets_on_an_unprompted_name_are_dropped_but_protective_names_stay(monkeypatch):
    tr = trades(("NVDA", "BUY", "2026-12-08T15:00:00+00:00"),
                ("TSLA", "SELL", "2026-12-09T15:00:00+00:00"))
    sg = signals(("TSLA", "2026-12-08", "TRIM"))          # a TRIM on TSLA this week (a protective name)
    sg["pnl_pct"], sg["dd_from_peak_pct"] = -3.0, -5.0
    pkg = _pkg(tr, sg=sg, unprompted_check=True,
               exit_signals_from=da.exit_signals_covered_from(WS))
    assert buys_of(pkg["unprompted"]) == ["NVDA"]
    raw = ("**What happened**\nF.\n\n**Decisions you made**\n"
           "• NVDA: you bought it on your own.\n• TSLA: still held.\n"
           "• AMD: unrelated.\n\n**Patterns this week**\nP.\n\n**One thing to watch**\nW.")
    monkeypatch.setattr(da.llm, "complete", lambda role, **kw: SimpleNamespace(
        ok=True, text=raw, truncated=False))
    assert [p["ticker"] for p in pkg["protective_signals"]] == ["TSLA"]
    pkg = dict(pkg, narratable=True)
    out = da.generate_debrief(pkg, "key")["section_decisions"]
    assert "• NVDA: you bought it on your own." not in out
    assert "• TSLA: still held." in out and "• AMD: unrelated." in out
    assert "• Bought NVDA with no app entry call in the days before." in out


# ── held buys (TrendHeldBuys C3) ────────────────────────────────────────────

def ledger(*rows):
    """rows: (ticker, rec_date, gate_id, lane[, extra dict]) -> gate_suppressions rows."""
    out = []
    for r in rows:
        rec = {"ticker": r[0], "rec_date": r[1], "gate_id": r[2], "lane": r[3],
               "counterfactual": True, "source": "app", "composite_score": 70.0}
        if len(r) > 4:
            rec.update(r[4])
        out.append(rec)
    return out


HELD_WS, HELD_WE = D("2026-12-14"), D("2026-12-20")      # Mon .. Sun


def held_run(tr, led, cl=NO_CALLS, **kw):
    kw.setdefault("week_start", HELD_WS)
    kw.setdefault("week_ending", HELD_WE)
    return run(tr, cl, suppressions=led, **kw)


def test_a_held_buy_leaves_the_unprompted_list_and_gets_its_own_bullet():
    tr = trades(("CPA", "BUY", "2026-12-17T15:21:00+00:00"))
    res = held_run(tr, ledger(("CPA", "2026-12-17", "G-37g", "new_pick")))
    assert res["buys"] == []
    assert [r["ticker"] for r in res["held_buys"]] == ["CPA"]
    assert dun.lines(res) == [
        dun.HELD_HEADER,
        "• Bought CPA while the app was holding it back "
        "(Grow Today: the S&P 500 trend hold, same day); it was not a buy call."]
    assert dun.tickers(res) == ["CPA"]
    assert res["held_unread"] is False


def test_held_on_names_the_holds_session_day_when_it_is_earlier():
    tr = trades(("META", "BUY", "2026-12-17T14:29:00+00:00"))
    res = held_run(tr, ledger(("META", "2026-12-16", "G-37", "downgrade")),
                   trades_all=trades())       # flat before the hold day
    assert dun.lines(res)[1] == (
        "• Bought META after the app held it back "
        "(Watchlist: the S&P 500 trend hold, Wed Dec 16); it was not a buy call.")


def test_a_held_buy_is_named_even_when_the_owner_tagged_it_followed():
    tr = trades(("CPA", "BUY", "2026-12-17T15:21:00+00:00",
                 {"followed_signal": "yes", "trigger_type": "RECOMMENDATION"}))
    led = ledger(("CPA", "2026-12-17", "G-37g", "new_pick"))
    assert buys_of(held_run(tr, led)) == []
    assert [r["ticker"] for r in held_run(tr, led)["held_buys"]] == ["CPA"]
    # no hold: the tag still keeps it out of the unprompted list
    assert buys_of(held_run(tr, [])) == []
    assert held_run(tr, [])["held_buys"] == []


def test_a_call_on_the_name_wins_over_a_hold():
    tr = trades(("CPA", "BUY", "2026-12-17T15:21:00+00:00"))
    res = held_run(tr, ledger(("CPA", "2026-12-17", "G-37g", "new_pick")),
                   cl=calls(("CPA", "2026-12-16", "new_pick")))
    assert res["held_buys"] == [] and res["buys"] == []


def test_row_choice_latest_date_then_app_source_then_grow_today_lane():
    tr = trades(("CPA", "BUY", "2026-12-17T15:21:00+00:00"))
    led = ledger(("CPA", "2026-12-16", "G-37g", "new_pick"),
                 ("CPA", "2026-12-17", "G-37", "downgrade", {"source": "cron"}),
                 ("CPA", "2026-12-17", "G-28", "downgrade", {"source": "app"}),
                 ("CPA", "2026-12-17", "G-37g", "new_pick", {"source": "app"}))
    row = held_run(tr, led, trades_all=trades())["held_buys"][0]
    assert row["surface"] == "Grow Today" and row["held_on"] == "same day"
    # same date and lane family: an app row beats a cron row
    led2 = ledger(("CPA", "2026-12-17", "G-37g", "new_pick", {"source": "cron"}),
                  ("CPA", "2026-12-17", "G-30", "new_pick", {"source": "app"}))
    row2 = held_run(tr, led2)["held_buys"][0]
    assert row2["gate"] == "the negative-news skip"


def test_held_bullet_wording_same_day_versus_earlier_day():
    same = {"ticker": "CPA", "date": "2026-12-17", "surface": "Grow Today",
            "gate": "the S&P 500 trend hold", "held_on": "same day"}
    earlier = dict(same, held_on="Wed Dec 16")
    assert dun.lines({"held_buys": [same]})[1] == (
        "• Bought CPA while the app was holding it back "
        "(Grow Today: the S&P 500 trend hold, same day); it was not a buy call.")
    assert dun.lines({"held_buys": [earlier]})[1] == (
        "• Bought CPA after the app held it back "
        "(Grow Today: the S&P 500 trend hold, Wed Dec 16); it was not a buy call.")


# ── the owner's own buy is not a hold (post-add cooldown G-24, add lane) ─────

def test_a_same_day_g24_row_after_the_buy_never_tags_it_held():
    # the first Home rebuild after a logged buy writes an add_winner G-24 row for the
    # name just bought: the buy stays unprompted, and no held line appears
    tr = trades(("CPA", "BUY", "2026-12-17T15:21:00+00:00"))
    led = ledger(("CPA", "2026-12-17", "G-24", "add_winner"))
    held_before = trades(("CPA", "BUY", "2026-11-02T15:00:00+00:00", {"shares": 5}))
    for journal in (None, held_before, trades()):
        res = held_run(tr, led, trades_all=journal)
        assert res["held_buys"] == [] and buys_of(res) == ["CPA"], journal


def test_a_trend_hold_row_names_the_buy_even_with_a_same_day_g24_row():
    tr = trades(("CPA", "BUY", "2026-12-17T15:21:00+00:00"))
    led = ledger(("CPA", "2026-12-17", "G-37g", "new_pick"),
                 ("CPA", "2026-12-17", "G-24", "add_winner"))
    res = held_run(tr, led)
    assert [r["gate"] for r in res["held_buys"]] == ["the S&P 500 trend hold"]


def test_an_add_lane_trend_hold_row_counts_only_for_a_name_held_at_day_start():
    tr = trades(("CPA", "BUY", "2026-12-17T15:21:00+00:00"))
    led = ledger(("CPA", "2026-12-17", "G-37g", "add_winner"))
    held_before = trades(("CPA", "BUY", "2026-11-02T15:00:00+00:00", {"shares": 5}))
    assert [r["ticker"] for r in held_run(tr, led, trades_all=held_before)["held_buys"]] == ["CPA"]
    # flat at day start (the row followed a same-day buy) or no journal: not a hold
    assert held_run(tr, led, trades_all=trades())["held_buys"] == []
    assert held_run(tr, led)["held_buys"] == []


def test_unreadable_ledger_keeps_the_buy_and_says_it_couldnt_check():
    tr = trades(("CPA", "BUY", "2026-12-17T15:21:00+00:00"))
    res = held_run(tr, None)
    assert buys_of(res) == ["CPA"] and res["held_buys"] == []
    assert res["held_unread"] is True
    assert f"• {dun.HELD_UNREAD_LINE}." in dun.lines(res)
    # no unprompted buy listed -> no line
    assert held_run(trades(), None)["held_unread"] is False
    assert dun.HELD_UNREAD_LINE not in " ".join(dun.lines(held_run(trades(), None)))


def test_empty_ledger_is_not_an_unread_ledger():
    tr = trades(("CPA", "BUY", "2026-12-17T15:21:00+00:00"))
    res = held_run(tr, [])
    assert buys_of(res) == ["CPA"] and res["held_unread"] is False
    assert dun.HELD_UNREAD_LINE not in " ".join(dun.lines(res))


def test_a_watchlist_row_on_an_already_held_name_does_not_tag_an_add():
    tr = trades(("CPA", "BUY", "2026-12-17T15:21:00+00:00"))
    led = ledger(("CPA", "2026-12-17", "G-37", "downgrade"))
    held_before = trades(("CPA", "BUY", "2026-11-02T15:00:00+00:00", {"shares": 5}))
    assert held_run(tr, led, trades_all=held_before)["held_buys"] == []
    assert buys_of(held_run(tr, led, trades_all=held_before)) == ["CPA"]
    # flat at the day's start -> counted
    flat = trades(("CPA", "BUY", "2026-11-02T15:00:00+00:00", {"shares": 5}),
                  ("CPA", "SELL", "2026-11-20T15:00:00+00:00", {"shares": 5}))
    assert [r["ticker"] for r in held_run(tr, led, trades_all=flat)["held_buys"]] == ["CPA"]
    # no journal supplied -> unknowable -> not counted
    assert held_run(tr, led)["held_buys"] == []


def test_hold_window_reaches_back_to_the_recs_load_start_not_further():
    tr = trades(("CPA", "BUY", "2026-12-17T15:21:00+00:00"))
    lo = debrief_entry_calls.recs_load_start(HELD_WS, None)
    inside = ledger(("CPA", lo.isoformat(), "G-37g", "new_pick"))
    outside = ledger(("CPA", (lo - timedelta(days=1)).isoformat(), "G-37g", "new_pick"))
    assert len(held_run(tr, inside)["held_buys"]) == 1
    assert held_run(tr, outside)["held_buys"] == []


def test_no_readable_week_start_judges_the_buy_day_only():
    tr = trades(("CPA", "BUY", "2026-12-17T15:21:00+00:00"))
    prior = ledger(("CPA", "2026-12-16", "G-37g", "new_pick"))
    same = ledger(("CPA", "2026-12-17", "G-37g", "new_pick"))
    assert run(tr, suppressions=prior)["held_buys"] == []
    assert len(run(tr, suppressions=same)["held_buys"]) == 1


def test_a_hold_dated_after_the_buy_never_matches():
    tr = trades(("CPA", "BUY", "2026-12-16T15:21:00+00:00"))
    res = held_run(tr, ledger(("CPA", "2026-12-17", "G-37g", "new_pick")))
    assert res["held_buys"] == [] and buys_of(res) == ["CPA"]


def test_a_name_with_a_held_buy_is_named_once_under_the_held_header():
    tr = trades(("CPA", "BUY", "2026-12-16T15:21:00+00:00"),
                ("CPA", "BUY", "2026-12-18T15:21:00+00:00"))
    led = ledger(("CPA", "2026-12-16", "G-37g", "new_pick"))
    res = held_run(tr, led)
    assert [r["ticker"] for r in res["held_buys"]] == ["CPA"] and res["buys"] == []


def test_held_buy_prompt_line_and_model_bullet_drop_list():
    tr = trades(("CPA", "BUY", "2026-12-17T15:21:00+00:00"))
    res = held_run(tr, ledger(("CPA", "2026-12-17", "G-37g", "new_pick")))
    assert dun.prompt_line(res) == (
        "Bought while the app held the name back: CPA. These were not app buy calls; "
        "do not call them mistakes.")
    both = held_run(trades(("CPA", "BUY", "2026-12-17T15:21:00+00:00"),
                           ("NVDA", "BUY", "2026-12-16T15:00:00+00:00")),
                    ledger(("CPA", "2026-12-17", "G-37g", "new_pick")))
    line = dun.prompt_line(both)
    assert "bought NVDA" in line and line.endswith("do not call them mistakes.")
    assert dun.tickers(both) == ["NVDA", "CPA"]


def test_held_lines_have_no_dollar_or_bold_markup():
    res = held_run(trades(("CPA", "BUY", "2026-12-17T15:21:00+00:00")),
                   ledger(("CPA", "2026-12-17", "G-37g", "new_pick")))
    for x in dun.lines(res) + [dun.prompt_line(res)]:
        assert "$" not in x and "**" not in x


def test_held_buy_flows_through_the_debrief_package():
    tr = trades(("CPA", "BUY", "2026-12-09T15:21:00+00:00"))
    pkg = _pkg(tr, unprompted_check=True,
               suppressions=ledger(("CPA", "2026-12-09", "G-37g", "new_pick")))
    assert [r["ticker"] for r in pkg["unprompted"]["held_buys"]] == ["CPA"]
    assert pkg["unprompted"]["buys"] == []
    pkg2 = _pkg(tr, unprompted_check=True, suppressions=None)
    assert pkg2["unprompted"]["held_unread"] is True

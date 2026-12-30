"""SellSignalEitherOr C1 (TDD step 1, FAILING TESTS ONLY): the pure module
`stock_analyzer/sell_signal_trim.py` (not written yet) plus the `fixed_trim_session` /
`fixed_trim_pace` additions it needs. Spec: scratchpad sell_signal_build_spec.md (its LEAD
CORRECTIONS and OWNER DECISIONS 2026-12-22 blocks override the sections above them) and
sell_signal_adversarial_d1d2.md.

Covers T-A1..T-A14, T-A3b, T-A4b, T-A4c, T-A4d, and the time-context matrix T-T1..T-T5 and T-T7b
(T-T6 / T-T7a need `build_daily_briefing` and live in test_sell_signal_wiring.py).

Rules kept: every threshold is read from `constants` (the only literal percent is the T-A14
monkeypatch); `sell_signal_trim` and `SELL_SIGNAL_TRIM_PCT` are imported INSIDE each test, so a
missing module / constant fails that test instead of breaking collection; nothing is skipped.
`decide(...)` is read through its `mode` key only (the spec names no other key); strings are read
from `build_card(...)` items, whose fields the spec does name.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from stock_analyzer import constants as C
from stock_analyzer import exit_advisor
from stock_analyzer import fixed_trim_pace as ftp
from stock_analyzer import fixed_trim_session as fts
from stock_analyzer import report_window as rw
from stock_analyzer import risk_off_session as ros
from stock_analyzer import trim_sizing as ts
from stock_analyzer.portfolio import WITHHELD_SIGNAL
# SPEC-CHECK: the spec says `util.share_word`; at HEAD it lives in text_fmt (util does not export it).
from stock_analyzer.text_fmt import share_word

ET = ZoneInfo("America/New_York")


def _sst():
    from stock_analyzer import sell_signal_trim
    return sell_signal_trim


def _pct() -> float:
    return C.SELL_SIGNAL_TRIM_PCT        # AttributeError (a test failure) until the constant exists


# ── fixtures ─────────────────────────────────────────────────────────────────────────────

TUE = date(2026, 12, 15)                              # a Tuesday, a trading day
NOW = datetime(2026, 12, 15, 10, 0, tzinfo=ET)        # in session


def _et(y, m, d, hh=10, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=ET)


def _iso(days, today=TUE):
    return (today + timedelta(days=days)).isoformat()


def _fmt(d) -> str:
    return ros._fmt_date(d)                           # "Fri Dec 18"


def _bundle(iso=None, when="", state="date", peak=None):
    """A held-data bundle: the earnings stamp (`earnings_date` states) and the material-buy anchor."""
    b = {"earnings": iso}
    if state == "date":
        res = {"state": "date", "date": iso, "disagree": None}
        if when:
            res["when"] = when
    elif state == "failed":
        res = {"state": "failed", "reason": "read_failed", "date": None}
    else:
        res = {"state": state, "date": None}
    b["earnings_resolved"] = res
    if peak is not None:
        b["peak_since"] = peak
    return b


def _row(score, shares=100, ticker="AAA", pnl=-6.0, weight=9.0):
    sig = "Strong Sell" if (score is not None and score < C.COMPOSITE_SELL) else "Sell"
    return {"Ticker": ticker, "Signal": sig, "Score": score, "Shares": shares,
            "P&L (%)": pnl, "Weight (%)": weight, "Price": 100.0}


def _view(bundle, today=TUE, now=NOW, t="AAA"):
    v = _sst().read_view({t: bundle}, today, now)
    assert v is not None and t in v
    return v[t]


def _tr(*rows):
    return pd.DataFrame([{"ticker": "AAA", "action": a, "shares": sh, "price": 100.0,
                          "traded_at": ts_} for a, sh, ts_ in rows])


_SALE_TODAY = "2026-12-15T15:00:00+00:00"             # Tue 10:00 ET
_SALE_DEC9 = "2026-12-09T16:00:00+00:00"              # Wed
_SALE_DEC10 = "2026-12-10T16:00:00+00:00"             # Thu
_SALE_DEC3 = "2026-12-03T16:00:00+00:00"              # Thu, before the Dec 8 anchor
_SALE_JUN18 = "2026-06-18T16:00:00+00:00"             # Thu
_ANCHOR = "2026-12-08"                                # Tue: the material-buy date


def _ctx(trades, today=TUE, unread=False):
    """The build's fixed-trim Ctx: today's sold map plus the journal pace (C2)."""
    if unread:
        c = fts.read(None, True, today)
        c.pace = None
        return c
    c = fts.read(trades, False, today)
    c.pace = ftp.read(trades, today)
    return c


def _decide(row, bundle, ctx=None, now=NOW, today=TUE):
    return _sst().decide("AAA", row, _view(bundle, today, now), ctx, now)


def _card(row, bundle, ctx=None, now=NOW, today=TUE, cond_stop=False, stop_usable=True):
    s = _sst()
    dec = s.decide("AAA", row, _view(bundle, today, now), ctx, now)
    return dec, s.build_card("AAA", row, dec, cond_stop=cond_stop, stop_usable=stop_usable,
                             now_et=now)


def _n(shares, pct) -> int:
    return ts.fraction_trim_shares(shares, pct)


def _trim_dir(n, m, t="AAA") -> str:
    return (f"Trim {ts.fmt_shares(n)} of {ts.fmt_shares(m)} {share_word(m)} of {t}: its "
            "composite score is in the Sell zone.")


def _trim_trig(act_by) -> str:
    return (f"Sell {act_by}. The rest stays under its held stop: a close below it is a full "
            "exit at the next open.")


def _exit_trig() -> str:
    return ("A Strong Sell is not held through its report. If any of it is still held after the "
            f"report and it still reads Sell, the rule is the {_pct():.0f}% trim.")


_WHY = "Composite score {s}/100 in the Sell zone. P&L -6.0%, weight 9.0%."


def _strs(obj):
    """Every string value in a nested dict / list (to find a text without pinning its key)."""
    out = []
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            out += _strs(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            out += _strs(v)
    return out


# ── T-A1  bucket ─────────────────────────────────────────────────────────────────────────

def test_t_a1_bucket_boundaries():
    s = _sst()
    assert s.bucket(C.COMPOSITE_SELL - 0.01) == "strong"
    assert s.bucket(29.99) == "strong"
    assert s.bucket(float(C.COMPOSITE_SELL)) == "sell"            # the boundary is a Sell, not Strong
    assert s.bucket(C.COMPOSITE_HOLD - 0.01) == "sell"
    assert s.bucket(43.99) == "sell"


@pytest.mark.parametrize("bad", [float("nan"), None, float("inf"), float("-inf"), "x"])
def test_t_a1_a_non_finite_score_is_never_a_strong_sell(bad):
    assert _sst().bucket(bad) == "sell"


def test_t_a1_a_nan_score_never_builds_an_exit():
    dec, card = _card(_row(float("nan")), _bundle(_iso(3)))
    assert dec["mode"] != "exit"
    assert card is None or card["kind"] != "sell_signal_exit"


# ── T-A2  the earnings window (calendar days, today-derived dates) ──────────────────────

@pytest.mark.parametrize("days,when,want", [
    (0, "amc", "exit"),                   # report day, after-close reporter, in session: OPEN
    (1, "", "exit"),
    (3, "", "exit"),
    (C.EARNINGS_IMMINENT_DAYS, "", "exit"),                 # day 7 is IN the window
    (C.EARNINGS_IMMINENT_DAYS + 1, "", "trim"),             # day 8 is out
    (-1, "", "trim"),                                       # a past date is out
])
def test_t_a2_window_edges_for_a_strong_sell(days, when, want):
    dec, card = _card(_row(25.0), _bundle(_iso(days), when=when))
    assert dec["mode"] == want
    if want == "trim":
        assert card["kind"] == "sell_signal"
        assert card["trim_shares"] == _n(100, _pct())


def test_t_a2_no_date_is_out_of_the_window():
    dec, card = _card(_row(25.0), _bundle(None, state="no_date"))
    assert dec["mode"] == "trim" and card["trim_shares"] == _n(100, _pct())


# ── T-A3  Strong Sell ────────────────────────────────────────────────────────────────────

def test_t_a3_not_today_exits_all_shares_with_the_exact_strings():
    dec, card = _card(_row(25.0), _bundle(_iso(3)))
    assert dec["mode"] == "exit"
    assert card["kind"] == "sell_signal_exit"
    assert card["action"] == "SELL — Sell signal before earnings"
    assert card["directive"] == ("Sell all 100 shares of AAA before close: its composite score is "
                                 "in the Strong Sell zone and it reports in 3d "
                                 f"({_fmt(TUE + timedelta(days=3))}).")
    assert card["trigger"] == _exit_trig()
    assert card["shares"] == 100
    assert card["why"] == _WHY.format(s=25)


def test_t_a3_open_says_before_todays_close_and_reports_today():
    dec, card = _card(_row(25.0), _bundle(_iso(0), when="amc"))
    assert dec["mode"] == "exit"
    assert card["directive"] == ("Sell all 100 shares of AAA before today's close: its composite "
                                 "score is in the Strong Sell zone and it reports today.")


def test_t_a3_the_exit_count_is_exact_and_fractional_shares_are_kept():
    _, card = _card(_row(25.0, shares=12.5), _bundle(_iso(3)))
    assert card["shares"] == 12.5
    assert card["directive"].startswith("Sell all 12.5 shares of AAA before close:")
    _, one = _card(_row(25.0, shares=1), _bundle(_iso(3)))
    assert one["directive"].startswith("Sell all 1 share of AAA before close:")


@pytest.mark.parametrize("when,now", [
    ("bmo", _et(2026, 12, 15, 10, 0)),    # OUT: reported this morning
    ("bmo", _et(2026, 12, 15, 8, 0)),     # CLOSED: before the open, may already be out
    ("amc", _et(2026, 12, 15, 17, 30)),   # CLOSED: the session has ended
])
def test_t_a3_out_or_closed_is_the_25_percent_trim_not_an_exit(when, now):
    dec, card = _card(_row(25.0), _bundle(_iso(0), when=when), now=now)
    assert dec["mode"] == "trim"
    assert card["kind"] == "sell_signal" and card["trim_shares"] == _n(100, _pct())
    assert card["action"] == "TRIM — Sell signal"
    assert card["directive"] == _trim_dir(_n(100, _pct()), 100)
    assert sst_key("REPORT_EXIT_KEY") not in card


def sst_key(name):
    return getattr(_sst(), name)


def test_t_a3_maybe_is_the_25_percent_trim_plus_the_conditional_exit():
    dec, card = _card(_row(25.0), _bundle(_iso(0)))                  # unknown timing, day 0, 10:00
    s = _sst()
    assert dec["mode"] == "trim"
    assert card["kind"] == "sell_signal" and card["trim_shares"] == _n(100, _pct())
    assert card[s.REPORT_EXIT_KEY]["shares"] == 100
    assert s.REPORT_TRIM_KEY not in card
    assert card["directive"] == (
        _trim_dir(_n(100, _pct()), 100)
        + " If it hasn't reported yet, sell all 100 shares before the report: a Strong Sell is "
          "not held through its report.")
    # owner decision (D1 corrected): the rest-stays sentence is conditional on the report
    assert card["trigger"].startswith("Sell before close. ")
    assert ("If it has already reported, the rest stays under its held stop: a close below it is "
            "a full exit at the next open.") in card["trigger"]
    assert not rw.is_conditional_trim(card)     # the 25% is a definite sale


def test_t_a3_a_failed_date_read_is_the_25_percent_trim_with_the_su_clause_never_an_exit():
    dec, card = _card(_row(25.0), _bundle(_iso(3), state="failed"))
    assert dec["mode"] == "trim"
    assert card["kind"] == "sell_signal" and card["trim_shares"] == _n(100, _pct())
    assert card["directive"] == (
        _trim_dir(_n(100, _pct()), 100)
        + " AAA's next earnings date couldn't be read, so no pre-report sale is decided; this "
          "trim is today's call.")


def test_t_a3_no_view_entry_is_unconfirmed_trim_only_never_an_exit():
    s = _sst()
    row = _row(25.0)
    dec = s.decide("AAA", row, None, None, NOW)
    card = s.build_card("AAA", row, dec, cond_stop=False, stop_usable=True, now_et=NOW)
    assert dec["mode"] == "trim" and card["kind"] == "sell_signal"


def test_t_a3_a_name_with_no_date_gets_no_su_clause():
    _, card = _card(_row(25.0), _bundle(None, state="no_date"))
    assert card["directive"] == _trim_dir(_n(100, _pct()), 100)


def test_t_a3_a_fund_gets_no_su_clause():
    _, card = _card(_row(25.0), _bundle(None, state="not_applicable"))
    assert card["directive"] == _trim_dir(_n(100, _pct()), 100)


def test_t_a3_the_trim_trigger_is_the_rest_stays_under_its_held_stop():
    _, card = _card(_row(40.0), _bundle(None, state="no_date"))
    assert card["trigger"] == _trim_trig("before close")


def test_t_a3_a_conditional_or_unusable_stop_drops_the_stop_clause():
    _, c1 = _card(_row(40.0), _bundle(None, state="no_date"), cond_stop=True)
    _, c2 = _card(_row(40.0), _bundle(None, state="no_date"), stop_usable=False)
    assert c1["trigger"] == "Sell before close." == c2["trigger"]


def test_t_a3b_strong_maybe_after_the_25_percent_is_logged_is_conditional_only():
    # 25 of 100 sold today (held 75): the definite leg is DONE; "sell all 75 if not reported" stays
    trades = _tr(("SELL", 25, _SALE_TODAY))
    dec, card = _card(_row(25.0, shares=75), _bundle(_iso(0)), _ctx(trades))
    s = _sst()
    assert card is not None and rw.is_conditional_trim(card)        # `report_conditional`
    assert card[s.REPORT_EXIT_KEY]["shares"] == 75
    assert card["directive"].strip() == (
        "If it hasn't reported yet, sell all 75 shares before the report: a Strong Sell is not "
        "held through its report.")


def test_t_a3b_three_shares_strong_maybe_is_conditional_only_sell_all_three():
    # 25% of 3 floors to 0 (subshare), the conditional exit is still "sell all 3"
    dec, card = _card(_row(25.0, shares=3), _bundle(_iso(0)))
    assert card is not None and rw.is_conditional_trim(card)
    assert card["directive"].strip() == (
        "If it hasn't reported yet, sell all 3 shares before the report: a Strong Sell is not "
        "held through its report.")


# ── T-A4  Sell ───────────────────────────────────────────────────────────────────────────

def test_t_a4_in_window_is_the_50_percent_trim():
    dec, card = _card(_row(40.0), _bundle(_iso(3)))
    n50 = _n(100, C.EARNINGS_WEAK_TRIM_PCT)
    assert dec["mode"] == "trim"
    assert card["kind"] == "sell_signal" and card["trim_shares"] == n50
    assert card["trim_pct"] == C.EARNINGS_WEAK_TRIM_PCT
    assert card["action"] == "TRIM — Sell signal before earnings"
    assert card["directive"] == (
        f"Trim {n50} of 100 shares of AAA before close: its composite score is in the Sell zone "
        f"and it reports in 3d ({_fmt(TUE + timedelta(days=3))}).")


def test_t_a4_out_of_window_is_the_25_percent_trim():
    _, card = _card(_row(40.0), _bundle(_iso(C.EARNINGS_IMMINENT_DAYS + 1)))
    assert card["trim_shares"] == _n(100, _pct()) and card["trim_pct"] == _pct()
    assert card["action"] == "TRIM — Sell signal"


def test_t_a4_maybe_is_25_percent_now_plus_sell_k_more_if_not_reported():
    s = _sst()
    dec, card = _card(_row(40.0), _bundle(_iso(0)))
    k = _n(100, C.EARNINGS_WEAK_TRIM_PCT) - _n(100, _pct())
    assert dec["mode"] == "trim" and card["trim_shares"] == _n(100, _pct())
    assert card[s.REPORT_TRIM_KEY]["shares"] == k
    assert s.REPORT_EXIT_KEY not in card
    assert card["directive"] == (
        _trim_dir(_n(100, _pct()), 100)
        + f" If it hasn't reported yet, sell {k} more shares before the report: the pre-report "
          f"trim is {C.EARNINGS_WEAK_TRIM_PCT:.0f}%.")
    assert not rw.is_conditional_trim(card)


def test_t_a4_k_below_one_drops_the_clause(monkeypatch):
    s = _sst()
    for mod in (s, C):                                  # the 50% leg equals the 25% leg: k = 0
        monkeypatch.setattr(mod, "EARNINGS_WEAK_TRIM_PCT", _pct(), raising=False)
    _, card = _card(_row(40.0), _bundle(_iso(0)))
    assert s.REPORT_TRIM_KEY not in card
    assert "sell 0 more" not in card["directive"] and "If it hasn't reported yet" not in card["directive"]


def test_t_a4b_sell_maybe_with_the_25_percent_logged_is_conditional_only():
    trades = _tr(("SELL", 25, _SALE_TODAY))
    dec, card = _card(_row(40.0, shares=75), _bundle(_iso(0)), _ctx(trades))
    s = _sst()
    assert card is not None and rw.is_conditional_trim(card)
    assert card[s.REPORT_TRIM_KEY]["shares"] == 25
    assert card["directive"].strip() == (
        "If it hasn't reported yet, sell 25 more shares before the report: the pre-report trim "
        f"is {C.EARNINGS_WEAK_TRIM_PCT:.0f}%.")


def test_t_a4c_k_is_netted_on_the_same_anchor_not_on_current_shares():
    # 10 of 100 sold since the Dec 8 anchor, 90 held. 25% leg: base 100, target 25, so 15 more.
    # 50% leg: target 50, so 40 more. k = 40 - 15 = 25, and 10 + 15 + 25 = 50 (never 48).
    trades = _tr(("SELL", 10, _SALE_DEC10))
    dec, card = _card(_row(40.0, shares=90), _bundle(_iso(0), peak=_ANCHOR), _ctx(trades))
    s = _sst()
    assert dec["mode"] == "rest"
    assert card["trim_shares"] == 15
    assert card[s.REPORT_TRIM_KEY]["shares"] == 25
    assert " sell 25 more shares " in card["directive"]


def test_t_a4d_a_30_percent_sale_earlier_gives_a_conditional_only_card_for_20_more():
    # 30 of 100 sold on Dec 9 (held 70): the 25% leg is covered; the 50% leg still has 20 to go
    trades = _tr(("SELL", 30, _SALE_DEC9))
    dec, card = _card(_row(40.0, shares=70), _bundle(_iso(0), peak=_ANCHOR), _ctx(trades))
    s = _sst()
    assert card is not None and rw.is_conditional_trim(card)
    assert card[s.REPORT_TRIM_KEY]["shares"] == 20
    assert card["directive"].strip() == (
        "If it hasn't reported yet, sell 20 more shares before the report: the pre-report trim "
        f"is {C.EARNINGS_WEAK_TRIM_PCT:.0f}%.")


def test_t_a4_a_done_50_percent_leg_gives_no_conditional_clause():
    # 50 of 100 sold (held 50): both legs are covered, so no card at all
    trades = _tr(("SELL", 50, _SALE_DEC9))
    dec, card = _card(_row(40.0, shares=50), _bundle(_iso(0), peak=_ANCHOR), _ctx(trades))
    assert card is None


def test_t_a4_an_unreadable_sale_on_the_50_percent_leg_gives_no_k_and_never_blocks_the_exit():
    trades = _tr(("SELL", float("nan"), _SALE_DEC9))
    s = _sst()
    # a Sell in MAYBE: no k (done_unknown), no conditional clause
    dec, card = _card(_row(40.0), _bundle(_iso(0), peak=_ANCHOR), _ctx(trades))
    assert card is None or s.REPORT_TRIM_KEY not in card
    # a Strong Sell in MAYBE still carries its conditional exit ("sell all remaining m")
    dec2, card2 = _card(_row(25.0), _bundle(_iso(0), peak=_ANCHOR), _ctx(trades))
    assert card2 is not None and card2[s.REPORT_EXIT_KEY]["shares"] == 100


# ── T-A5 / T-A6  sub-share and unreadable count ──────────────────────────────────────────

def test_t_a5_three_shares_at_25_percent_is_a_subshare_hold_with_no_card():
    dec, card = _card(_row(40.0, shares=3), _bundle(None, state="no_date"))
    assert dec["mode"] == "subshare" and card is None


def test_t_a5_four_shares_trims_one_whole_share():
    dec, card = _card(_row(40.0, shares=4), _bundle(None, state="no_date"))
    assert dec["mode"] == "trim" and card["trim_shares"] == 1
    assert card["directive"] == _trim_dir(1, 4)                       # "Trim 1 of 4 shares of AAA: ..."


@pytest.mark.parametrize("shares", [float("nan"), 0, None])
def test_t_a6_an_unreadable_count_is_no_card_for_a_sell_and_a_strong_sell(shares):
    for score in (40.0, 25.0):
        dec, card = _card(_row(score, shares=shares), _bundle(_iso(3)))
        assert dec["mode"] == "unread_count" and card is None


# ── T-A7  netting ────────────────────────────────────────────────────────────────────────

def test_t_a7_a_covering_sale_today_is_done_with_no_card():
    trades = _tr(("SELL", 25, _SALE_TODAY))
    dec, card = _card(_row(40.0, shares=75), _bundle(None, state="no_date"), _ctx(trades))
    assert dec["mode"] == "done" and card is None


def test_t_a7_a_part_sale_today_asks_for_the_rest():
    trades = _tr(("SELL", 10, _SALE_TODAY))
    dec, card = _card(_row(40.0, shares=90), _bundle(None, state="no_date"), _ctx(trades))
    assert dec["mode"] == "rest" and card["trim_shares"] == 15
    # SC6 (lead decision): the exact REST string, same shape as the deterioration twin
    assert card["directive"].startswith(
        f"Trim 15 more shares of AAA: the rest of its {_pct():.0f}% Sell-signal trim "
        "(you already sold 10 shares of AAA today).")


def test_t_a7_an_unread_journal_keeps_the_card_with_the_c1_rider():
    ctx = _ctx(None, unread=True)
    dec, card = _card(_row(40.0), _bundle(None, state="no_date"), ctx)
    rider = fts.unread_rider("AAA", ctx.when)
    assert dec["mode"] == "trim" and card["trim_shares"] == _n(100, _pct())
    assert card[fts.RIDER_KEY] == rider and rider in card["directive"]


def test_t_a7_an_unread_journal_with_an_earlier_anchor_carries_the_since_buy_rider():
    ctx = _ctx(None, unread=True)
    ctx.win_first = TUE
    dec, card = _card(_row(40.0), _bundle(None, state="no_date", peak=_ANCHOR), ctx)
    rider = (f"If you already sold AAA since your {_fmt(date(2026, 12, 8))} buy, count those "
             f"shares toward this {_pct():.0f}% trim and sell only the rest (the trade journal "
             "couldn't be read to check).")
    assert card[fts.RIDER_KEY] == rider and rider in card["directive"]


def test_t_a7_an_unreadable_earlier_sale_is_done_unknown_with_no_card():
    trades = _tr(("SELL", float("nan"), _SALE_DEC9))
    dec, card = _card(_row(40.0), _bundle(None, state="no_date", peak=_ANCHOR), _ctx(trades))
    assert dec["mode"] == "done_unknown" and card is None


def test_t_a7_done_lines_use_the_sell_signal_label():
    s = _sst()
    c = fts.Ctx()
    c.record(fts.KIND_SELL_SIGNAL, "AAA", 25, _pct())
    assert s.done_text(c) == [
        f"Sell-signal trim: no further trim on AAA today: the 25 shares you sold today cover "
        f"today's {_pct():.0f}% trim. Hold the rest."]
    assert fts.done_text(c.done) is None            # the deterioration line stays deterioration-only


def test_t_a7_a_since_window_done_line_names_the_last_sale_and_ends_with_the_reset_sentence():
    s = _sst()
    c = fts.Ctx()
    c.record(fts.KIND_SELL_SIGNAL, "AAA", 25, _pct(), when=f"since your {_fmt(date(2026, 12, 8))} buy",
             last_sold_on=date(2026, 12, 10))
    assert s.done_text(c) == [
        f"Sell-signal trim: no further trim on AAA: the 25 shares you sold since your "
        f"{_fmt(date(2026, 12, 8))} buy (last on {_fmt(date(2026, 12, 10))}) cover the "
        f"{_pct():.0f}% trim. Hold the rest. "
        f"A buy of {C.MATERIAL_ADD_RESET_THRESHOLD:.0f}% or more of the position resets this trim."]
    # no last_sold_on: no parenthetical
    c2 = fts.Ctx()
    c2.record(fts.KIND_SELL_SIGNAL, "AAA", 25, _pct(), when=f"since your {_fmt(date(2026, 12, 8))} buy")
    assert "(last on" not in s.done_text(c2)[0]


def test_sc5_the_pace_net_returns_the_date_of_the_last_counted_sale():
    trades = _tr(("SELL", 10, _SALE_DEC9), ("SELL", 15, _SALE_DEC10))
    r = ftp.net(_ctx(trades), "AAA", 75, _pct(), _ANCHOR, fts.KIND_SELL_SIGNAL)
    assert r["state"] == fts.DONE and r["last_sold_on"] == date(2026, 12, 10)
    r2 = ftp.net(_ctx(_tr()), "AAA", 100, _pct(), _ANCHOR, fts.KIND_SELL_SIGNAL)
    assert r2["last_sold_on"] is None
    # the deterioration kind carries the key too (and its done line stays byte for byte)
    c = fts.Ctx()
    c.record(fts.KIND_DETERIORATION, "AAA", 3, 25.0, when="since its Tue Dec 15 peak",
             last_sold_on=date(2026, 12, 17))
    assert "(last on" not in fts.done_text(c.done)


def test_t_a7_done_unknown_carries_its_day_phrase():
    s = _sst()
    c = fts.Ctx()
    c.record(fts.KIND_SELL_SIGNAL, "AAA", None, _pct(), when=f"on {_fmt(date(2026, 12, 9))}")
    (line,) = s.done_text(c)
    assert line.startswith(
        "Sell-signal trim: no further trim on AAA: you sold AAA on Wed Dec 9 (the share count "
        "couldn't be read). Hold the rest.")
    assert line.endswith(fts._RESET_SELL)


# ── T-A8  since phrase ───────────────────────────────────────────────────────────────────

def test_t_a8_a_sell_anchor_reads_since_your_buy_and_a_split_keeps_its_own_wording():
    d = date(2026, 12, 8)
    assert ftp.since_phrase(fts.KIND_SELL_SIGNAL, ftp.REASON_ANCHOR, d) == \
        f"since your {_fmt(d)} buy"
    assert ftp.since_phrase(fts.KIND_SELL_SIGNAL, ftp.REASON_BUY, d) == f"since your {_fmt(d)} buy"
    assert ftp.since_phrase(fts.KIND_SELL_SIGNAL, ftp.REASON_SPLIT, d) == \
        f"since its {_fmt(d)} split"
    # the other kinds are unchanged
    assert ftp.since_phrase(fts.KIND_DETERIORATION, ftp.REASON_ANCHOR, d) == \
        f"since its {_fmt(d)} peak"
    assert ftp.since_phrase(fts.KIND_PROFIT_LOCK, ftp.REASON_ANCHOR, d) == \
        f"since its {_fmt(d)} high close"


def test_t_a8_kind_constant_and_label():
    assert fts.KIND_SELL_SIGNAL == "sell_signal"
    assert fts._LABEL[fts.KIND_SELL_SIGNAL] == "Sell-signal trim"


# ── T-A9 (F4)  any sale since the last material buy counts toward the Sell trim ──────────

def test_t_a9_a_risk_off_sale_last_week_covers_the_sell_trim():
    trades = _tr(("SELL", 25, _SALE_DEC9))
    dec, card = _card(_row(40.0, shares=75), _bundle(None, state="no_date", peak="2026-12-01"),
                      _ctx(trades))
    assert dec["mode"] == "done" and card is None


def test_t_a9_a_profit_lock_sale_months_before_still_counts_after_the_last_buy():
    trades = _tr(("SELL", 25, _SALE_JUN18))
    dec, card = _card(_row(40.0, shares=75), _bundle(None, state="no_date", peak="2026-06-02"),
                      _ctx(trades))
    assert dec["mode"] == "done" and card is None


def test_t_a9_a_sale_before_the_anchor_does_not_count():
    trades = _tr(("SELL", 25, _SALE_DEC3))
    dec, card = _card(_row(40.0, shares=100), _bundle(None, state="no_date", peak=_ANCHOR),
                      _ctx(trades))
    assert dec["mode"] == "trim" and card["trim_shares"] == _n(100, _pct())


def test_t_a9_the_50_percent_in_window_card_nets_the_same_sale_to_a_rest():
    trades = _tr(("SELL", 25, _SALE_DEC9))
    dec, card = _card(_row(40.0, shares=75), _bundle(_iso(3), peak=_ANCHOR), _ctx(trades))
    assert dec["mode"] == "rest"
    assert card["trim_shares"] == 25 and card["trim_pct"] == C.EARNINGS_WEAK_TRIM_PCT
    # lead decision (flag 1): the in-window REST card says WHEN, like the fresh 50% card
    assert card["directive"].startswith(
        f"Trim 25 more shares of AAA {_sst()._deadline(dec, NOW)}: the rest of its "
        f"{C.EARNINGS_WEAK_TRIM_PCT:.0f}% Sell-signal "
        f"trim (you already sold 25 shares of AAA since your {_fmt(date(2026, 12, 8))} buy).")
    assert card["directive"].endswith(f" It {_sst()._reports(dec)}.")


# SC10a / SC10b (lead decisions)
def test_t_sc10a_a_day_zero_50_percent_sell_card_says_it_reports_today():
    dec, card = _card(_row(40.0), _bundle(_iso(0), when="amc"))              # OPEN
    n50 = _n(100, C.EARNINGS_WEAK_TRIM_PCT)
    assert dec["mode"] == "trim" and card["trim_shares"] == n50
    assert card["directive"] == (
        f"Trim {n50} of 100 shares of AAA before today's close: its composite score is in the "
        "Sell zone and it reports today.")


def test_t_sc10b_a_sell_with_an_unconfirmed_date_is_the_25_percent_trim_plus_su_never_50():
    dec, card = _card(_row(40.0), _bundle(_iso(3), state="failed"))
    assert dec["mode"] == "trim"
    assert card["trim_shares"] == _n(100, _pct()) and card["trim_pct"] == _pct()
    assert card["directive"] == (
        _trim_dir(_n(100, _pct()), 100)
        + " AAA's next earnings date couldn't be read, so no pre-report sale is decided; this "
          "trim is today's call.")
    dec2, card2 = _card(_row(25.0), _bundle(_iso(3), state="failed"))        # Strong Sell: never an exit
    assert dec2["mode"] == "trim" and card2["kind"] == "sell_signal"
    assert card2["directive"].endswith("this trim is today's call.")


# ── T-A10  the reset sentence and the anchor ─────────────────────────────────────────────

def test_t_a10_reset_sentence_names_the_material_add_threshold():
    assert fts._RESET_SELL == (f"A buy of {C.MATERIAL_ADD_RESET_THRESHOLD:.0f}% or more of the "
                               "position resets this trim.")
    assert fts._reset("AAA", fts.KIND_SELL_SIGNAL) == fts._RESET_SELL


def _lot(sh, d, days):
    return {"shares": sh, "buy_date": d, "days_held": days}


def test_t_a10_a_buy_under_the_threshold_keeps_the_anchor_and_a_material_one_moves_it():
    d1, d2 = date(2026, 12, 1), date(2026, 12, 8)
    small = exit_advisor.peak_since_date([_lot(100, d1, 14), _lot(20, d2, 7)])
    big = exit_advisor.peak_since_date([_lot(100, d1, 14), _lot(40, d2, 7)])
    assert (20 / 120) * 100 < C.MATERIAL_ADD_RESET_THRESHOLD <= (40 / 140) * 100
    assert small == d1 and big == d2
    trades = _tr(("SELL", 25, _SALE_DEC3))                   # Thu Dec 3, between the two buys
    row = _row(40.0, shares=75)
    dec_small, _ = _card(row, _bundle(None, state="no_date", peak=small.isoformat()), _ctx(trades))
    dec_big, card_big = _card(row, _bundle(None, state="no_date", peak=big.isoformat()),
                              _ctx(trades))
    assert dec_small["mode"] == "done"                       # the Dec 3 sale is after the Dec 1 buy
    assert dec_big["mode"] == "trim"                         # the material add re-arms the trim
    assert card_big["trim_shares"] == _n(75, _pct())


# ── T-A11  exit netting (same-session sales only) ────────────────────────────────────────

def test_t_a11_the_exit_is_always_sell_all_m_with_an_already_sold_tail():
    # SC4 (lead decision): `Shares` already EXCLUDES a logged sale, so the exit never subtracts:
    # "Sell all {m}" with m the exact shares held now; the sale today is only named in a tail.
    trades = _tr(("SELL", 40, _SALE_TODAY))
    dec, card = _card(_row(25.0, shares=60), _bundle(_iso(3)), _ctx(trades))
    assert dec["mode"] == "exit" and card["shares"] == 60
    assert card["directive"] == (
        "Sell all 60 shares of AAA before close: its composite score is in the Strong Sell zone "
        f"and it reports in 3d ({_fmt(TUE + timedelta(days=3))}) (you already sold 40 shares of "
        "AAA today).")


def test_t_a11_a_sale_as_big_as_the_held_count_never_drops_the_exit():
    trades = _tr(("SELL", 100, _SALE_TODAY))
    ctx = _ctx(trades)
    dec, card = _card(_row(25.0, shares=100), _bundle(_iso(3)), ctx)
    assert dec["mode"] == "exit" and card["shares"] == 100
    assert card["directive"].startswith("Sell all 100 shares of AAA before close:")
    assert not [d for d in ctx.done if d["kind"] == fts.KIND_SELL_SIGNAL]      # no done entry


def test_t_sc10c_an_unreadable_same_session_count_still_says_sell_all_m_with_no_tail():
    trades = _tr(("SELL", float("nan"), _SALE_TODAY))
    dec, card = _card(_row(25.0, shares=100), _bundle(_iso(3)), _ctx(trades))
    assert dec["mode"] == "exit" and card["shares"] == 100
    assert card["directive"] == (
        "Sell all 100 shares of AAA before close: its composite score is in the Strong Sell zone "
        f"and it reports in 3d ({_fmt(TUE + timedelta(days=3))}).")


def test_t_a11_no_ctx_or_an_unread_journal_still_exits_all_shares():
    for ctx in (None, _ctx(None, unread=True)):
        dec, card = _card(_row(25.0, shares=100), _bundle(_iso(3)), ctx)
        assert dec["mode"] == "exit" and card["shares"] == 100
        assert card["directive"].startswith("Sell all 100 shares of AAA before close:")
        assert "you already sold" not in card["directive"]


def test_t_a11_an_earlier_session_sale_never_nets_the_exit():
    trades = _tr(("SELL", 40, _SALE_DEC9))
    dec, card = _card(_row(25.0, shares=100), _bundle(_iso(3), peak=_ANCHOR), _ctx(trades))
    assert dec["mode"] == "exit" and card["shares"] == 100


# ── T-A13  the Playbook relay (fails closed) ─────────────────────────────────────────────

_RELAY_MAYBE_TAIL = " Its report time today is unknown; the card says what to do if it hasn't reported yet."


def _relay(signal="Sell", cover=None, state=None, t="AAA", outcomes=None):
    return _strs(_sst().playbook_relay(t, signal, cover, state, outcomes))


def test_t_a13_a_withheld_signal_fails_closed():
    assert ("No decision on AAA before its report: its composite score is withheld, so 🏠 Act "
            "Today makes no Sell call on it.") in _relay(WITHHELD_SIGNAL, {"AAA": {"exit": True, "shares": None}})


def test_t_a13_an_unreadable_cover_fails_closed():
    assert ("No decision on AAA before its report: 🏠 Act Today couldn't be read, so its Sell "
            "call can't be shown here.") in _relay("Sell", None)


def test_t_a13_a_name_with_no_card_fails_closed():
    # (the Brief's outcomes map is readable and has no entry for the name: fix round 1 B1)
    for cover in ({}, {"BBB": {"exit": True, "shares": None}}):
        assert ("No decision on AAA before its report: 🏠 Act Today has no Sell card on it "
                "today.") in _relay("Sell", cover, outcomes={})


def test_t_a13_an_exit_a_sized_trim_and_an_unsized_trim():
    assert "Sell all of AAA: see its card on 🏠 Act Today." in \
        _relay("Strong Sell", {"AAA": {"exit": True, "shares": None}})
    assert "Trim 25 shares of AAA: see its card on 🏠 Act Today." in \
        _relay("Sell", {"AAA": {"exit": False, "shares": 25}})
    assert "Trim 1 share of AAA: see its card on 🏠 Act Today." in \
        _relay("Sell", {"AAA": {"exit": False, "shares": 1}})
    assert "Trim AAA: see its card on 🏠 Act Today for the size." in \
        _relay("Sell", {"AAA": {"exit": False, "shares": None}})


def test_t_a13_maybe_appends_the_unknown_report_time_sentence():
    # SPEC-CHECK: the shape of `view_entry` is not pinned ("{T: state}" in the Brief key
    # sell_signal_view_states); the report_window state string is assumed.
    assert ("Sell all of AAA: see its card on 🏠 Act Today." + _RELAY_MAYBE_TAIL) in \
        _relay("Strong Sell", {"AAA": {"exit": True, "shares": None}}, rw.MAYBE)
    assert ("Trim 25 shares of AAA: see its card on 🏠 Act Today." + _RELAY_MAYBE_TAIL) in \
        _relay("Sell", {"AAA": {"exit": False, "shares": 25}}, rw.MAYBE)
    assert not any(_RELAY_MAYBE_TAIL in s_ for s_ in
                   _relay("Sell", {"AAA": {"exit": False, "shares": 25}}, rw.OPEN))


# ── T-A14  the percent is read from the constant ─────────────────────────────────────────

def test_t_a14_the_exit_trigger_reads_the_constant(monkeypatch):
    s = _sst()
    for mod in (s, C):
        monkeypatch.setattr(mod, "SELL_SIGNAL_TRIM_PCT", 20.0, raising=False)
    _, card = _card(_row(25.0), _bundle(_iso(3)))
    assert card["trigger"].endswith("the rule is the 20% trim.")
    assert "25%" not in card["trigger"]


# ── the module's own edges ───────────────────────────────────────────────────────────────

def test_read_view_never_raises_and_a_failure_is_none():
    class Boom(dict):
        def items(self):
            raise RuntimeError("boom")
    assert _sst().read_view(Boom(AAA=_bundle(_iso(3))), TUE, NOW) is None


def test_memo_term_moves_with_the_earnings_decision_inputs_and_ignores_a_hold_name():
    s = _sst()
    port = pd.DataFrame([{"Ticker": "AAA", "Signal": "Sell", "Score": 40.0},
                         {"Ticker": "BBB", "Signal": "Hold", "Score": 60.0}])
    held = {"AAA": _bundle(_iso(3)), "BBB": _bundle(_iso(3))}
    base = s.memo_term(held, port)
    assert isinstance(base, tuple)
    assert s.memo_term({**held, "AAA": _bundle(_iso(4))}, port) != base          # the date
    assert s.memo_term({**held, "AAA": _bundle(_iso(3), when="amc")}, port) != base   # the timing
    assert s.memo_term({**held, "AAA": _bundle(_iso(3), state="failed")}, port) != base  # resolved
    strong = port.copy()
    strong.loc[0, "Score"] = 25.0
    assert s.memo_term(held, strong) != base                                      # the bucket
    assert s.memo_term({**held, "BBB": _bundle(_iso(5), when="bmo")}, port) == base   # a Hold name


# ── time-context matrix ──────────────────────────────────────────────────────────────────

SAT = date(2026, 12, 26)
SAT_NOW = _et(2026, 12, 26, 10, 30)


def test_t_t1_saturday_visit_report_monday_unknown_timing_is_conditional_at_mondays_open():
    bundle = _bundle(_iso(2, SAT))                      # Mon Dec 28, days = 2
    view = _view(bundle, SAT, SAT_NOW)
    assert view["days"] == 2
    s = _sst()
    dec, card = _card(_row(25.0), bundle, now=SAT_NOW, today=SAT)
    assert dec["mode"] == "trim" and card["trim_shares"] == _n(100, _pct())
    assert card[s.REPORT_EXIT_KEY]["shares"] == 100
    assert card["trigger"].startswith("Sell at Monday's open.")
    # the day-ahead MAYBE clause says WHEN, and never "before the report" (an 8 pm reader
    # must not take it as a call to sell in extended hours)
    assert "at Monday's open, if it hasn't reported by then" in card["directive"]
    assert "before the report" not in card["directive"]


def test_t_t1_saturday_visit_report_monday_before_the_open_cannot_be_sold_before_it():
    dec, card = _card(_row(25.0), _bundle(_iso(2, SAT), when="bmo"), now=SAT_NOW, today=SAT)
    assert dec["mode"] == "trim" and card["kind"] == "sell_signal"
    assert sst_key("REPORT_EXIT_KEY") not in card


def test_t_t1_saturday_visit_report_monday_after_the_close_exits_at_mondays_open():
    dec, card = _card(_row(25.0), _bundle(_iso(2, SAT), when="amc"), now=SAT_NOW, today=SAT)
    assert dec["mode"] == "exit"
    assert card["directive"] == (
        "Sell all 100 shares of AAA at Monday's open: its composite score is in the Strong Sell "
        "zone and it reports in 2d (Mon Dec 28).")


def test_t_t2_market_holiday_names_the_next_session_and_days_stay_calendar_days():
    xmas, now = date(2026, 12, 25), _et(2026, 12, 25, 10, 30)
    bundle = _bundle(_iso(6, xmas))                     # Thu Dec 31
    assert _view(bundle, xmas, now)["days"] == 6        # calendar days, not sessions
    dec, card = _card(_row(25.0), bundle, now=now, today=xmas)
    assert dec["mode"] == "exit"
    assert card["directive"] == (
        "Sell all 100 shares of AAA at Monday's open: its composite score is in the Strong Sell "
        "zone and it reports in 6d (Thu Dec 31).")


def test_t_t3_dst_change_day_open_vs_maybe_follows_the_et_clock():
    mon = date(2027, 3, 15)                             # the Monday after the spring-forward Sunday
    now = _et(2027, 3, 15, 10, 0)
    s = _sst()
    dec_o, _ = _card(_row(25.0), _bundle(_iso(0, mon), when="amc"), now=now, today=mon)
    dec_m, card_m = _card(_row(25.0), _bundle(_iso(0, mon)), now=now, today=mon)
    assert dec_o["mode"] == "exit"                      # OPEN
    assert dec_m["mode"] == "trim" and s.REPORT_EXIT_KEY in card_m      # MAYBE


def test_t_t3_dst_sunday_visit_with_a_monday_report_is_tomorrows_open():
    sun, now = date(2027, 3, 14), _et(2027, 3, 14, 10, 0)
    _, card = _card(_row(25.0), _bundle(_iso(1, sun)), now=now, today=sun)
    assert card["trigger"].startswith("Sell at tomorrow's open.")


def test_t_t3_a_2330_et_clock_keeps_the_et_date_the_amc_report_is_closed_not_a_new_day():
    # 23:30 EDT on Mon Mar 15 is already Mar 16 in UTC: the ET date must still be day 0, CLOSED
    mon = date(2027, 3, 15)
    now = _et(2027, 3, 15, 23, 30)
    assert now.astimezone(ZoneInfo("UTC")).date() == date(2027, 3, 16)
    dec, card = _card(_row(25.0), _bundle(_iso(0, mon), when="amc"), now=now, today=mon)
    assert dec["mode"] == "trim" and card["kind"] == "sell_signal"


def test_t_t4_day_zero_amc_after_the_close_is_a_trim_and_the_close_edge_is_exact():
    cases = [(_et(2026, 12, 15, 15, 59), "exit"), (_et(2026, 12, 15, 16, 0), "trim"),
             (_et(2026, 12, 15, 17, 30), "trim")]
    for now, want in cases:
        dec, _ = _card(_row(25.0), _bundle(_iso(0), when="amc"), now=now)
        assert dec["mode"] == want, now


def test_t_t4_early_close_day_amc_report_ends_at_the_early_close():
    thu = date(2026, 12, 24)
    for now, want in ((_et(2026, 12, 24, 12, 59), "exit"), (_et(2026, 12, 24, 13, 5), "trim")):
        dec, _ = _card(_row(25.0), _bundle(_iso(0, thu), when="amc"), now=now, today=thu)
        assert dec["mode"] == want, now


def test_t_t5_day_zero_bmo_is_a_trim_and_a_day_one_bmo_report_is_still_an_exit():
    for now in (_et(2026, 12, 15, 8, 0), _et(2026, 12, 15, 10, 0)):    # CLOSED, OUT
        dec, _ = _card(_row(25.0), _bundle(_iso(0), when="bmo"), now=now)
        assert dec["mode"] == "trim", now
    dec, card = _card(_row(25.0), _bundle(_iso(1), when="bmo"))        # Wed bmo, seen Tue 10:00
    assert dec["mode"] == "exit"
    assert " before today's close:" in card["directive"]


def test_t_t7b_read_view_with_no_clock_is_pure_and_a_day_zero_name_stays_in_the_window(monkeypatch):
    # the pure fallback: no clock, no report state, so the name is counted in the window (a Strong
    # Sell exits). It must not read the wall clock itself (the caller supplies the fallback).
    from stock_analyzer import market_time
    monkeypatch.setattr(market_time, "now_et", lambda: (_ for _ in ()).throw(AssertionError("wall clock")))
    s = _sst()
    v = s.read_view({"AAA": _bundle(_iso(0), when="bmo")}, TUE, None)
    assert v is not None and v["AAA"]["report"] is None
    dec = s.decide("AAA", _row(25.0), v["AAA"], None, NOW)
    assert dec["mode"] == "exit"


# ── fix round 1, B2: the done line honours another sale and a conditional-only card ───────

_OTHER_STANDS = "The other sale of AAA on today's Brief stands."
_COND_SAYS = "Its Act Today card says what to do with the rest of AAA before its report."


def _done_ctx(*tickers):
    c = fts.Ctx()
    for t in tickers:
        c.record(fts.KIND_SELL_SIGNAL, t, 25, _pct())
    return c


def test_b2_a_done_name_beside_another_sale_says_that_sale_stands():
    s = _sst()
    (line,) = s.done_text(_done_ctx("AAA"), other_sale={"AAA"})
    assert _OTHER_STANDS in line and "Hold the rest." not in line
    # a name not in other_sale keeps the hold tail
    (line2,) = s.done_text(_done_ctx("AAA"), other_sale={"BBB"})
    assert "Hold the rest." in line2


def test_b2_a_done_name_with_a_conditional_card_points_at_the_card():
    s = _sst()
    (line,) = s.done_text(_done_ctx("AAA"), conditional={"aaa"})       # case-insensitive
    assert _COND_SAYS in line and "Hold the rest." not in line
    # beside another sale too: the stands variant is kept and the pointer is appended
    (line2,) = s.done_text(_done_ctx("AAA"), other_sale={"AAA"}, conditional={"AAA"})
    assert _OTHER_STANDS in line2 and line2.endswith(_COND_SAYS)
    assert "Hold the rest." not in line2


def test_b2_two_done_names_are_two_lines_and_a_non_ctx_is_empty():
    s = _sst()
    lines = s.done_text(_done_ctx("AAA", "BBB"), other_sale={"BBB"})
    assert len(lines) == 2
    assert "Hold the rest." in lines[0] and "no further trim on AAA" in lines[0]
    assert "The other sale of BBB on today's Brief stands." in lines[1]
    assert s.done_text(None) == [] and s.done_text("x") == []


def test_b2_a_failure_in_the_done_line_is_none_not_an_empty_list(monkeypatch):
    s = _sst()

    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(s._fts, "done_text", boom)
    assert s.done_text(_done_ctx("AAA")) is None


def test_b2_a_sub_share_name_with_a_conditional_card_does_not_say_it_holds():
    dec, card = _card(_row(25.0, shares=3), _bundle(_iso(0)))
    assert dec["mode"] == "subshare" and dec["cond"]
    assert dec["line"] == (
        f"No Sell-signal trim on AAA: {_pct():.0f}% of its 3 shares is under one whole share. "
        "Its Act Today card says what to do before its report.")
    assert "so it holds" not in dec["line"]
    # without a conditional leg the line is unchanged
    dec2, _ = _card(_row(40.0, shares=3), _bundle(_iso(20)))
    assert dec2["mode"] == "subshare" and dec2["cond"] is None
    assert dec2["line"].endswith("so it holds.")


def test_b2_names_with_other_sale_ignores_a_conditional_only_sell_card():
    from stock_analyzer import risk_off_pace
    trades = _tr(("SELL", 25, _SALE_TODAY))
    dec, card = _card(_row(25.0, shares=75), _bundle(_iso(0)), _ctx(trades))
    assert card is not None and card["report_conditional"] is True
    assert risk_off_pace.names_with_other_sale([card], [], ["AAA"]) == frozenset()


# ── fix round 1, lead finding: the conditional-only exit card is labelled SELL ────────────

def test_lead_a_conditional_only_exit_card_is_labelled_sell_and_a_trim_one_stays_trim():
    from stock_analyzer import conditional_exit as ce
    trades = _tr(("SELL", 25, _SALE_TODAY))
    dec, card = _card(_row(25.0, shares=75), _bundle(_iso(0)), _ctx(trades))
    assert rw.is_conditional_trim(card) and card["report_conditional"] is True
    assert card["action"] == "SELL — Sell signal before earnings"
    assert card["kind"] == "sell_signal"                    # routing is by kind, never the label
    # the sub-share Strong Sell MAYBE conditional exit too
    _, card3 = _card(_row(25.0, shares=3), _bundle(_iso(0)))
    assert card3["action"] == "SELL — Sell signal before earnings"
    # the conditional "sell k more" trim keeps TRIM
    trades2 = _tr(("SELL", 25, _SALE_DEC9))
    _, card2 = _card(_row(40.0, shares=75), _bundle(_iso(0), peak=_ANCHOR), _ctx(trades2))
    assert rw.is_conditional_trim(card2) and card2["action"] == "TRIM — Sell signal before earnings"
    # the movers badge stays "act" for a conditional card (it sells nothing definite), while the
    # definite Strong Sell exit card is still a "sell" badge
    assert ce.mover_badge(card) == "act" and ce.mover_badge(card2) == "act"
    _, exit_card = _card(_row(25.0, shares=100), _bundle(_iso(3)))
    assert exit_card["kind"] == "sell_signal_exit" and ce.mover_badge(exit_card) == "sell"


# ── fix round 1, N2: an error is not "its share count couldn't be read" ───────────────────

def test_n2_a_decide_error_says_the_check_could_not_run(monkeypatch):
    s = _sst()

    def boom(*a, **k):
        raise RuntimeError("boom")
    with monkeypatch.context() as mp:
        mp.setattr(s, "_decide", boom)
        dec = s.decide("AAA", _row(40.0), _view(_bundle(_iso(3))), None, NOW)
    assert dec["mode"] == "unread_count"
    assert dec["line"] == ("No decision on AAA's Sell signal: the check couldn't run today, so no "
                           "trim is decided.")
    assert "share count" not in dec["line"]
    # a genuinely unreadable count keeps its own line
    dec2 = s.decide("AAA", _row(40.0, shares=None), _view(_bundle(_iso(3))), None, NOW)
    assert "share count couldn't be read" in dec2["line"]


# ── fix round 1, N5: "sell k more" only when something was sold ──────────────────────────

def test_n5_the_conditional_trim_says_more_only_when_a_sale_already_counts():
    # m=3: 25% floors to 0 (sub-share) and nothing was sold: "sell 1 share", not "1 more share"
    dec, card = _card(_row(40.0, shares=3), _bundle(_iso(0)))
    assert dec["mode"] == "subshare" and dec["cond"] == {"kind": "trim", "shares": 1}
    assert card["directive"] == ("If it hasn't reported yet, sell 1 share before the report: the "
                                 f"pre-report trim is {C.EARNINGS_WEAK_TRIM_PCT:.0f}%.")
    assert " more " not in card["directive"]
    # an earlier counted sale: "more" stays
    trades = _tr(("SELL", 25, _SALE_DEC9))
    dec2, card2 = _card(_row(40.0, shares=75), _bundle(_iso(0), peak=_ANCHOR), _ctx(trades))
    assert dec2["mode"] == "done" and "sell 25 more shares" in card2["directive"]
    # a sale whose count couldn't be read is still "a sale": "more" stays
    trades3 = _tr(("SELL", float("nan"), _SALE_DEC9))
    dec3, card3 = _card(_row(40.0, shares=75), _bundle(_iso(0), peak=_ANCHOR), _ctx(trades3))
    if dec3["mode"] == "done_unknown" and card3 is not None:
        assert " more " in card3["directive"]


# ── fix round 1, N10: a score just under the Hold edge never prints the edge number ───────

def test_n10_a_score_just_below_the_hold_edge_never_rounds_up_to_the_edge_in_the_why():
    score = C.COMPOSITE_HOLD - 0.4
    _, card = _card(_row(score), _bundle(_iso(20)))
    assert card is not None
    assert f"{C.COMPOSITE_HOLD:.0f}/100" not in card["why"]


# ── fix round 1b: clause_text, the stored conditional leg, fold_conditional, the "more" flag ──

def _cc(card):
    c = card["sell_signal_cond"]
    return _sst().clause_text(c["kind"], c["shares"], deadline=c["deadline"], ahead=c["ahead"],
                              by=c["by"], more=c["more"])


def test_r1b_f_clause_text_is_byte_identical_to_the_old_clause_in_every_case():
    # exit, not ahead
    _, c1 = _card(_row(25.0, shares=75), _bundle(_iso(0)), _ctx(_tr(("SELL", 25, _SALE_TODAY))))
    assert _cc(c1) == (" If it hasn't reported yet, sell all 75 shares before the report: a Strong "
                       "Sell is not held through its report.")
    assert c1["directive"] == _cc(c1).strip()
    # trim with an earlier sale: "more"
    _, c2 = _card(_row(40.0, shares=75), _bundle(_iso(0), peak=_ANCHOR),
                  _ctx(_tr(("SELL", 25, _SALE_DEC9))))
    assert _cc(c2) == (" If it hasn't reported yet, sell 25 more shares before the report: the "
                       "pre-report trim is 50%.")
    # trim with nothing sold: no "more"
    _, c3 = _card(_row(40.0, shares=3), _bundle(_iso(0)))
    assert _cc(c3) == (" If it hasn't reported yet, sell 1 share before the report: the "
                       "pre-report trim is 50%.")
    # a later-session report (ahead): says WHEN
    _, c4 = _card(_row(25.0, shares=100), _bundle(_iso(2, SAT)), None, SAT_NOW, SAT)
    if c4 is not None and "sell_signal_cond" in c4:
        assert _cc(c4).startswith(" Sell all 100 shares at ")


def test_r1b_the_conditional_only_card_stores_the_leg_the_fold_needs():
    _, card = _card(_row(25.0, shares=75), _bundle(_iso(0)), _ctx(_tr(("SELL", 25, _SALE_TODAY))))
    c = card["sell_signal_cond"]
    assert set(c) == {"kind", "shares", "deadline", "ahead", "by", "more"}
    assert c["kind"] == "exit" and c["shares"] == 75 and c["ahead"] is False
    assert card[_sst().REPORT_EXIT_KEY]["shares"] == 75


def _det_card(d=18, folded=True):
    c = {"kind": "deterioration_trim", "ticker": "AAA", "trim_shares": d,
         "directive": "Trim into the weakness (18 of 75 shares).", "action": "TRIM — Deterioration"}
    if folded:
        c["directive_folded"] = "Trim into the weakness."
    return c


def _cond_trim_card(k=25):
    trades = _tr(("SELL", 25, _SALE_DEC9))
    _, card = _card(_row(40.0, shares=75), _bundle(_iso(0), peak=_ANCHOR), _ctx(trades))
    assert card["sell_signal_cond"]["shares"] == 25
    if k != 25:
        card = dict(card)
        card["sell_signal_cond"] = dict(card["sell_signal_cond"], shares=k)
    return card


def test_r1b_fold_a_trim_leg_is_k_minus_d_and_the_clause_rides_on_both_directives():
    s = _sst()
    det, cond = _det_card(18), _cond_trim_card(25)
    det_before = dict(det)
    out = s.fold_conditional(det, cond)
    assert det == det_before and out is not det                    # never mutates
    assert out["trim_shares"] == 18 and out["kind"] == "deterioration_trim"
    assert "report_conditional" not in out                         # still a definite sale of d
    assert out["directive"].endswith(
        " If it hasn't reported yet, sell 7 more shares before the report: the pre-report trim "
        "is 50%.")
    # B-F: the clause is NOT baked into the size-free text; it rides in `fold_tail` (base d = 18)
    assert out["directive_folded"] == "Trim into the weakness."
    assert out["fold_tail"] == {"cond": {"kind": "trim", "shares": 7,
                                         "deadline": "before the report", "ahead": False,
                                         "by": out["fold_tail"]["cond"]["by"], "more": True,
                                         "n": 18},
                                "su_clause": None, "rider": None}
    assert out[s.REPORT_TRIM_KEY]["shares"] == 7 and s.REPORT_EXIT_KEY not in out
    assert "sell_signal_fold_error" not in out


def test_r1b_fold_an_exit_leg_is_unchanged_sell_all():
    s = _sst()
    trades = _tr(("SELL", 25, _SALE_TODAY))
    _, cond = _card(_row(25.0, shares=75), _bundle(_iso(0)), _ctx(trades))
    out = s.fold_conditional(_det_card(18), cond)
    # the same card already sells d of the m shares: no count ("sell all of it"), key keeps m
    assert out["directive"].endswith(
        " If it hasn't reported yet, sell all of it before the report: a Strong Sell is not held "
        "through its report.")
    assert "sell all 75" not in out["directive"] and "75" not in out["directive_folded"]
    assert out[s.REPORT_EXIT_KEY]["shares"] == 75 and s.REPORT_TRIM_KEY not in out


def test_r1b_fold_k_at_or_below_d_is_no_clause_and_no_key():
    s = _sst()
    for d in (25, 30):
        det = _det_card(d)
        out = s.fold_conditional(det, _cond_trim_card(25))
        assert out["directive"] == det["directive"] and out["directive_folded"] == det["directive_folded"]
        assert s.REPORT_TRIM_KEY not in out and s.REPORT_EXIT_KEY not in out
        assert "sell_signal_fold_error" not in out


def test_r1b_fold_an_unreadable_d_keeps_k_unchanged():
    s = _sst()
    for bad in (None, 0, 2.5, "x"):
        out = s.fold_conditional(_det_card(bad), _cond_trim_card(25))
        assert out[s.REPORT_TRIM_KEY]["shares"] == 25, bad
        assert "sell 25 " in out["directive"]


def test_r1b_fold_never_raises_and_flags_the_error_with_the_card_unchanged():
    s = _sst()
    det = _det_card(18)
    for bad_cond in (None, {}, {"sell_signal_cond": "x"}):
        out = s.fold_conditional(det, bad_cond)
        assert out["sell_signal_fold_error"] is True
        assert out["directive"] == det["directive"]
    assert "sell_signal_fold_error" not in det


def test_r1b_the_outcome_carries_the_more_flag_and_the_relay_honours_it():
    s = _sst()
    dec, card = _card(_row(40.0, shares=3), _bundle(_iso(0)))
    o = s.outcome(dec, card)
    assert o["cond"]["more"] is False
    r = s.playbook_relay("AAA", "Sell", {}, None, {"AAA": o})
    assert r["kind"] == "conditional"
    assert r["text"] == ("If AAA hasn't reported yet, sell 1 share of it before the report: see "
                         "its card on 🏠 Act Today.")
    dec2, card2 = _card(_row(40.0, shares=75), _bundle(_iso(0), peak=_ANCHOR),
                        _ctx(_tr(("SELL", 25, _SALE_DEC9))))
    o2 = s.outcome(dec2, card2)
    assert o2["cond"]["more"] is True
    assert "sell 25 more shares of it" in s.playbook_relay("AAA", "Sell", {}, None, {"AAA": o2})["text"]


# ── fix round 2, R2-B1: the fold carries the conditional stop's stop_watch sentence ──────────

_STOP_TEXT = ("Stop: the price went below the stop today but not at a completed close; for any "
              "shares you keep, sell at tomorrow's open only if it closes below the stop.")


def _with_stop(card):
    c = dict(card)
    c["stop_watch"] = {"breach_timing": {"x": 1}, "text": _STOP_TEXT}
    c["trigger"] = f"{c.get('trigger', '')} {_STOP_TEXT}".strip()
    return c


def test_r2_b1_fold_carries_stop_watch_and_its_trigger_sentence_once():
    s = _sst()
    det = dict(_det_card(18), trigger="If it keeps closing below the trend, exit the rest.")
    out = s.fold_conditional(det, _with_stop(_cond_trim_card(25)))
    assert out["stop_watch"] == {"breach_timing": {"x": 1}, "text": _STOP_TEXT}
    assert out["trigger"] == f"If it keeps closing below the trend, exit the rest. {_STOP_TEXT}"
    assert out["trigger"].count(_STOP_TEXT) == 1
    # also when the leg is dropped as already met (k <= d): the stop sentence is not lost
    out2 = s.fold_conditional(dict(det, trim_shares=30), _with_stop(_cond_trim_card(25)))
    assert s.REPORT_TRIM_KEY not in out2 and out2["trigger"].count(_STOP_TEXT) == 1
    assert out2["stop_watch"]["text"] == _STOP_TEXT
    # a det card that already carries its own stop_watch keeps it and doubles nothing
    own = dict(det, stop_watch={"breach_timing": None, "text": "own"}, trigger="t own")
    out3 = s.fold_conditional(own, _with_stop(_cond_trim_card(25)))
    assert out3["stop_watch"]["text"] == "own" and out3["trigger"] == "t own"
    # no stop on the conditional card: nothing added
    out4 = s.fold_conditional(det, _cond_trim_card(25))
    assert "stop_watch" not in out4 and out4["trigger"] == det["trigger"]


# ── fix round 2, R2-B2: no "Hold the rest." beside a conditional leg, on any kind's line ──────

def _fts_done(*kinds_t):
    c = fts.Ctx()
    for kind, t in kinds_t:
        c.record(kind, t, 25, 25.0, when="since its Tue Dec 1 peak")
    return c.done


def test_r2_b2_the_pointer_sentence_has_one_definition():
    from stock_analyzer import risk_off_session as ros_
    assert ros_.CARD_SAYS == "Its Act Today card says what to do with the rest of {t} before its report."
    assert _sst()._CARD_SAYS is ros_.CARD_SAYS
    assert ros_.point_at_card("x. Hold the rest. y", "AAA").count("Hold the rest.") == 0
    assert ros_.point_at_card("x.", "AAA") == "x. " + ros_.CARD_SAYS.format(t="AAA")


@pytest.mark.parametrize("kind", [fts.KIND_DETERIORATION, fts.KIND_SELL_SIGNAL])
def test_r2_b2_a_fixed_trim_done_line_and_hold_item_point_at_the_card(kind):
    done = _fts_done((kind, "AAA"))
    base_line = fts.done_text(done, kind=kind)
    assert "Hold the rest." in base_line
    line = fts.done_text(done, kind=kind, conditional={"aaa"})
    assert _COND_SAYS in line and "Hold the rest." not in line
    (item,) = fts.hold_items(done, conditional={"AAA"})
    assert _COND_SAYS in item["directive"] and "Hold the rest." not in item["directive"]
    # the other sale standing: stands variant first, the pointer appended after it
    line2 = fts.done_text(done, kind=kind, other_sale={"AAA"}, conditional={"AAA"})
    assert "The other sale of AAA on today's Brief stands." in line2 and _COND_SAYS in line2
    assert "Hold the rest." not in line2
    # a name that isn't conditional keeps its tail, and the default is byte-identical
    assert fts.done_text(done, kind=kind, conditional={"BBB"}) == base_line
    assert fts.hold_items(done, conditional={"BBB"}) == fts.hold_items(done) == fts.hold_items(done, conditional=())


def test_r2_b2_the_profit_lock_kind_is_covered_too():
    done = _fts_done((fts.KIND_PROFIT_LOCK, "AAA"))
    (item,) = fts.hold_items(done, conditional={"AAA"})
    assert "Hold the rest." not in item["directive"] and _COND_SAYS in item["directive"]


def _ro_done(*ts):
    return [{"ticker": t, "sold": 25} for t in ts]


def _ro_held(t):
    return {"ticker": t, "anchor": date(2026, 12, 9), "anchor_close": 500.0, "level": 475.0,
            "free_from": date(2027, 1, 20)}


def test_r2_b2_the_risk_off_done_line_and_hold_item_point_at_the_card():
    from stock_analyzer import risk_off_pace as rop
    done = _ro_done("AAA")
    plain_text, plain_items = rop.settle_lines(done, [], frozenset())
    assert "Hold the rest." in plain_text
    # default (no conditional) is byte-identical
    assert rop.settle_lines(done, [], frozenset(), conditional=()) == (plain_text, plain_items)
    text, items = rop.settle_lines(done, [], frozenset(), conditional={"AAA"})
    assert _COND_SAYS in text and "Hold the rest." not in text
    (it,) = items
    assert _COND_SAYS in it["directive"] and "Hold the rest." not in it["directive"]
    # beside another sale as well
    text2, _ = rop.settle_lines(done, [], {"AAA"}, conditional={"AAA"})
    assert "The other sale of AAA on today's Brief stands." in text2 and _COND_SAYS in text2
    assert "Hold the rest." not in text2


def test_r2_b2_a_multi_name_risk_off_line_splits_out_the_conditional_name_only():
    from stock_analyzer import risk_off_pace as rop
    text, _ = rop.settle_lines(_ro_done("AAA", "BBB"), [], frozenset(), conditional={"AAA"})
    assert _COND_SAYS in text
    assert text.count("Hold the rest.") == 1                 # BBB keeps its own tail
    assert "BBB" in text.split(_COND_SAYS)[0] or "BBB" in text


def test_r2_b2_a_held_risk_off_line_and_its_hold_item_point_at_the_card():
    from stock_analyzer import risk_off_pace as rop
    text, items = rop.settle_lines([], [_ro_held("AAA")], frozenset(), conditional={"AAA"})
    assert _COND_SAYS in text and "Hold the rest." not in text
    assert "Next trim of AAA" in text                         # the rest of the held line stays
    (it,) = items
    assert _COND_SAYS in it["directive"] and "Hold the rest." not in it["directive"]
    plain, _ = rop.settle_lines([], [_ro_held("AAA")], frozenset())
    assert "Hold the rest." in plain

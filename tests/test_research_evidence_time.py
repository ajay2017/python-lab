"""A8 ResearchReportPack C1-b2b: the time-bound evidence sections of `research_report.build_evidence`
(as_of, move, stretch, history) plus `sector_fund_for` and the position's open-since row.

Pinned here (the CLAUDE.md time-context matrix, with hardcoded oracle dates): the as-of session on a
Saturday, after Christmas with the Thanksgiving anchors, across both DST changes, with a partial bar
that never enters, after the close, on the UTC-midnight edge and with a naive clock; a missing close
reads "not read" and is never shifted; the move table's windows come from the dock's own windows and
its headers from those windows and the anchor days; no volume ratio, no parity claim; the stretch
section's G-40 line is `build_core`'s own stretch row and its facts come from the as-of row, never the
last row; the history section relays the journal's round trips (no vs-SPY, no wins / losses, the last
exit line absent beside a sale); the open-since row. No network, no DB, no app.py.
"""
from __future__ import annotations

import copy
import datetime
import logging

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import constants as C
from stock_analyzer import market_trend, portfolio, ticker_history
from stock_analyzer import research_report as rr
from stock_analyzer.data import previous_trading_day
from stock_analyzer.technicals import compute_indicators
from tests import test_buy_decision as TB
from tests.test_research_evidence import (
    BAD_WORDS, _GARBAGE, _all_strings, _by, _eb, _ev, _etf_eb, _home,
)
from tests.test_research_report import (
    HOME_AT, T, _buy_rl, _by_cases, _held_rl, _rl, _walk_strings, _with_decision,
)

pytestmark = pytest.mark.fast

ET = TB.ET
D = datetime.date
NEW = ("as_of", "move", "stretch", "history")
MON = datetime.datetime(2026, 12, 28, 11, 0, tzinfo=ET)          # Mon, the day after Christmas
MON_TODAY = D(2026, 12, 28)
AS_OF_MON = D(2026, 12, 24)                                       # Thu
SELL_BYS = ("act_sell", "reduce", "stop_breached")


# ───────────────────────────── fixtures ─────────────────────────────
def _sessions(end, n):
    out = [end]
    while len(out) < n:
        out.append(previous_trading_day(out[-1]))
    return out[::-1]


def _frame(end, n=70, base=100.0, step=1.0, vol=1_000_000.0, drop=(), extra=None, nan=()):
    """Daily bars for the `n` NYSE sessions ending on `end`: close = base + step * (session index),
    open = close - 0.5, so every move is known in closed form. `drop` removes sessions, `nan` blanks a
    close, `extra` {date: close} adds rows (a partial bar, a pre-market row)."""
    days = _sessions(end, n)
    closes = {d: base + step * i for i, d in enumerate(days)}
    closes.update(extra or {})
    rows = sorted((d, c) for d, c in closes.items() if d not in drop)
    idx = pd.DatetimeIndex([pd.Timestamp(d) for d, _ in rows])
    close = np.array([float("nan") if d in nan else c for d, c in rows])
    return pd.DataFrame({"Open": close - 0.5, "High": close + 1.0, "Low": close - 1.0, "Close": close,
                         "Volume": np.full(len(rows), vol)}, index=idx)


def _pct(frame, end, anchor):
    c = frame["Close"]
    return (c[pd.Timestamp(end)] / c[pd.Timestamp(anchor)] - 1) * 100


def _cells(sec, key):
    return next(r for r in sec["rows"] if r["key"] == key)["cells"]


def _row(sec, key):
    return next(r for r in sec["rows"] if r["key"] == key)


def _bundle_for(frame, **over):
    return _eb(df=compute_indicators(frame), **over)


def _mv(frame=None, *, now=MON, today=MON_TODAY, fund=None, index=None, rl=None, **over):
    frame = _frame(AS_OF_MON) if frame is None else frame
    kw = dict(now_et=now, today=today, bundle=_eb(df=frame), fund_frame=fund, index_frame=index, **over)
    return _ev(rl or _buy_rl(), **kw)["move"]


def _sctx_rl(sector, classified=True, **extra):
    return _with_decision(_buy_rl(), sctx={"sector": sector, "classified": classified, **extra})


_TRADE_COLS = ["id", "ticker", "action", "shares", "price", "traded_at", "realized_pnl",
               "user_thesis", "lesson"]


def _trades(*rows):
    data = [{**{c: None for c in _TRADE_COLS}, "id": i + 1, "ticker": T, **r} for i, r in enumerate(rows)]
    return pd.DataFrame(data, columns=_TRADE_COLS)


BUY1 = dict(action="BUY", shares=10, price=80.0, traded_at="2026-12-01T15:00:00+00:00")
SELL1 = dict(action="SELL", shares=10, price=100.0, traded_at="2026-12-10T15:00:00+00:00",
             realized_pnl=200.0)
CLOSED_TRIP = (BUY1, SELL1)


def _hist(trades, *, rl=None, today=MON_TODAY, **over):
    return _ev(rl or _buy_rl(), trades_df=trades, today=today, now_et=MON, **over)["history"]


# ═══════════════ the builder contract ═══════════════════════════════════════════════════
def test_the_key_set_is_the_eleven_sections_disjoint_from_the_core():
    out = _ev(_buy_rl())
    assert set(out) == {"ticker", *rr.EVIDENCE_SECTIONS} and len(rr.EVIDENCE_SECTIONS) == 11
    assert set(NEW) <= set(rr.EVIDENCE_SECTIONS)
    assert set(rr.EVIDENCE_SECTIONS).isdisjoint(rr.SECTIONS)


def test_the_windows_are_the_docks_own_windows():
    # the move table reads these two (never a literal); the oracle dates below assume them
    assert market_trend._ONE_WEEK_SESSIONS == 5
    assert C.TREND_RETURN_SESSIONS == 20


@pytest.mark.parametrize("name", ["_as_of", "_move", "_stretch", "_history"])
def test_a_time_section_that_raises_is_unavailable_logged_and_isolated(monkeypatch, caplog, name):
    ok = _ev(_buy_rl(), home_row=_home())

    def boom(c):
        raise RuntimeError("x")
    monkeypatch.setattr(rr, name, boom)
    with caplog.at_level(logging.WARNING, logger="stock_analyzer.research_report"):
        out = _ev(_buy_rl(), home_row=_home())
    key = {"_as_of": "as_of"}.get(name, name.lstrip("_"))
    assert out[key] == {"state": "unavailable", "why": "this part of the report couldn't be built"}
    assert [r for r in caplog.records if r.exc_info]
    for s in rr.EVIDENCE_SECTIONS:
        if s != key:
            assert out[s] == ok[s], s


def test_garbage_for_every_time_argument_still_returns_every_key():
    base = dict(ticker=T, bundle=_eb(), now_et=MON, today=MON_TODAY, home_row=_home(),
                home_built_at=HOME_AT, saved_research=[], trades_df=_trades(*CLOSED_TRIP),
                fund_frame=_frame(AS_OF_MON), index_frame=_frame(AS_OF_MON), index_symbol="^GSPC")
    for name in ("now_et", "today", "trades_df", "fund_frame", "index_frame", "index_symbol", "bundle"):
        for bad in _GARBAGE:
            out = rr.build_evidence(_buy_rl(), **{**base, name: bad})
            assert set(out) == {"ticker", *rr.EVIDENCE_SECTIONS}, (name, bad)
            for s in rr.EVIDENCE_SECTIONS:
                assert out[s]["state"] in rr.SECTION_STATES and "why" in out[s], (name, bad, s)


def test_the_builder_never_mutates_the_frames():
    tr, fund, idx = _trades(*CLOSED_TRIP), _frame(AS_OF_MON), _frame(AS_OF_MON, step=2.0)
    b = _eb(df=_frame(AS_OF_MON))
    before = [x.copy() for x in (tr, fund, idx, b["df"])]
    _ev(_held_rl(), bundle=b, home_row=_home(), trades_df=tr, fund_frame=fund, index_frame=idx,
        now_et=MON, today=MON_TODAY)
    for was, now in zip(before, (tr, fund, idx, b["df"])):
        assert was.equals(now)


# ═══════════════ as_of: the time-context matrix ═════════════════════════════════════════
def _et(*a):
    return datetime.datetime(*a, tzinfo=ET)


def _utc(*a):
    return datetime.datetime(*a, tzinfo=datetime.timezone.utc)


@pytest.mark.parametrize("now, today, want", [
    (_et(2026, 12, 19, 12, 0), D(2026, 12, 19), "2026-12-18"),     # Saturday noon -> Friday
    (_et(2026, 12, 28, 11, 0), D(2026, 12, 28), "2026-12-24"),     # Monday after Christmas -> Thursday
    (_et(2026, 11, 27, 10, 0), D(2026, 11, 27), "2026-11-25"),     # the Friday after Thanksgiving
    (_et(2026, 11, 26, 10, 0), D(2026, 11, 26), "2026-11-25"),     # Thanksgiving itself
    (_et(2026, 11, 1, 12, 0), D(2026, 11, 1), "2026-10-30"),       # the Sunday DST ended
    (_et(2026, 3, 9, 9, 0), D(2026, 3, 9), "2026-03-06"),          # the Monday after DST began
    (_et(2026, 12, 22, 11, 0), D(2026, 12, 22), "2026-12-21"),     # in session
    (_et(2026, 12, 22, 17, 0), D(2026, 12, 22), "2026-12-21"),     # after the close: still the 21st
    (_utc(2026, 12, 19, 2, 30), D(2026, 12, 18), "2026-12-17"),    # Fri 9:30 PM ET: Thursday
    (_utc(2026, 12, 19, 5, 30), D(2026, 12, 19), "2026-12-18"),    # Sat 12:30 AM ET: Friday
])
def test_as_of_session_oracle_dates(now, today, want):
    out = _ev(_buy_rl(), now_et=now, today=today)
    assert out["as_of"]["state"] == "ok" and out["as_of"]["as_of"] == want
    assert out["move"]["as_of"] == want and out["stretch"]["as_of"] == want


def test_a_naive_clock_makes_the_clock_sections_unavailable_and_nothing_else():
    naive = datetime.datetime(2026, 12, 28, 11, 0)
    out = _ev(_buy_rl(), now_et=naive, today=MON_TODAY, trades_df=_trades(*CLOSED_TRIP))
    for s in ("as_of", "move", "stretch"):
        assert out[s] == {"state": "unavailable", "why": "the clock couldn't be read"}, s
    assert out["history"]["state"] == "ok"


@pytest.mark.parametrize("now, phase, built", [
    (_et(2026, 12, 28, 8, 0), "before the Mon Dec 28 open", "Report built 8:00 AM ET on Mon Dec 28"),
    (_et(2026, 12, 28, 11, 0), "open; closes 4:00 PM ET", "Report built 11:00 AM ET on Mon Dec 28"),
    (_et(2026, 12, 24, 10, 0), "open; closes 1:00 PM ET", "Report built 10:00 AM ET on Thu Dec 24"),
    (_et(2026, 12, 24, 14, 0), "after the Thu Dec 24 close", "Report built 2:00 PM ET on Thu Dec 24"),
    (_et(2026, 12, 28, 16, 30), "after the Mon Dec 28 close", "Report built 4:30 PM ET on Mon Dec 28"),
    (_et(2026, 12, 19, 12, 0), "market closed; next session Mon Dec 21",
     "Report built 12:00 PM ET on Sat Dec 19"),
    (_et(2026, 12, 25, 12, 0), "market closed; next session Mon Dec 28",
     "Report built 12:00 PM ET on Fri Dec 25"),
])
def test_as_of_block_phase_and_built_lines(now, phase, built):
    sec = _ev(_buy_rl(), now_et=now, today=now.date())["as_of"]
    assert sec["phase"] == phase and sec["built"] == built


def test_as_of_block_price_line_tables_line_and_home_stamp():
    last = _frame(D(2026, 12, 28))                         # includes Monday's in-session bar
    sec = _ev(_buy_rl(), now_et=MON, today=MON_TODAY, bundle=_eb(df=last),
              home_built_at=HOME_AT)["as_of"]
    assert sec["price"] == "Price: the last price of the Mon Dec 28 session (session open)"
    assert sec["tables"] == "Tables use completed sessions through Thu Dec 24."
    assert sec["home"] == "🏠 Home's figures: built Mon Dec 21 10:42 AM ET."
    assert sec["stale"] is None and sec["state"] == "ok"
    after = _ev(_buy_rl(), now_et=_et(2026, 12, 28, 16, 30), today=MON_TODAY,
                bundle=_eb(df=last))["as_of"]
    assert after["price"] == "Price: the last price of the Mon Dec 28 session"
    # data that ends before the session now open never claims the session is open
    old = _ev(_buy_rl(), now_et=MON, today=MON_TODAY, bundle=_eb(df=_frame(AS_OF_MON)))["as_of"]
    assert old["price"] == "Price: the last price of the Thu Dec 24 session"
    nothing = _ev(_buy_rl(), now_et=MON, today=MON_TODAY, bundle=_eb(df=None))["as_of"]
    assert nothing["price"] == "Price: the date of the last price couldn't be read"


def test_as_of_block_stale_copy_and_no_home_stamp_recorded():
    sec = _ev(_buy_rl(), now_et=MON, today=MON_TODAY, bundle=_eb(stale_as_of="2026-12-18"))["as_of"]
    assert sec["stale"] == "Price and history from the saved copy of Fri Dec 18."
    assert sec["home"] == "🏠 Home's figures: build time not recorded."
    odd = _ev(_buy_rl(), now_et=MON, today=MON_TODAY, bundle=_eb(stale_as_of=3))["as_of"]
    assert odd["stale"] == "Price and history from a saved copy."


# ═══════════════ move ═══════════════════════════════════════════════════════════════════
def test_move_headers_come_from_the_windows_and_the_anchor_days_after_christmas():
    sec = _mv()
    labels = [c["label"] for c in sec["columns"]]
    assert labels == ["Thu Dec 24 close", "5 sessions (from the Thu Dec 17 close)",
                      "20 sessions (from the Wed Nov 25 close)"]
    assert [c["anchor"] for c in sec["columns"]] == ["2026-12-23", "2026-12-17", "2026-11-25"]
    assert [c["sessions"] for c in sec["columns"]] == [1, 5, 20]
    assert sec["footer"] == ("Every row ends on the Thu Dec 24 close; a missing close reads 'not "
                             "read', never a nearby day.")


def test_move_headers_follow_monkeypatched_windows_and_carry_no_week_word(monkeypatch):
    monkeypatch.setattr(market_trend, "_ONE_WEEK_SESSIONS", 3)
    monkeypatch.setattr(C, "TREND_RETURN_SESSIONS", 7)
    labels = [c["label"] for c in _mv()["columns"]]
    assert labels == ["Thu Dec 24 close", "3 sessions (from the Mon Dec 21 close)",
                      "7 sessions (from the Tue Dec 15 close)"]
    monkeypatch.setattr(market_trend, "_ONE_WEEK_SESSIONS", 1)
    sec = _mv()
    assert sec["columns"][1]["label"] == "1 session (from the Wed Dec 23 close)"
    assert not [c for c in sec["columns"] if "week" in c["label"].lower()]
    monkeypatch.setattr(market_trend, "_ONE_WEEK_SESSIONS", 0)
    assert _mv() == {"state": "unavailable", "why": "the move windows couldn't be read"}


def test_move_cells_are_the_exact_close_to_close_percentages():
    frame, fund, idx = _frame(AS_OF_MON), _frame(AS_OF_MON, base=50.0, step=0.5), _frame(
        AS_OF_MON, base=4000.0, step=3.0)
    sec = _mv(frame, fund=fund, index=idx, rl=_sctx_rl("Semiconductors"))
    for key, fr in (("ticker", frame), ("sector", fund), ("index", idx)):
        cells = _cells(sec, key)
        for cell, anchor in zip(cells, ("2026-12-23", "2026-12-17", "2026-11-25")):
            want = _pct(fr, AS_OF_MON, D.fromisoformat(anchor))
            assert cell["pct"] == pytest.approx(want)
            assert cell["text"] == f"{want:+.1f}%"
    assert _row(sec, "sector")["label"] == "Semiconductors fund (SOXX)"
    assert _row(sec, "index")["label"] == "S&P 500"
    assert _row(sec, "ticker")["label"] == T


def test_move_never_shifts_a_missing_as_of_close():
    frame = _frame(AS_OF_MON, drop=(AS_OF_MON,))              # the 24th is missing; the 23rd is there
    cells = _cells(_mv(frame), "ticker")
    assert [c["text"] for c in cells] == ["not read: no close for Thu Dec 24"] * 3
    assert all(c["pct"] is None for c in cells)


def test_move_a_nan_close_at_as_of_reads_not_read():
    cells = _cells(_mv(_frame(AS_OF_MON, nan=(AS_OF_MON,))), "ticker")
    assert [c["text"] for c in cells] == ["not read: no close for Thu Dec 24"] * 3


def test_move_a_missing_anchor_blanks_only_its_own_cell():
    frame = _frame(AS_OF_MON, drop=(D(2026, 12, 17),))
    cells = _cells(_mv(frame), "ticker")
    assert cells[0]["text"] == f"{_pct(frame, AS_OF_MON, D(2026, 12, 23)):+.1f}%"
    assert cells[1] == {"pct": None, "text": "not read: no close for Thu Dec 17"}
    assert cells[2]["text"] == f"{_pct(frame, AS_OF_MON, D(2026, 11, 25)):+.1f}%"


def test_move_a_fund_missing_the_as_of_close_blanks_its_row_and_nothing_else():
    fund = _frame(AS_OF_MON, drop=(AS_OF_MON,))
    sec = _mv(fund=fund, index=_frame(AS_OF_MON), rl=_sctx_rl("Semiconductors"))
    assert [c["text"] for c in _cells(sec, "sector")] == ["not read: no close for Thu Dec 24"] * 3
    assert all(c["pct"] is not None for c in _cells(sec, "ticker") + _cells(sec, "index"))


@pytest.mark.parametrize("now, today, as_of_day", [
    (_et(2026, 12, 22, 11, 0), D(2026, 12, 22), D(2026, 12, 21)),
    (_et(2026, 12, 22, 17, 0), D(2026, 12, 22), D(2026, 12, 21)),
])
def test_move_a_partial_bar_dated_the_day_itself_never_enters(now, today, as_of_day):
    clean = _frame(as_of_day)
    wild = _frame(as_of_day, extra={D(2026, 12, 22): 9999.0})
    a, b = _mv(clean, now=now, today=today), _mv(wild, now=now, today=today)
    assert a["rows"] == b["rows"] and a["columns"] == b["columns"]
    assert a["volume"] == b["volume"] == "Mon Dec 21 volume: 1,000,000 shares"


def test_move_a_frame_that_ends_before_as_of_reads_not_read_never_the_last_bar():
    stale = _frame(D(2026, 12, 18))                           # data stops on the Friday before
    cells = _cells(_mv(stale), "ticker")
    assert [c["text"] for c in cells] == ["not read: no close for Thu Dec 24"] * 3


def test_move_unread_rows_say_why():
    sec = _mv()                                               # no fund frame, no index frame
    assert _row(sec, "index") == {"key": "index", "label": "S&P 500", "state": "unread",
                                  "why": "the S&P 500 price history couldn't be fetched", "cells": []}
    sec = _mv(fund=None, rl=_sctx_rl("Semiconductors"))
    assert _row(sec, "sector")["why"] == "the SOXX price history couldn't be fetched"
    bad = _mv(index=pd.DataFrame({"Open": [1.0]}), fund=3, rl=_sctx_rl("Semiconductors"))
    assert _row(bad, "index")["why"] == "the S&P 500 price history couldn't be read"
    assert _row(bad, "sector")["why"] == "the SOXX price history couldn't be read"
    nodf = _ev(_buy_rl(), now_et=MON, today=MON_TODAY, bundle=_eb(df=None))["move"]
    assert _row(nodf, "ticker")["why"] == f"{T}'s price history couldn't be read"


def test_move_index_labels_and_symbols():
    idx = _frame(AS_OF_MON, base=500.0)
    assert _row(_mv(index=idx, index_symbol="SPY"), "index")["label"] == "SPY (S&P 500 fund)"
    sec = _mv(index=idx, index_symbol="^IXIC")
    assert _row(sec, "index") == {"key": "index", "label": "Index", "state": "unread",
                                  "why": "the index symbol isn't one the report reads", "cells": []}
    spy_missing = _mv(index_symbol="SPY")
    assert _row(spy_missing, "index")["why"] == "the SPY price history couldn't be fetched"


def test_move_a_ticker_on_its_own_calendar_is_not_read():
    rl = _buy_rl()
    sec = rr.build_evidence(rl, ticker="SHOP.TO", bundle=_eb(df=_frame(AS_OF_MON)), now_et=MON,
                            today=MON_TODAY)["move"]
    assert _row(sec, "ticker") == {"key": "ticker", "label": "SHOP.TO", "state": "unread",
                                   "why": "SHOP.TO trades on its own calendar", "cells": []}
    assert sec["volume"] is None


def test_move_sector_row_states():
    fund = _frame(AS_OF_MON)
    assert _row(_mv(fund=fund, rl=_sctx_rl("Other", classified=False)), "sector")["why"] == (
        f"{T}'s sector isn't classified")
    assert _row(_mv(fund=fund, rl=_sctx_rl("Zzz Unmapped")), "sector")["why"] == (
        "no sector fund is mapped for Zzz Unmapped")
    assert _row(_mv(fund=fund, rl=_sctx_rl(None, error=True)), "sector")["why"] == (
        f"{T}'s sector couldn't be read")
    assert _row(_mv(fund=fund, rl=_with_decision(_buy_rl(), sctx=None)), "sector")["why"] == (
        f"{T}'s sector couldn't be read")
    ok = _row(_mv(fund=fund, rl=_sctx_rl("Healthcare")), "sector")
    assert ok["state"] == "ok" and ok["label"] == "Healthcare fund (XLV)"


def test_move_a_fund_has_no_sector_row_reading():
    fd = TB._decide(bundle=TB._etf_bundle("Buy"))
    sec = _ev(_rl(fd, TB._rv(fd)), bundle=_etf_eb(df=_frame(AS_OF_MON)), now_et=MON,
              today=MON_TODAY)["move"]
    row = _row(sec, "sector")
    assert row["state"] == "not_applicable" and row["why"] == f"{T} is a fund: no sector fund applies"
    assert _row(sec, "ticker")["state"] == "ok"


def test_move_volume_is_one_raw_line_or_nothing():
    assert _mv()["volume"] == "Thu Dec 24 volume: 1,000,000 shares"
    zero = _mv(_frame(AS_OF_MON, vol=0.0))
    assert zero["volume"] is None
    nan = _mv(_frame(AS_OF_MON, vol=float("nan")))
    assert nan["volume"] is None
    no_col = _mv(_frame(AS_OF_MON).drop(columns=["Volume"]))
    assert no_col["volume"] is None and _row(no_col, "ticker")["state"] == "ok"
    # no "not read" row is invented for the absent line
    assert "volume" not in " ".join(r["label"].lower() for r in no_col["rows"])


def test_move_text_has_no_volume_ratio_no_parity_claim_and_no_week_word():
    sec = _mv(fund=_frame(AS_OF_MON), index=_frame(AS_OF_MON), rl=_sctx_rl("Semiconductors"))
    low = " ".join(_walk_strings(sec)).lower()
    for needle in ("volume ratio", "×", "average over", "parity", "same as", "markets", "week",
                   "50-session"):
        assert needle not in low, needle


# ═══════════════ sector_fund_for ════════════════════════════════════════════════════════
def test_sector_fund_for_all_four_states():
    assert rr.sector_fund_for({"sector": "Semiconductors", "classified": True}) == {
        "state": "fund", "fund": "SOXX", "sector": "Semiconductors"}
    assert rr.sector_fund_for({"sector": "Other", "classified": False}) == {
        "state": "unclassified", "fund": None, "sector": "Other"}
    assert rr.sector_fund_for({"sector": "Other", "classified": True}) == {
        "state": "unclassified", "fund": None, "sector": "Other"}
    assert rr.sector_fund_for({"sector": "Zzz", "classified": True}) == {
        "state": "unmapped", "fund": None, "sector": "Zzz"}
    for bad in (None, {}, "x", 3, {"sector": None, "classified": False, "error": True},
                {"sector": "Healthcare"}, {"classified": True}):
        assert rr.sector_fund_for(bad) == {"state": "unread", "fund": None, "sector": None}, bad


def test_sector_fund_for_never_chooses_spy(monkeypatch):
    # the unclassified bucket maps to SPY in SECTOR_ETF; a sector mapped to SPY is also unmapped
    assert portfolio.SECTOR_ETF["Other"] == "SPY"
    monkeypatch.setitem(portfolio.SECTOR_ETF, "Zzz", "spy")
    assert rr.sector_fund_for({"sector": "Zzz", "classified": True})["state"] == "unmapped"
    assert rr.sector_fund_for({"sector": "Other", "classified": True})["fund"] is None
    monkeypatch.setitem(portfolio.SECTOR_ETF, "Healthcare", "XLZ")
    assert rr.sector_fund_for({"sector": "Healthcare", "classified": True})["fund"] == "XLZ"


# ═══════════════ stretch ════════════════════════════════════════════════════════════════
def _st(frame=None, *, now=MON, today=MON_TODAY, rl=None, **over):
    frame = _frame(AS_OF_MON) if frame is None else frame
    bundle = over.pop("bundle", None) or _bundle_for(frame)
    return _ev(rl or _buy_rl(), now_et=now, today=today, bundle=bundle, **over)["stretch"]


def _facts(sec):
    return {f["key"]: f["text"] for f in sec["facts"]}


def test_stretch_facts_come_from_the_as_of_row_never_the_last_row():
    frame = _frame(AS_OF_MON, extra={D(2026, 12, 28): 5000.0})     # a wild in-session bar on the 28th
    df = compute_indicators(frame)
    row = df.loc[pd.Timestamp(AS_OF_MON)]
    facts = _facts(_st(frame))
    for n in (20, 50):
        want = (row["Close"] / row[f"SMA_{n}"] - 1) * 100
        assert facts[f"sma_{n}"] == (f"{want:+.1f}% vs its {n}-day average (${row[f'SMA_{n}']:,.2f}) "
                                     "at the Thu Dec 24 close")
    assert facts["rsi"] == f"{row['RSI']:.1f} at the Thu Dec 24 close"
    pct = (row["Open"] / df.loc[pd.Timestamp(D(2026, 12, 23)), "Close"] - 1) * 100
    assert facts["gap"] == f"Thu Dec 24 opened {abs(pct):.1f}% above the Wed Dec 23 close"


def test_stretch_the_average_windows_are_read_off_the_bundles_own_columns():
    # the "20-day" / "50-day" words are the SMA column names' numbers (compute_indicators writes them)
    df = compute_indicators(_frame(AS_OF_MON))
    assert {"SMA_20", "SMA_50"} <= set(df.columns)
    facts = _facts(_st())
    assert set(facts) == {"sma_20", "sma_50", "rsi", "gap"}
    renamed = compute_indicators(_frame(AS_OF_MON)).rename(columns={"SMA_20": "SMA_10"})
    assert "sma_10" in _facts(_st(bundle=_eb(df=renamed))) and "10-day average" in _facts(
        _st(bundle=_eb(df=renamed)))["sma_10"]
    bare = _facts(_st(bundle=_eb(df=_frame(AS_OF_MON))))
    assert bare["average"] == "not in the price data"


def test_stretch_below_and_at_the_previous_close_gap_wording():
    down = _facts(_st(_frame(AS_OF_MON, step=-1.0)))["gap"]
    assert down.startswith("Thu Dec 24 opened ") and " below the Wed Dec 23 close" in down
    flat = _frame(AS_OF_MON)
    flat["Open"] = flat["Close"].shift(1)                      # opens exactly at the prior close
    assert _facts(_st(bundle=_eb(df=compute_indicators(flat))))["gap"] == (
        "Thu Dec 24 opened at the Wed Dec 23 close")


def test_stretch_a_missing_previous_close_and_a_missing_as_of_row_read_not_read():
    frame = _frame(AS_OF_MON, drop=(D(2026, 12, 23),))
    assert _facts(_st(bundle=_eb(df=compute_indicators(frame))))["gap"] == (
        "not read: no close for Wed Dec 23")
    gone = _frame(AS_OF_MON, drop=(AS_OF_MON,))
    facts = _facts(_st(bundle=_eb(df=compute_indicators(gone))))
    assert facts["sma_20"] == facts["sma_50"] == facts["rsi"] == "not read: no close for Thu Dec 24"
    assert facts["gap"] == "not read: no open for Thu Dec 24"
    nodf = _st(bundle=_eb(df=None))
    assert nodf["facts"] == [{"key": "history", "label": "Price history",
                              "text": f"{T}'s price history couldn't be read"}]


def test_stretch_rsi_is_omitted_when_technical_is_unmeasured_with_its_clause():
    sec = _st(bundle=_bundle_for(_frame(AS_OF_MON), t_available=False, t_bars=30))
    rsi = _facts(sec)["rsi"]
    assert rsi.startswith("not shown: Technical is not measured because the price history is too short "
                          "(30 sessions;")
    assert "(the " not in rsi and rsi.count("(") == 1           # no nested parentheses
    assert "RSI" not in rsi.replace("RSI", "", 1) and ":" in rsi
    assert not any(ch.isdigit() and "at the Thu Dec 24 close" in rsi for ch in rsi)
    assert _facts(sec)["sma_20"].endswith("at the Thu Dec 24 close")


def test_stretch_the_g40_line_equals_build_cores_stretch_row_for_every_by(monkeypatch):
    for by, rl in _by_cases(monkeypatch):
        bundle = _eb(df=_frame(AS_OF_MON))
        core = rr.build_core(rl, ticker=T, bundle=bundle, now_et=MON, today=MON_TODAY)
        want = next(r for r in core["checks"]["rows"] if r["key"] == "stretch")
        got = _ev(rl, bundle=bundle, now_et=MON, today=MON_TODAY)["stretch"]["g40"]
        assert got == want, by


def test_stretch_a_held_name_reads_not_run_and_a_not_held_buy_reads_the_engines_row(monkeypatch):
    by = _by(monkeypatch)
    held = _ev(by["add_call"], home_row=_home(), now_et=MON, today=MON_TODAY)["stretch"]["g40"]
    assert held["state"] == "not_run" and held["reading"].startswith("not run: ")
    buy = _ev(by["buy"], now_et=MON, today=MON_TODAY)["stretch"]["g40"]
    assert buy["state"] in ("pass", "lane", "hold", "unread", "not_wired") and buy["key"] == "stretch"


def test_stretch_facts_carry_no_adjective():
    for frame in (_frame(AS_OF_MON), _frame(AS_OF_MON, step=5.0), _frame(AS_OF_MON, step=-1.0)):
        low = " ".join(f["text"] + f["label"] for f in _st(frame)["facts"]).lower()
        for word in ("extended", "overbought", "stretched", "oversold", "bullish", "bearish"):
            assert word not in low, word


# ═══════════════ history ════════════════════════════════════════════════════════════════
def test_history_unread_journal_and_missing_date_never_call_the_builder(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("the builder must not be called")
    monkeypatch.setattr(ticker_history, "build_ticker_history", boom)
    none = _ev(_buy_rl(), trades_df=None, today=MON_TODAY, now_et=MON)["history"]
    assert none == {"state": "unavailable", "why": "your trade journal couldn't be read"}
    nodate = _ev(_buy_rl(), trades_df=_trades(*CLOSED_TRIP), today=None, now_et=MON)["history"]
    assert nodate == {"state": "unavailable", "why": "the date couldn't be read"}
    nocol = _ev(_buy_rl(), trades_df=pd.DataFrame({"x": [1]}), today=MON_TODAY, now_et=MON)["history"]
    assert nocol["state"] == "unavailable"


def test_history_a_builder_failure_is_unavailable_and_the_position_survives(monkeypatch, caplog):
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(ticker_history, "build_ticker_history", boom)
    with caplog.at_level(logging.WARNING, logger="stock_analyzer.research_report"):
        out = _ev(_held_rl(), home_row=_home(), trades_df=_trades(*CLOSED_TRIP), today=MON_TODAY,
                  now_et=MON)
    assert out["history"] == {"state": "unavailable", "why": "your trade journal couldn't be read"}
    assert out["position"]["state"] == "ok"
    assert [r for r in caplog.records if r.exc_info]


def test_history_a_datetime_today_is_read_as_its_date():
    now_dt = datetime.datetime(2026, 12, 28, 12, 0, tzinfo=ET)
    sec = _hist(_trades(BUY1), today=now_dt)
    assert sec["episodes"][0]["text"] == "Open since Dec 1, 2026."


def test_history_empty_journal_for_the_name():
    other = _trades(dict(BUY1, ticker="ZZZZ"))
    for frame in (other, _trades()):
        sec = _hist(frame)
        assert sec["state"] == "ok" and sec["episodes"] == [] and sec["rows"] == []
        assert sec["empty"] == f"No trades of {T} in your journal."
    # a zero-row frame is a successful read of an empty journal, whatever its columns; None and a
    # non-empty frame without a ticker column stay unread
    for bare in (pd.DataFrame(), pd.DataFrame({"x": []})):
        sec = _hist(bare)
        assert sec["state"] == "ok" and sec["empty"] == f"No trades of {T} in your journal."
        assert sec["episodes"] == [] and sec["last_exit"] is None
    assert _hist(None) == {"state": "unavailable", "why": "your trade journal couldn't be read"}
    assert _hist(pd.DataFrame({"x": [1]}))["state"] == "unavailable"


def test_history_closed_round_trip_text_rows_and_money_flags():
    sec = _hist(_trades(*CLOSED_TRIP))
    assert sec["title"] == f"Your history in {T}"
    assert sec["episodes"] == [{
        "status": "closed", "money": True, "journal": [],
        "text": "Bought 10 shares at $80.00 on Dec 1, 2026; sold at $100.00 on Dec 10, 2026 "
                "(+25.0%, +$200.00, 9 calendar days)"}]
    rows = {r["key"]: r for r in sec["rows"]}
    assert rows["round_trips"]["text"] == f"1 round trip in {T}."
    assert rows["first_bought"]["text"] == "Dec 1, 2026"
    assert rows["net_realized"]["text"] == "+$200.00"
    assert {k for k, r in rows.items() if r["money"]} == {"net_realized"}
    assert sec["last_exit"] == {"text": "Your last exit: $100.00 on Dec 10, 2026; the price above is "
                                        "$100.00.", "money": True}
    assert sec["gap"] is None and sec["warnings"] == []


def test_history_an_estimated_loss_and_two_round_trips_newest_first():
    sells = dict(SELL1, price=70.0)
    sells.pop("realized_pnl")                                  # not stored: the builder estimates it
    trades = _trades(BUY1, sells,
                     dict(BUY1, traded_at="2026-12-12T15:00:00+00:00", price=50.0),
                     dict(SELL1, traded_at="2026-12-14T15:00:00+00:00", price=60.0, realized_pnl=100.0))
    sec = _hist(trades)
    assert [e["text"] for e in sec["episodes"]] == [
        "Bought 10 shares at $50.00 on Dec 12, 2026; sold at $60.00 on Dec 14, 2026 "
        "(+20.0%, +$100.00, 2 calendar days)",
        "Bought 10 shares at $80.00 on Dec 1, 2026; sold at $70.00 on Dec 10, 2026 "
        "(-12.5%, -$100.00, 9 calendar days) (estimated)"]
    rows = {r["key"]: r["text"] for r in sec["rows"]}
    assert rows["round_trips"] == f"2 round trips in {T}." and rows["net_realized"] == "+$0.00"


def test_history_open_episode_shows_only_its_start_and_summary_says_open():
    sec = _hist(_trades(*CLOSED_TRIP, dict(BUY1, traded_at="2026-12-20T15:00:00+00:00", price=90.0)))
    assert sec["episodes"][0] == {"status": "open", "text": "Open since Dec 20, 2026.", "money": False,
                                  "journal": []}
    assert not any("$90" in e["text"] for e in sec["episodes"][:1])
    rows = {r["key"]: r["text"] for r in sec["rows"]}
    assert rows["round_trips"] == f"1 round trip in {T}, plus an open position in your journal."
    only_open = _hist(_trades(BUY1))
    assert {r["key"]: r["text"] for r in only_open["rows"]}["round_trips"] == (
        f"0 round trips in {T}, plus an open position in your journal.")
    assert "net_realized" not in {r["key"] for r in only_open["rows"]}


def test_history_journal_lines_and_blank_ones_are_left_out():
    buy = dict(BUY1, user_thesis="Cloud margin story")
    sell = dict(SELL1, lesson="Sold too early")
    sec = _hist(_trades(buy, sell))
    assert sec["episodes"][0]["journal"] == ["What you wrote at the buy: Cloud margin story",
                                             "At the sale: Sold too early"]
    blank = _hist(_trades(dict(BUY1, user_thesis="  "), SELL1))
    assert blank["episodes"][0]["journal"] == []
    open_ = _hist(_trades(dict(BUY1, user_thesis="Still thinking", lesson="ignored")))
    assert open_["episodes"][0]["journal"] == ["What you wrote at the buy: Still thinking"]


def test_history_shows_no_vs_spy_no_wins_no_losses_no_triggers():
    sec = _hist(_trades(dict(BUY1, followed_signal=True, trigger_type="scan"), SELL1))
    low = " ".join(_walk_strings(sec)).lower()
    for needle in ("spy", "vs ", "win", "loss", "trigger", "followed", "s&p"):
        assert needle not in low, needle


def test_history_warnings_are_the_reports_own_words_never_the_builders():
    trades = _trades(dict(action="SELL", shares=5, price=10.0, traded_at="2026-11-20T15:00:00+00:00"),
                     dict(action="BUY", shares=0, price=10.0, traded_at="2026-11-21T15:00:00+00:00"),
                     *CLOSED_TRIP)
    sec = _hist(trades)
    assert sec["warnings"] == [
        "A sale on Nov 20, 2026 has no earlier buy in your journal and was skipped.",
        "A journal row on Nov 21, 2026 has an invalid share count or price and was skipped."]
    assert sec["gap"] == "Net realized leaves out 2 journal rows that couldn't be used."
    one = _hist(_trades(dict(action="SELL", shares=5, price=10.0,
                             traded_at="2026-11-20T15:00:00+00:00"), *CLOSED_TRIP))
    assert one["gap"] == "Net realized leaves out 1 journal row that couldn't be used."


def test_history_oversell_and_split_notes_name_no_clock_word():
    raw = [{"kind": "oversell", "date": "2026-12-05", "msg": "x today"},
           {"kind": "split_in_window", "date": "2026-12-06", "msg": "split to today's basis"},
           {"kind": "mystery", "date": "garbage", "msg": "x"}]
    texts = [rr._warning_text(w) for w in raw]
    assert texts[0] == ("A sale on Dec 5, 2026 is for more shares than your journal shows held; that "
                        "sale's round trip may show understated percentages.")
    assert texts[1].startswith("A stock split on Dec 6, 2026: the round trip spanning it shows "
                               "split-adjusted share counts and per-share prices")
    assert texts[1].endswith("Dollar P&L is unaffected.")
    assert texts[2] == "A journal note on a date that couldn't be read couldn't be shown."
    assert not [t for t in texts if "today" in t.lower()]


def test_history_journal_dates_are_et_dates_never_snapped_to_sessions():
    utc_early = dict(BUY1, traded_at="2026-12-02T02:30:00+00:00")      # Dec 1, 9:30 PM ET
    sat_import = dict(SELL1, traded_at="2026-12-19", realized_pnl=100.0)  # a Saturday-dated import
    sec = _hist(_trades(utc_early, sat_import))
    assert sec["episodes"][0]["text"].startswith(
        "Bought 10 shares at $80.00 on Dec 1, 2026; sold at $100.00 on Dec 19, 2026")
    late = _hist(_trades(dict(BUY1, traded_at="2026-12-02"), dict(SELL1, traded_at="2026-12-11")))
    assert "on Dec 2, 2026; sold at $100.00 on Dec 11, 2026" in late["episodes"][0]["text"]


def test_history_a_future_dated_buy_gives_no_negative_days():
    future = _trades(dict(BUY1, traded_at="2027-01-05"))
    sec = _hist(future)
    assert sec["episodes"][0]["text"] == "Open since Jan 5, 2027."
    row = _ev(_held_rl(), home_row=_home(), trades_df=future, today=MON_TODAY, now_et=MON)
    assert _row(row["position"], "open_since")["text"] == "open since Jan 5, 2027"
    assert "-" not in _row(row["position"], "open_since")["text"].split("2027")[1]


def test_history_last_exit_is_absent_beside_a_sale_and_present_otherwise(monkeypatch):
    trades = _trades(*CLOSED_TRIP)
    # a sale, or no decision (a Reduce/Exit call or a breached stop can't be ruled out there)
    hidden = SELL_BYS + tuple(rr._NO_DECISION_BYS)
    seen = set()
    for by, rl in _by_cases(monkeypatch):
        seen.add(by)
        sec = _ev(rl, trades_df=trades, home_row=_home(), today=MON_TODAY, now_et=MON)["history"]
        assert sec["state"] == "ok", by
        assert (sec["last_exit"] is None) == (by in hidden), by
        if by not in hidden:
            assert sec["last_exit"]["text"].startswith("Your last exit: $100.00 on Dec 10, 2026"), by
    assert "stale" in seen and seen & (set(rr._NO_DECISION_BYS) - {"stale"})
    # no closed episode, no exit line; an unknown or missing `by` fails closed (no line)
    assert _hist(_trades(BUY1))["last_exit"] is None
    rl = _buy_rl()
    rl["view"] = {**rl["view"], "by": "mystery"}
    assert _hist(trades, rl=rl)["last_exit"] is None
    rl["view"] = {k: v for k, v in rl["view"].items() if k != "by"}
    assert _hist(trades, rl=rl)["last_exit"] is None


def test_history_several_fills_read_an_average_and_one_fill_keeps_its_price():
    two_buys = _trades(BUY1, dict(BUY1, traded_at="2026-12-02T15:00:00+00:00", price=90.0),
                       dict(SELL1, shares=20))
    ep = _hist(two_buys)["episodes"][0]
    assert ep["text"].startswith("Bought 20 shares at an average $85.00 on Dec 1, 2026; sold at $100.00 on")
    two_sells = _trades(dict(BUY1, shares=20), dict(SELL1, shares=10),
                        dict(SELL1, shares=10, traded_at="2026-12-11T15:00:00+00:00", price=110.0))
    sec = _hist(two_sells)
    assert "Bought 20 shares at $80.00 on Dec 1, 2026; sold at an average $105.00 on " in (
        sec["episodes"][0]["text"])
    assert sec["last_exit"]["text"].startswith("Your last exit: an average $105.00 on ")
    one = _hist(_trades(*CLOSED_TRIP))
    assert "average" not in one["episodes"][0]["text"] and "average" not in one["last_exit"]["text"]


def test_history_an_unreadable_fill_count_reads_as_one_fill():
    base = {"status": "closed", "entry_date": D(2026, 12, 1), "exit_date": D(2026, 12, 10),
            "entry_avg": 80.0, "exit_avg": 100.0, "shares_total": 10.0}
    for bad in (None, True, 1, 0, "2", 2.0, float("nan")):
        text, _money = rr._episode_line({**base, "n_buys": bad, "n_sells": bad})
        assert "average" not in text, bad
    text, _money = rr._episode_line({**base, "n_buys": 2, "n_sells": 3})
    assert text.startswith("Bought 10 shares at an average $80.00 on Dec 1, 2026; sold at an average $100.00")
    assert rr._several(2) and not rr._several(True) and not rr._several(None)


def test_history_last_exit_without_a_price_leaves_out_the_price_clause():
    sec = _hist(_trades(*CLOSED_TRIP), bundle=_eb(current_price=None))
    assert sec["last_exit"]["text"] == "Your last exit: $100.00 on Dec 10, 2026."


# ═══════════════ position: open since ═══════════════════════════════════════════════════
def _pos(**over):
    kw = dict(home_row=_home(), today=MON_TODAY, now_et=MON)
    kw.update(over)
    return _ev(_held_rl(), **kw)["position"]


def test_open_since_from_the_open_episode_with_its_calendar_days():
    sec = _pos(trades_df=_trades(*CLOSED_TRIP, dict(BUY1, traded_at="2026-12-20T15:00:00+00:00")))
    row = _row(sec, "open_since")
    assert row == {"key": "open_since", "label": "Journal", "state": "ok",
                   "text": "open since Dec 20, 2026 (8 calendar days)", "money": False}
    day0 = _row(_pos(trades_df=_trades(dict(BUY1, traded_at="2026-12-28T15:00:00+00:00"))),
                "open_since")
    assert day0["text"] == "open since Dec 28, 2026 (0 calendar days)"
    one = _row(_pos(trades_df=_trades(dict(BUY1, traded_at="2026-12-27T15:00:00+00:00"))), "open_since")
    assert one["text"] == "open since Dec 27, 2026 (1 calendar day)"


def test_open_since_unread_journal_and_no_open_entry_while_home_holds_the_name():
    assert _row(_pos(trades_df=None), "open_since") == {
        "key": "open_since", "label": "Journal", "state": "unread",
        "text": "first-bought date couldn't be read", "money": False}
    assert _row(_pos(today=None, trades_df=_trades(BUY1)), "open_since")["text"] == (
        "first-bought date couldn't be read")
    closed_only = _row(_pos(trades_df=_trades(*CLOSED_TRIP)), "open_since")
    assert closed_only["state"] == "unread" and closed_only["text"] == (
        f"the journal has no open entry for {T}")
    assert _row(_pos(trades_df=_trades()), "open_since")["text"] == f"the journal has no open entry for {T}"


def test_open_since_leaves_the_other_position_rows_and_flags_alone():
    sec = _pos(trades_df=_trades(BUY1))
    rows = {r["key"]: r for r in sec["rows"]}
    assert {k for k, r in rows.items() if r["money"]} == {"shares", "avg_cost", "value", "pnl"}
    assert list(rows)[-1] == "open_since" and rows["stop"]["state"] == "ok"
    assert _ev(_buy_rl(), trades_df=_trades(BUY1))["position"]["state"] == "not_applicable"


# ═══════════════ the phrase sweep over every new string ═════════════════════════════════
def _every_time_evidence(monkeypatch):
    outs = []
    trips = _trades(*CLOSED_TRIP, dict(BUY1, traded_at="2026-12-20T15:00:00+00:00",
                                       user_thesis="Cloud margin story"))
    frame, fund, idx = _frame(AS_OF_MON), _frame(AS_OF_MON, base=50.0), _frame(AS_OF_MON, base=400.0)
    for _by_name, rl in _by_cases(monkeypatch):
        for hr in (None, _home()):
            for tr in (trips, None, _trades(), _trades(dict(action="SELL", shares=5, price=1.0,
                                                           traded_at="2026-11-20"), *CLOSED_TRIP)):
                outs.append(_ev(rl, home_row=hr, home_built_at=HOME_AT, trades_df=tr, now_et=MON,
                                today=MON_TODAY, bundle=_bundle_for(frame), fund_frame=fund,
                                index_frame=idx))
    sector_rl = _sctx_rl("Semiconductors")
    for now in (_et(2026, 12, 19, 12, 0), _et(2026, 12, 28, 8, 0), _et(2026, 12, 24, 10, 0),
                _et(2026, 12, 24, 14, 0), _et(2026, 12, 25, 12, 0), _utc(2026, 12, 19, 2, 30),
                datetime.datetime(2026, 12, 28, 11, 0), None, "x"):
        for rl in (_buy_rl(), sector_rl, _held_rl()):
            outs.append(_ev(rl, home_row=_home(), now_et=now, today=MON_TODAY, trades_df=trips,
                            bundle=_bundle_for(frame, stale_as_of="2026-12-18"), fund_frame=fund,
                            index_frame=idx, index_symbol="SPY"))
    outs.append(_ev(_buy_rl(), now_et=MON, today=MON_TODAY, bundle=_bundle_for(
        frame, t_available=False, t_bars=30)))
    outs.append(_ev(_buy_rl(), now_et=MON, today=MON_TODAY, bundle=_eb(df=None), index_symbol=3))
    fd = TB._decide(bundle=TB._etf_bundle("Buy"))
    outs.append(_ev(_rl(fd, TB._rv(fd)), bundle=_etf_eb(df=_frame(AS_OF_MON)), now_et=MON,
                    today=MON_TODAY, trades_df=trips))
    outs.append(rr.build_evidence(_buy_rl(), ticker="SHOP.TO", bundle=_eb(df=frame), now_et=MON,
                                  today=MON_TODAY, trades_df=trips))
    outs.append(_ev({}, bundle={}))
    outs.append(_ev(None, bundle=None))
    return outs


def _time_strings(out, *, skip_g40=False):
    for k in NEW + ("position",):
        sec = out[k]
        if skip_g40 and k == "stretch":
            sec = {kk: vv for kk, vv in sec.items() if kk != "g40"}
        yield from _walk_strings(sec)


def test_phrase_sweep_over_every_time_bound_string(monkeypatch):
    n = 0
    for out in _every_time_evidence(monkeypatch):
        for s in _time_strings(out):
            n += 1
            low = s.lower()
            assert not [p for p in BAD_WORDS if p in low], s
            assert "<" not in s and "**" not in s and "\\$" not in s, s
            assert "scenario" not in low and "typical hold" not in low, s
        # the G-40 row is the engine's own text (a page name, a price-level clause): swept above
        # for the banned words, exempt here for the clock word only
        for s in _time_strings(out, skip_g40=True):
            assert "today" not in s.lower(), s
    assert n > 1500


def test_the_other_evidence_keys_are_unchanged_by_the_time_arguments():
    plain = _ev(_buy_rl(), home_row=_home(), now_et=MON, today=MON_TODAY)
    timed = _ev(_buy_rl(), home_row=_home(), trades_df=_trades(*CLOSED_TRIP), now_et=MON,
                today=MON_TODAY, fund_frame=_frame(AS_OF_MON), index_frame=_frame(AS_OF_MON))
    for s in ("score_parts", "levels", "exit_plan", "news", "fundamentals", "analysts"):
        assert plain[s] == timed[s], s


def test_the_builder_never_changes_a_deep_copy_of_the_relay(monkeypatch):
    for by, rl in _by_cases(monkeypatch):
        before = copy.deepcopy(rl)
        _ev(rl, trades_df=_trades(*CLOSED_TRIP), home_row=_home(), now_et=MON, today=MON_TODAY)
        assert rl == before, by

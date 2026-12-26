"""IndexDayChangeSiblings (owner Q1-Q7 as recommended, 2026-12-23; spec + adversarial addendum
c:/tmp/yahoo_lag/day_change_siblings_spec.md). Lead-written, failing first.

A day move is ONE NYSE session (index_move.one_session_move, 020b750b). These pin the three
sibling readers that took the last two bars as one day: the movers scan, 🏠 Research a ticker,
and the EOD SPY pullback check. Yahoo dropped 2026-12-22 market-wide; on Wed 12-23 every daily
frame read ... 12-18, 12-21, 12-23.
"""
from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import constants as C
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import index_move as im
from stock_analyzer import quick_research as qr
from stock_analyzer import scan_coverage as sc
from stock_analyzer import scanner

ET = ZoneInfo("America/New_York")
HOLE = pd.Timestamp("2026-12-22")
NOW_H1 = datetime(2026, 12, 23, 11, 0, tzinfo=ET)       # in session, the day after the hole


def _sessions(end="2026-12-23", n=70, drop=(HOLE,)):
    """NYSE-ish weekday labels ending `end` (no fixture's last pair straddles a holiday),
    naive session dates like a yfinance daily download, with `drop` removed."""
    idx = pd.bdate_range(end=end, periods=n)
    return idx[~idx.isin(list(drop))]


# ═════════════════ index_move ticker helpers ═════════════════════════════════

@pytest.mark.parametrize("sym, us", [
    ("OKTA", True), ("BRK-B", True), ("okta", True), ("brk-b", True),
    ("SHOP.TO", False), ("000660.KS", False), ("BTC-USD", False), ("", False), (None, False),
])
def test_nyse_calendar_applies_only_to_plain_us_symbols_fullmatch(sym, us):
    assert im.nyse_calendar_applies(sym) is us


def test_ticker_day_move_reads_an_adjacent_pair():
    idx = _sessions(drop=())
    closes = np.linspace(100, 110, len(idx))
    mv = im.ticker_day_move("OKTA", idx, closes, today=date(2026, 12, 23))
    assert mv["state"] == "ok" and mv["calendar_checked"] is True
    assert mv["bar_session"] == date(2026, 12, 23) and mv["prev_session"] == date(2026, 12, 22)
    assert mv["pct"] == pytest.approx((closes[-1] / closes[-2] - 1) * 100)


def test_ticker_day_move_across_the_hole_is_a_gap_with_the_named_day():
    idx = _sessions()
    mv = im.ticker_day_move("OKTA", idx, np.linspace(100, 110, len(idx)), today=date(2026, 12, 23))
    assert mv["state"] == "gap" and mv["pct"] is None
    assert mv["missing"] == (date(2026, 12, 22),)
    assert mv["cause"] == "Yahoo has no OKTA close for Tue Dec 22"


def test_ticker_day_move_short_and_undated_and_garbage_never_raise():
    assert im.ticker_day_move("OKTA", pd.DatetimeIndex(["2026-12-23"]), [100.0])["state"] == "short"
    und = im.ticker_day_move("OKTA", pd.RangeIndex(3), [100.0, 101.0, 102.0])
    assert und["state"] == "gap" and und["pct"] is None
    assert und["cause"] == "OKTA's last two closes aren't consecutive sessions"
    for bad in (None, "x", 5):
        out = im.ticker_day_move("OKTA", bad, bad)
        assert out["state"] in ("gap", "short") and out["pct"] is None


def test_ticker_day_move_utc_midnight_labels_fail_closed():
    # a Monday labelled 00:00Z is Sunday in ET: never read as a one-session pair
    idx = pd.DatetimeIndex(["2026-12-18 00:00", "2026-12-21 00:00"], tz="UTC")
    assert im.ticker_day_move("OKTA", idx, [100.0, 101.0])["state"] != "ok"
    et_mid = pd.DatetimeIndex(["2026-12-18 05:00", "2026-12-21 05:00"], tz="UTC")
    assert im.ticker_day_move("OKTA", et_mid, [100.0, 101.0])["state"] == "ok"


def test_non_us_symbol_keeps_the_two_bar_read():
    # 000660.KS trades on a NYSE holiday (12-25): its own calendar, two-bar read
    idx = pd.DatetimeIndex(["2026-12-24", "2026-12-25"])
    mv = im.ticker_day_move("000660.KS", idx, [100.0, 103.0], today=date(2026, 12, 25))
    assert mv["state"] == "ok" and mv["calendar_checked"] is False
    assert mv["pct"] == pytest.approx(3.0)


def test_session_span_counts_true_sessions_across_the_hole():
    idx = _sessions()
    span = im.session_span("OKTA", idx, np.linspace(100, 110, len(idx)), 5)
    assert span["sessions"] == 6 and span["start_session"] == date(2026, 12, 15)
    full = _sessions(drop=())
    assert im.session_span("OKTA", full, np.linspace(100, 110, len(full)), 5)["sessions"] == 5
    assert im.session_span("OKTA", full[:3], [1.0, 2.0, 3.0], 5) is None


def test_index_move_imports_no_constants():
    import inspect
    assert "constants" not in inspect.getsource(im)


# ═════════════════ the movers "not checked" decision (gate module) ═══════════

@pytest.mark.parametrize("checked, measured, gapped, outage", [
    (10, 10, 0, False),        # no gap: never an outage here
    (4, 0, 4, True),           # every name gapped
    (3, 0, 1, True),           # nothing measured (short / non-day names) + a gap
    (4, 2, 2, False),          # exactly half gapped: NOT more than SCAN_UNREAD_OUTAGE_FRAC
    (100, 49, 51, True),       # more than half gapped
    (190, 3, 187, True),       # a partial backfill: ^GSPC back, most stocks still gapped
    (4, 3, 1, False),          # a single-name gap: the rest is read
])
def test_movers_gap_outage_boundaries(checked, measured, gapped, outage):
    assert C.SCAN_UNREAD_OUTAGE_FRAC == 0.50
    assert sc.movers_gap_outage(checked, measured, gapped) is outage


def test_movers_gap_outage_never_raises_and_fails_closed():
    assert sc.movers_gap_outage(0, 0, 1) is True
    assert sc.movers_gap_outage(None, None, 2) is True
    assert sc.movers_gap_outage("x", 1, 0) is False


# ═════════════════ the movers scan ══════════════════════════════════════════

class _FakeYF:
    def __init__(self, df):
        self._df = df

    def download(self, tickers, **kw):
        return self._df


def _multi(tickers, idx, gain=None, nan_on=None):
    """A multi-ticker download on `idx`; `gain` {t: pct} sets the last close vs the
    previous VALID close; `nan_on` {t: [timestamps]} blanks those rows for that name."""
    data = {}
    n = len(idx)
    for t in tickers:
        closes = [100.0 + i * 0.05 for i in range(n)]
        data[("Close", t)] = closes
        data[("Volume", t)] = [1_000_000.0] * n
    df = pd.DataFrame(data, index=idx)
    for t, rows in (nan_on or {}).items():
        for r in rows:
            df.loc[r, ("Close", t)] = np.nan
    for t, pct in (gain or {}).items():
        col = df[("Close", t)].dropna()
        df.loc[col.index[-1], ("Close", t)] = col.iloc[-2] * (1 + pct / 100)
    return df


def test_a_market_wide_hole_reads_not_checked_never_no_movers(monkeypatch):
    names = ["AAA", "BBB", "CCC"]
    monkeypatch.setattr(scanner, "yf", _FakeYF(_multi(names, _sessions(), gain={"AAA": 8.0})))
    with pytest.raises(scanner.MoversSessionGap) as ei:
        scanner.scan_movers_checked(names, now_et=NOW_H1)
    assert isinstance(ei.value, RuntimeError)
    assert "Tue Dec 22" in str(ei.value)


def test_a_short_name_does_not_turn_a_full_hole_into_a_checked_scan(monkeypatch):
    names = ["AAA", "BBB", "NEWCO"]
    idx = _sessions()
    df = _multi(names, idx, nan_on={"NEWCO": list(idx[:-1])})      # NEWCO: one bar only
    monkeypatch.setattr(scanner, "yf", _FakeYF(df))
    with pytest.raises(scanner.MoversSessionGap):
        scanner.scan_movers_checked(names, now_et=NOW_H1)


def test_a_non_us_name_does_not_turn_a_full_hole_into_a_checked_scan(monkeypatch):
    names = ["AAA", "BBB", "CCC", "000660.KS"]
    monkeypatch.setattr(scanner, "yf", _FakeYF(_multi(names, _sessions())))
    with pytest.raises(scanner.MoversSessionGap):
        scanner.scan_movers_checked(names, now_et=NOW_H1)


def test_a_partial_backfill_with_most_names_gapped_reads_not_checked(monkeypatch):
    names = ["AAA", "BBB", "CCC", "DDD"]
    idx = _sessions(drop=())
    df = _multi(names, idx, nan_on={t: [HOLE] for t in ("AAA", "BBB", "CCC")})
    monkeypatch.setattr(scanner, "yf", _FakeYF(df))
    with pytest.raises(scanner.MoversSessionGap):
        scanner.scan_movers_checked(names, now_et=NOW_H1)


def test_a_single_name_gap_excludes_it_and_the_rest_reads(monkeypatch):
    names = ["AAA", "BBB", "CCC", "DDD"]
    idx = _sessions(drop=())
    df = _multi(names, idx, gain={"AAA": 8.0, "BBB": 6.0, "CCC": 5.5}, nan_on={"AAA": [HOLE]})
    monkeypatch.setattr(scanner, "yf", _FakeYF(df))
    out = scanner.scan_movers_checked(names, now_et=NOW_H1)
    assert sorted(out["Ticker"]) == ["BBB", "CCC"]
    assert "AAA" not in list(out["Ticker"])                    # a two-session +8% is no mover
    assert out.attrs["gapped"] == ["AAA"]
    a = out.attrs
    assert a["requested"] == a["read"] + len(a["unread"]) + len(a["stale"]) + len(a["gapped"])


def test_a_clean_day_has_no_gapped_names(monkeypatch):
    names = ["AAA", "BBB"]
    monkeypatch.setattr(scanner, "yf", _FakeYF(_multi(names, _sessions(drop=()), gain={"AAA": 7.0})))
    out = scanner.scan_movers_checked(names, now_et=NOW_H1)
    assert list(out["Ticker"]) == ["AAA"] and out.attrs["gapped"] == []


def test_the_not_checked_caption_states_the_decision():
    want = ("⚠️ Breakout movers not checked: the discovery list's day moves couldn't be read, "
            "so no breakout mover is in today's picks. The Brief's next refresh retries it "
            "(🔄 Refresh Signals retries it at once).")
    assert sc._NOT_CHECKED_TEXT == want
    import pathlib
    app = (pathlib.Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")
    assert "the price download for the discovery list " not in app
    # A7 C2e: Grow Today draws the caption through `scan_coverage.movers_view` (the text has
    # one home, `_NOT_CHECKED_TEXT`), not as a second literal in app.py.
    assert "day moves couldn't be read, so no breakout mover is in today's picks" not in app
    assert "scan_coverage.movers_view(" in app


# ═════════════════ 🏠 Research a ticker ═════════════════════════════════════

def _qr_data(idx, closes):
    df = pd.DataFrame({"Close": closes}, index=idx)
    return {
        "df": df,
        "t_signals": {"MA Trend": "Price above rising 50-day MA — bullish"},
        "rec": {"icon": "✅", "label": "Buy", "rationale": "Solid setup", "color": "#22c55e"},
        "total": 72.0, "current_price": float(closes[-1]),
        "financials": {"analyst_target": None, "short_pct_float": None},
        "revisions": {"net": 0}, "earnings": None,
        "fundamentals_available": True, "val_available": True,
        "name": "Test Co", "sector": "Technology", "headlines": ["h1", "h2", "h3", "h4"],
    }


def _price_line(res):
    return next(b for b in res["bullets"] if b.startswith("**Price:**"))


def test_research_on_the_hole_day_names_the_missing_close_and_counts_true_sessions():
    idx = _sessions()
    res = qr.research_ticker("XYZ", _qr_data(idx, np.linspace(100, 110, len(idx))),
                             today=date(2026, 12, 23))
    line = _price_line(res)
    assert "1-day move not read: Yahoo has no XYZ close for Tue Dec 22" in line
    assert "% today" not in line
    assert "over 6 sessions" in line and "over 5 sessions" not in line
    assert res["move_1d"] is None


def test_research_on_a_clean_day_is_unchanged():
    idx = _sessions(drop=())
    closes = np.linspace(100, 110, len(idx))
    res = qr.research_ticker("XYZ", _qr_data(idx, closes), today=date(2026, 12, 23))
    line = _price_line(res)
    assert f"{(closes[-1] / closes[-2] - 1) * 100:+.1f}% today" in line
    assert "over 5 sessions" in line and "not read" not in line
    assert res["move_1d"] == pytest.approx((closes[-1] / closes[-2] - 1) * 100)


def test_research_short_history_shows_no_made_up_zero():
    idx = pd.DatetimeIndex(["2026-12-23"])
    res = qr.research_ticker("XYZ", _qr_data(idx, [100.0]), today=date(2026, 12, 23))
    assert res["move_1d"] is None and res["move_5d"] is None and res["move_1m"] is None
    assert "+0.0%" not in _price_line(res)


# ═════════════════ EOD SPY pullback ═════════════════════════════════════════

def _spy(days, closes):
    idx = pd.DatetimeIndex([pd.Timestamp(d).tz_localize(ET) for d in days])
    return pd.DataFrame({"Close": closes}, index=idx)


_FRAG = {"mult": 1.5, "severity": "high", "exposed": ["OKTA"]}


def test_pullback_never_fires_across_the_hole_and_names_the_day():
    spy = _spy(["2026-12-18", "2026-12-21", "2026-12-23"], [100.0, 100.0, 96.5])   # -3.5% over 2
    r = hae.pullback_read(spy, _FRAG, -3.0, today=date(2026, 12, 23))
    assert r["state"] == "unread" and r["pullback"] is None
    assert "Tue Dec 22" in r["cause"]


@pytest.mark.parametrize("last, state", [(97.0, "fired"), (97.01, "clear")])
def test_pullback_boundary_on_an_adjacent_pair(last, state):
    spy = _spy(["2026-12-22", "2026-12-23"], [100.0, last])
    r = hae.pullback_read(spy, _FRAG, -3.0, today=date(2026, 12, 23))
    assert r["state"] == state
    assert (r["pullback"] is not None) is (state == "fired")


def test_pullback_lagging_bar_is_unread_not_yesterdays_move():
    spy = _spy(["2026-12-21", "2026-12-22"], [100.0, 95.0])
    r = hae.pullback_read(spy, _FRAG, -3.0, today=date(2026, 12, 23))
    assert r["state"] == "unread" and r["pullback"] is None
    assert "Wed Dec 23" in r["cause"]


def test_pullback_half_day_and_forced_weekend_run_read():
    spy = _spy(["2026-12-23", "2026-12-24"], [100.0, 96.0])
    assert hae.pullback_read(spy, _FRAG, -3.0, today=date(2026, 12, 24))["state"] == "fired"
    assert hae.pullback_read(spy, _FRAG, -3.0, today=date(2026, 12, 26))["state"] == "fired"


def test_pullback_unreadable_spy_is_unread():
    for bad in (None, pd.DataFrame()):
        r = hae.pullback_read(bad, _FRAG, -3.0, today=date(2026, 12, 23))
        assert r["state"] == "unread" and r["pullback"] is None and r["cause"]


def test_assess_pullback_wrapper_returns_only_the_fired_dict():
    spy = _spy(["2026-12-22", "2026-12-23"], [100.0, 96.0])
    pb = hae._assess_pullback(spy, _FRAG, -3.0)
    assert pb is not None and pb["index_pct"] == -4.0

"""Register row IndexBarLag, B2-lite C1 (docs/plans/lane-b-design-risk-check.md §3 B2;
owner 2026-12-21: measure first). `index_bar` stamps each market-index row with the ET
session date of its last bar and builds ONE log line when that date isn't the session
the read should show. Measurement only: no decision reads it. No network, no DB."""
from datetime import date, datetime
from unittest import mock
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from stock_analyzer import index_bar
from stock_analyzer.providers import yfinance_provider as yp

pytestmark = pytest.mark.fast

ET = ZoneInfo("America/New_York")


def _et(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=ET)


def _rows(sp="2026-12-21", nq="2026-12-21", dow="2026-12-21"):
    return [{"short": "S&P 500", "bar_session": sp},
            {"short": "NASDAQ", "bar_session": nq},
            {"short": "DOW", "bar_session": dow}]


# ═════════════════════ bar_session ════════════════════════════════════════════
def test_bar_session_et_aware_label():
    assert index_bar.bar_session(pd.Timestamp("2026-12-22", tz="America/New_York")) == date(2026, 12, 22)


def test_bar_session_utc_label_converts_to_et_date():
    assert index_bar.bar_session(pd.Timestamp("2026-12-22 05:00", tz="UTC")) == date(2026, 12, 22)
    assert index_bar.bar_session(pd.Timestamp("2026-12-22 03:00", tz="UTC")) == date(2026, 12, 21)


def test_bar_session_aware_datetime_converts_to_et_date():
    assert index_bar.bar_session(datetime(2026, 12, 22, 3, 0, tzinfo=ZoneInfo("UTC"))) == date(2026, 12, 21)


def test_bar_session_naive_is_the_date_as_is():
    assert index_bar.bar_session(pd.Timestamp("2026-12-22")) == date(2026, 12, 22)


def test_bar_session_date_passes_through():
    assert index_bar.bar_session(date(2026, 12, 22)) == date(2026, 12, 22)


@pytest.mark.parametrize("bad", [None, pd.NaT, "garbage", object(), 12.5])
def test_bar_session_unparseable_is_none(bad):
    assert index_bar.bar_session(bad) is None


# ═════════════════════ lag_line ═══════════════════════════════════════════════
def test_lag_line_before_open_expects_previous_session():
    assert index_bar.lag_line(_rows(), _et(2026, 12, 22, 9, 29)) is None


def test_lag_line_after_open_flags_behind_row():
    line = index_bar.lag_line(_rows(sp="2026-12-21", nq="2026-12-22", dow=None),
                              _et(2026, 12, 22, 9, 31))
    assert line == ("[index_bar] 09:31 ET read, expected session 2026-12-22: "
                    "S&P 500 2026-12-21 (behind), NASDAQ 2026-12-22, DOW no date")


def test_lag_line_all_on_expected_session_is_none():
    r = _rows("2026-12-22", "2026-12-22", "2026-12-22")
    assert index_bar.lag_line(r, _et(2026, 12, 22, 9, 31)) is None


def test_lag_line_saturday_after_holiday_reads_last_trading_day():
    # 12-25 is a market holiday: Sat 12-26's expected session is Thu 12-24
    assert index_bar.lag_line(_rows("2026-12-24", "2026-12-24", "2026-12-24"),
                              _et(2026, 12, 26, 10, 0)) is None


def test_lag_line_on_the_holiday_itself():
    assert index_bar.lag_line(_rows("2026-12-24", "2026-12-24", "2026-12-24"),
                              _et(2026, 12, 25, 12, 0)) is None


def test_lag_line_monday_after_holiday_week_is_behind():
    line = index_bar.lag_line(_rows("2026-12-24", "2026-12-24", "2026-12-24"),
                              _et(2026, 12, 28, 9, 31))
    assert line is not None and "S&P 500 2026-12-24 (behind)" in line
    assert "expected session 2026-12-28" in line


def test_lag_line_dst_change_day_monday():
    # EDT began Sun 2027-03-14; Mon 03-15 09:31 ET expects 03-15
    line = index_bar.lag_line(_rows("2027-03-12", "2027-03-12", "2027-03-12"),
                              _et(2027, 3, 15, 9, 31))
    assert line is not None and "(behind)" in line and "expected session 2027-03-15" in line


def test_lag_line_phantom_pre_open_row_is_ahead():
    line = index_bar.lag_line(_rows("2026-12-22", "2026-12-21", "2026-12-21"),
                              _et(2026, 12, 22, 8, 0))
    assert line == ("[index_bar] 08:00 ET read, expected session 2026-12-21: "
                    "S&P 500 2026-12-22 (ahead), NASDAQ 2026-12-21, DOW 2026-12-21")


def test_lag_line_no_date_row():
    line = index_bar.lag_line(_rows(dow=None), _et(2026, 12, 22, 9, 31))
    assert line is not None and "DOW no date" in line


def test_lag_line_unparseable_date_string_is_no_date():
    line = index_bar.lag_line(_rows(dow="nope"), _et(2026, 12, 22, 9, 31))
    assert line is not None and "DOW no date" in line


def test_lag_line_empty_rows_is_none():
    assert index_bar.lag_line([], _et(2026, 12, 22, 9, 31)) is None


@pytest.mark.parametrize("bad_now", [None, "garbage", 5, object()])
def test_lag_line_garbage_now_never_raises(bad_now):
    assert index_bar.lag_line(_rows(), bad_now) is None


def test_lag_line_expected_unknown_lists_rows_untagged():
    with mock.patch.object(index_bar, "expected_session", return_value=None):
        line = index_bar.lag_line(_rows(sp="2026-12-21", nq=None), _et(2026, 12, 22, 9, 31))
    assert line == ("[index_bar] 09:31 ET read, expected session unknown: "
                    "S&P 500 2026-12-21, NASDAQ no date, DOW 2026-12-21")


def test_expected_session_matches_session_label():
    assert index_bar.expected_session(_et(2026, 12, 22, 9, 31)) == date(2026, 12, 22)
    assert index_bar.expected_session(_et(2026, 12, 22, 9, 29)) == date(2026, 12, 21)
    assert index_bar.expected_session("garbage") is None


def test_module_does_not_import_session_label_or_data_at_top_level():
    import ast
    import pathlib
    src = pathlib.Path(index_bar.__file__).read_text(encoding="utf-8")
    top = [n for n in ast.parse(src).body if isinstance(n, (ast.Import, ast.ImportFrom))]
    text = " ".join(ast.dump(n) for n in top)
    assert "session_label" not in text and "'data'" not in text


# ═════════════════════ provider wiring ════════════════════════════════════════
def _frame(idx, rows_by_ticker):
    cols = pd.MultiIndex.from_tuples([("Close", t) for t in rows_by_ticker])
    data = {("Close", t): list(v) for t, v in rows_by_ticker.items()}
    return pd.DataFrame(data, index=idx, columns=cols)


_CLOSES = {"^DJI": [40000.0, 40400.0], "^GSPC": [5000.0, 5050.0], "^IXIC": [16000.0, 16160.0]}


def _frozen(y, m, d, hh, mm):
    now = _et(y, m, d, hh, mm)

    class _DT(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now

    return _DT


def test_provider_rows_carry_last_bar_session(capsys):
    idx = pd.DatetimeIndex(["2026-12-21", "2026-12-22"], tz="America/New_York")
    with mock.patch.object(yp.yf, "download", return_value=_frame(idx, _CLOSES)), \
         mock.patch.object(yp, "datetime", _frozen(2026, 12, 22, 10, 0)):
        rows = yp.YFinanceProvider().market_indices()
    assert {r["short"] for r in rows} == {"DOW", "S&P 500", "NASDAQ"}
    assert all(r["bar_session"] == "2026-12-22" for r in rows)
    assert "[index_bar]" not in capsys.readouterr().out          # on-session: no line


def test_provider_values_and_order_unchanged():
    idx = pd.DatetimeIndex(["2026-12-21", "2026-12-22"], tz="America/New_York")
    with mock.patch.object(yp.yf, "download", return_value=_frame(idx, _CLOSES)):
        rows = yp.YFinanceProvider().market_indices()
    assert [r["short"] for r in rows] == [s for t, s, _ in yp._INDICES if t in _CLOSES]
    sp = next(r for r in rows if r["short"] == "S&P 500")
    assert sp["price"] == 5050.0 and sp["change"] == 50.0 and sp["change_pct"] == 1.0
    # + prev_bar_session: additive (IndexReadMissingSession C2)
    assert set(sp) == {"short", "full", "price", "change", "change_pct", "fetched_at", "bar_session",
                       "prev_bar_session"}


def test_provider_prints_lag_line_when_last_bar_is_behind(capsys):
    idx = pd.DatetimeIndex(["2026-12-18", "2026-12-21"], tz="America/New_York")
    with mock.patch.object(yp.yf, "download", return_value=_frame(idx, _CLOSES)), \
         mock.patch.object(yp, "datetime", _frozen(2026, 12, 22, 9, 31)):
        rows = yp.YFinanceProvider().market_indices()
    assert len(rows) == 3 and all(r["bar_session"] == "2026-12-21" for r in rows)
    out = capsys.readouterr().out
    assert "[index_bar] 09:31 ET read, expected session 2026-12-22" in out
    assert "S&P 500 2026-12-21 (behind)" in out


def test_provider_lag_line_failure_never_breaks_the_read():
    idx = pd.DatetimeIndex(["2026-12-21", "2026-12-22"], tz="America/New_York")
    with mock.patch.object(yp.yf, "download", return_value=_frame(idx, _CLOSES)), \
         mock.patch.object(index_bar, "lag_line", side_effect=RuntimeError("boom")):
        rows = yp.YFinanceProvider().market_indices()
    assert len(rows) == 3

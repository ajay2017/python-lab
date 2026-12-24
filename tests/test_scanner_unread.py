"""Batch 2 C1: the scanner names what it did not read (ScanDropUnnamed,
MoversPartial, LivenessMissesDelisted leg 2).

`scan_sectors` / `scan_movers_checked` attach `attrs` to the frame they return:
  * requested - how many tickers were asked for;
  * unread    - requested tickers whose price slice was missing / empty, in request order;
  * (movers) read / stale - tickers with a current bar / tickers whose last bar is
    older than the newest last bar in the batch (never a mover candidate).
`yf.download` is mocked by replacing the module's `yf` reference, as in
tests/test_scanner.py.
"""
import pickle
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
import pytz

from stock_analyzer import scanner

pytestmark = pytest.mark.fast

_ET = pytz.timezone("America/New_York")


def _et(y, m, d, hh, mm=0):
    return _ET.localize(datetime(y, m, d, hh, mm))


# Fri 2026-12-18 after the close: the session cap is that day, matching the
# synthetic batches below (last bar Fri 12-18). Passed explicitly so no test
# depends on the real clock.
_FRI_CLOSE = _et(2026, 12, 18, 16, 30)


class _FakeYF:
    def __init__(self, df):
        self._df = df
        self.calls = 0

    def download(self, tickers, **kwargs):
        self.calls += 1
        return self._df


class _RaisingYF:
    def download(self, tickers, **kwargs):
        raise ConnectionError("yahoo down")


def _batch(tickers, n=70, base=100.0, tz=None, end="2026-12-18", lengths=None):
    """MultiIndex (Price, Ticker) batch over business days ending `end`.
    `lengths[t]` (rows) makes ticker t's bars stop early: the rows after its
    last bar are NaN (Yahoo's shape for a name that stopped trading), so
    `dropna()` leaves a frame whose last bar is earlier than the others'."""
    idx = pd.bdate_range(end=end, periods=n, tz=tz)
    data = {}
    for t in tickers:
        close = [base + i * 0.1 for i in range(n)]
        vol = [1_000_000.0] * n
        k = (lengths or {}).get(t)
        if k is not None:
            close = close[:k] + [float("nan")] * (n - k)
            vol = vol[:k] + [float("nan")] * (n - k)
        data[("Close", t)] = close
        data[("Volume", t)] = vol
    return pd.DataFrame(data, index=idx)


_UNI = {"S": ["AAA", "BBB", "CCC"]}


# --- scan_sectors -----------------------------------------------------------

def test_scan_sectors_names_a_ticker_dropped_from_the_batch(monkeypatch):
    raw = _batch(["AAA", "CCC"])  # BBB never came back
    monkeypatch.setattr(scanner, "yf", _FakeYF(raw))
    out = scanner.scan_sectors(["S"], universe=_UNI)
    assert len(out) == 2
    assert list(out["Rank"]) == [1, 2]
    assert out.attrs["unread"] == ["BBB"]
    assert out.attrs["requested"] == 3


def test_scan_sectors_all_read_has_empty_unread(monkeypatch):
    monkeypatch.setattr(scanner, "yf", _FakeYF(_batch(["AAA", "BBB", "CCC"])))
    out = scanner.scan_sectors(["S"], universe=_UNI)
    assert out.attrs["unread"] == []
    assert out.attrs["requested"] == 3


def test_scan_sectors_read_but_unscored_is_not_unread(monkeypatch):
    # BBB has only its last 5 rows (a short history that ends on the current bar, so
    # it is not stale): a frame was read, but _quick_score returns None.
    raw = _batch(["AAA", "BBB", "CCC"])
    raw.loc[raw.index[:-5], [("Close", "BBB"), ("Volume", "BBB")]] = float("nan")
    monkeypatch.setattr(scanner, "yf", _FakeYF(raw))
    out = scanner.scan_sectors(["S"], universe=_UNI,
                               now_et=datetime(2026, 12, 18, 16, 30, tzinfo=ZoneInfo("America/New_York")))
    assert "BBB" not in set(out["Ticker"])
    assert out.attrs["unread"] == []
    assert out.attrs["unscored"] == ["BBB"]
    assert out.attrs["stale"] == []


def test_scan_sectors_unread_keeps_request_order(monkeypatch):
    raw = _batch(["BBB"])
    monkeypatch.setattr(scanner, "yf", _FakeYF(raw))
    out = scanner.scan_sectors(["S"], universe=_UNI)
    assert out.attrs["unread"] == ["AAA", "CCC"]


def test_scan_sectors_every_ticker_dropped_carries_attrs_on_the_empty_frame(monkeypatch):
    monkeypatch.setattr(scanner, "yf", _FakeYF(_batch(["ZZZ"])))
    out = scanner.scan_sectors(["S"], universe=_UNI)
    assert out.empty
    assert out.attrs["requested"] == 3
    assert out.attrs["unread"] == ["AAA", "BBB", "CCC"]
    assert not out.attrs.get("download_failed")


def test_scan_sectors_download_exception_marks_download_failed(monkeypatch):
    monkeypatch.setattr(scanner, "yf", _RaisingYF())
    out = scanner.scan_sectors(["S"], universe=_UNI)
    assert out.empty
    assert out.attrs["requested"] == 3
    assert out.attrs["unread"] == ["AAA", "BBB", "CCC"]
    assert out.attrs["download_failed"] is True


def test_scan_sectors_empty_input_carries_zero_attrs(monkeypatch):
    fake = _FakeYF(pd.DataFrame())
    monkeypatch.setattr(scanner, "yf", fake)
    out = scanner.scan_sectors(["S"], universe={})
    assert out.empty
    assert out.attrs["requested"] == 0
    assert out.attrs["unread"] == []
    assert fake.calls == 0


def test_scan_sectors_flat_columns_multi_ticker_is_all_unread(monkeypatch):
    flat = pd.DataFrame({"Close": [1.0] * 40, "Volume": [1.0] * 40},
                        index=pd.bdate_range(end="2026-12-18", periods=40))
    monkeypatch.setattr(scanner, "yf", _FakeYF(flat))
    out = scanner.scan_sectors(["S"], universe=_UNI)
    assert out.empty
    assert out.attrs["unread"] == ["AAA", "BBB", "CCC"]


def test_scan_sectors_attrs_survive_a_pickle_round_trip(monkeypatch):
    # st.cache_data pickles the frame it caches.
    monkeypatch.setattr(scanner, "yf", _FakeYF(_batch(["AAA", "CCC"])))
    out = scanner.scan_sectors(["S"], universe=_UNI)
    back = pickle.loads(pickle.dumps(out))
    assert back.attrs["unread"] == ["BBB"]
    assert back.attrs["requested"] == 3


# --- scan_movers_checked ----------------------------------------------------

def _with_last_day_gain(raw, ticker, pct):
    raw = raw.copy()
    last = raw[("Close", ticker)].last_valid_index()
    prev = raw.loc[:last, ("Close", ticker)].dropna().iloc[-2]
    raw.loc[last, ("Close", ticker)] = prev * (1 + pct / 100)
    return raw


def test_movers_partial_batch_counts_read_and_unread(monkeypatch):
    raw = _with_last_day_gain(_batch(["AAA", "CCC"]), "AAA", 10.0)
    monkeypatch.setattr(scanner, "yf", _FakeYF(raw))
    out = scanner.scan_movers_checked(["AAA", "BBB", "CCC"], now_et=_FRI_CLOSE)
    assert list(out["Ticker"]) == ["AAA"]
    assert out.attrs["requested"] == 3
    assert out.attrs["read"] == 2
    assert out.attrs["unread"] == ["BBB"]
    assert out.attrs["stale"] == []


def test_movers_stale_ticker_is_not_a_mover_and_is_named(monkeypatch):
    # AAA's last bar is 2 sessions before the others' and it gained 20% on it.
    raw = _batch(["AAA", "BBB", "CCC"], lengths={"AAA": 68})
    raw = _with_last_day_gain(raw, "AAA", 20.0)
    monkeypatch.setattr(scanner, "yf", _FakeYF(raw))
    out = scanner.scan_movers_checked(["AAA", "BBB", "CCC"], now_et=_FRI_CLOSE)
    assert out.empty
    assert out.attrs["stale"] == ["AAA"]
    assert out.attrs["read"] == 2
    assert out.attrs["unread"] == []
    assert out.attrs["requested"] == 3


def test_movers_stale_ticker_excluded_but_current_mover_still_returned(monkeypatch):
    raw = _batch(["AAA", "BBB", "CCC"], lengths={"AAA": 68})
    raw = _with_last_day_gain(raw, "AAA", 20.0)
    raw = _with_last_day_gain(raw, "CCC", 8.0)
    monkeypatch.setattr(scanner, "yf", _FakeYF(raw))
    out = scanner.scan_movers_checked(["AAA", "BBB", "CCC"], now_et=_FRI_CLOSE)
    assert list(out["Ticker"]) == ["CCC"]
    assert out.attrs["stale"] == ["AAA"]


def test_movers_same_last_date_has_nothing_stale(monkeypatch):
    raw = _with_last_day_gain(_batch(["AAA", "BBB"]), "AAA", 10.0)
    monkeypatch.setattr(scanner, "yf", _FakeYF(raw))
    out = scanner.scan_movers_checked(["AAA", "BBB"], now_et=_FRI_CLOSE)
    assert out.attrs["stale"] == []
    assert out.attrs["read"] == 2
    assert list(out["Ticker"]) == ["AAA"]


def test_movers_yahoo_lag_everyone_on_yesterday_is_not_stale(monkeypatch):
    # Every last bar is Thu 12-17 while "today" is Fri 12-18: relative rule, no clock.
    raw = _with_last_day_gain(_batch(["AAA", "BBB"], end="2026-12-17"), "AAA", 10.0)
    monkeypatch.setattr(scanner, "yf", _FakeYF(raw))
    out = scanner.scan_movers_checked(["AAA", "BBB"], now_et=_FRI_CLOSE)
    assert out.attrs["stale"] == []
    assert out.attrs["read"] == 2
    assert list(out["Ticker"]) == ["AAA"]
    assert out.loc[0, "Day Change %"] == pytest.approx(10.0)


def test_movers_quiet_day_empty_frame_carries_all_attrs(monkeypatch):
    monkeypatch.setattr(scanner, "yf", _FakeYF(_batch(["AAA", "BBB"])))
    out = scanner.scan_movers_checked(["AAA", "BBB", "CCC"], now_et=_FRI_CLOSE)
    assert out.empty
    assert out.attrs == {"requested": 3, "read": 2, "unread": ["CCC"], "stale": [],
                         "gapped": [], "gap_missing": []}


def test_movers_every_ticker_stale_but_the_newest_reads_one_without_raising(monkeypatch):
    raw = _batch(["AAA", "BBB", "CCC"], lengths={"AAA": 60, "BBB": 65})
    monkeypatch.setattr(scanner, "yf", _FakeYF(raw))
    out = scanner.scan_movers_checked(["AAA", "BBB", "CCC"], now_et=_FRI_CLOSE)
    assert out.attrs["read"] == 1
    assert out.attrs["stale"] == ["AAA", "BBB"]


def test_movers_nothing_read_still_raises(monkeypatch):
    monkeypatch.setattr(scanner, "yf", _FakeYF(_batch(["ZZZ1", "ZZZ2"])))
    with pytest.raises(RuntimeError, match="movers"):
        scanner.scan_movers_checked(["AAA", "BBB"], now_et=_FRI_CLOSE)


@pytest.mark.parametrize("tz", [None, "America/New_York", "UTC"])
def test_movers_stale_rule_handles_naive_and_tz_aware_indexes(monkeypatch, tz):
    raw = _batch(["AAA", "BBB", "CCC"], lengths={"AAA": 68}, tz=tz)
    raw = _with_last_day_gain(raw, "AAA", 20.0)
    monkeypatch.setattr(scanner, "yf", _FakeYF(raw))
    out = scanner.scan_movers_checked(["AAA", "BBB", "CCC"], now_et=_FRI_CLOSE)
    assert out.attrs["stale"] == ["AAA"]
    assert out.empty


def test_movers_gainer_frame_attrs_and_pickle_round_trip(monkeypatch):
    raw = _with_last_day_gain(_batch(["AAA", "BBB", "CCC"]), "AAA", 10.0)
    monkeypatch.setattr(scanner, "yf", _FakeYF(raw))
    out = scanner.scan_movers_checked(["AAA", "BBB", "CCC", "DDD"], now_et=_FRI_CLOSE)
    assert list(out["Ticker"]) == ["AAA"]
    assert out.attrs == {"requested": 4, "read": 3, "unread": ["DDD"], "stale": [],
                         "gapped": [], "gap_missing": []}
    back = pickle.loads(pickle.dumps(out))
    assert back.attrs == out.attrs


def test_movers_empty_pickle_round_trip_keeps_attrs(monkeypatch):
    monkeypatch.setattr(scanner, "yf", _FakeYF(_batch(["AAA", "BBB"])))
    out = scanner.scan_movers_checked(["AAA", "BBB", "CCC"], now_et=_FRI_CLOSE)
    assert pickle.loads(pickle.dumps(out)).attrs == out.attrs


# --- session cap on the stale reference (FIX-FIRST, batch 2 C1) --------------

def test_movers_sunday_one_later_dated_name_does_not_make_the_rest_stale(monkeypatch):
    # Sun 12-20 12:00 ET: AAA/BBB/CCC last bar Fri 12-18 (CCC +9%); DDD carries a
    # 12-21 bar (e.g. a KRX name whose next-day bar already exists). The cap is
    # Fri 12-18, so nobody is stale and CCC is still returned.
    base = _with_last_day_gain(_batch(["AAA", "BBB", "CCC"], end="2026-12-18"), "CCC", 9.0)
    ddd = _batch(["DDD"], end="2026-12-21")
    raw = pd.concat([base, ddd], axis=1)
    monkeypatch.setattr(scanner, "yf", _FakeYF(raw))
    out = scanner.scan_movers_checked(["AAA", "BBB", "CCC", "DDD"],
                                      now_et=_et(2026, 12, 20, 12))
    assert out.attrs["stale"] == []
    assert out.attrs["read"] == 4
    assert out.attrs["unread"] == []
    assert list(out["Ticker"]) == ["CCC"]


def test_movers_pre_open_monday_one_name_on_the_new_day_makes_nothing_stale(monkeypatch):
    # Mon 12-21 08:00 ET (before the open): one name already has a 12-21 row.
    raw = pd.concat([_batch(["AAA", "BBB"], end="2026-12-18"),
                     _batch(["CCC"], end="2026-12-21")], axis=1)
    monkeypatch.setattr(scanner, "yf", _FakeYF(raw))
    out = scanner.scan_movers_checked(["AAA", "BBB", "CCC"],
                                      now_et=_et(2026, 12, 21, 8))
    assert out.attrs["stale"] == []
    assert out.attrs["read"] == 3


def test_movers_after_the_open_partial_rollover_names_the_laggards(monkeypatch):
    # Mon 12-21 11:00 ET: AAA/BBB have today's bar, CCC is still on Fri 12-18.
    raw = _batch(["AAA", "BBB", "CCC"], end="2026-12-21", lengths={"CCC": 69})
    monkeypatch.setattr(scanner, "yf", _FakeYF(raw))
    out = scanner.scan_movers_checked(["AAA", "BBB", "CCC"],
                                      now_et=_et(2026, 12, 21, 11))
    assert out.attrs["stale"] == ["CCC"]
    assert out.attrs["read"] == 2


def test_movers_duplicate_input_tickers_are_counted_once(monkeypatch):
    raw = _batch(["AAA", "BBB"], lengths={"AAA": 68})
    monkeypatch.setattr(scanner, "yf", _FakeYF(raw))
    out = scanner.scan_movers_checked(["AAA", "AAA", "BBB"], now_et=_FRI_CLOSE)
    assert out.attrs["stale"] == ["AAA"]
    assert out.attrs["read"] == 1
    assert out.attrs["unread"] == []
    assert out.attrs["requested"] == 2


def test_movers_nan_volume_on_the_last_row_is_not_stale_and_still_a_mover(monkeypatch):
    raw = _with_last_day_gain(_batch(["AAA", "BBB"]), "AAA", 10.0)
    raw.loc[raw.index[-1], ("Volume", "AAA")] = float("nan")
    monkeypatch.setattr(scanner, "yf", _FakeYF(raw))
    out = scanner.scan_movers_checked(["AAA", "BBB"], now_et=_FRI_CLOSE)
    assert out.attrs["stale"] == []
    assert out.attrs["read"] == 2
    assert list(out["Ticker"]) == ["AAA"]
    assert out.loc[0, "Day Change %"] == pytest.approx(10.0)

"""Batch 2 C2a + C2b: `scan_sectors` names what it could not score and drops
names that stopped trading (ScanSectorsNoStaleRule).

C2a attrs on every return path: `requested_tickers`, `unscored` (and, from C1,
`requested` / `unread`).
C2b stale rule: reference date = newest Close-valid last bar across the batch,
capped at the current price session (`session_label.price_move_session`); a name
is stale when it is MORE than `ROSTER_STALE_MAX_SESSIONS` NYSE sessions behind
that reference (`data.trading_sessions_between` counts (last_bar, ref], so
exactly N behind is kept). `now_et` is injected everywhere: no test reads the
wall clock. `yf.download` is mocked by replacing the module's `yf`, as in
tests/test_scanner.py.
"""
import pickle
from datetime import date, datetime

import pandas as pd
import pytest
import pytz

from stock_analyzer import constants as C
from stock_analyzer import data, scanner

pytestmark = pytest.mark.fast

_ET = pytz.timezone("America/New_York")
N = C.ROSTER_STALE_MAX_SESSIONS


def _et(y, m, d, hh, mm=0):
    return _ET.localize(datetime(y, m, d, hh, mm))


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


def _trading_days_ending(end: date, n: int) -> list:
    out, d = [], end
    while len(out) < n:
        if data.is_trading_day(d):
            out.append(d)
        d = d.fromordinal(d.toordinal() - 1)
    return sorted(out)


def _batch(last_bars: dict, n=70, start_rows=None):
    """MultiIndex (Price, Ticker) batch. Each ticker has valid bars on every
    index date up to and including its own last bar (NaN after: Yahoo's shape
    for a name that stopped trading). The index is `n` NYSE sessions ending at
    the newest last bar (that date is added if it is not a session, e.g. a
    phantom or next-day bar). `start_rows[t]` limits ticker t to its LAST k
    valid rows (a short history that still ends on its last bar)."""
    end_all = max(last_bars.values())
    days = _trading_days_ending(end_all, n)
    if end_all not in days:
        days.append(end_all)
    idx = pd.DatetimeIndex(days)
    cols = {}
    for t, last in last_bars.items():
        valid = [d <= last for d in days]
        if start_rows and t in start_rows:
            k = start_rows[t]
            seen, keep = 0, []
            for ok in reversed(valid):
                if ok and seen < k:
                    keep.append(True)
                    seen += 1
                else:
                    keep.append(False)
            valid = list(reversed(keep))
        base = 100.0 + (sum(map(ord, t)) % 7)
        cols[("Close", t)] = [base + i * 0.1 if v else float("nan")
                              for i, v in enumerate(valid)]
        cols[("Volume", t)] = [1_000_000.0 if v else float("nan") for v in valid]
    return pd.DataFrame(cols, index=idx)


def _run(monkeypatch, last_bars, now_et, universe=None, **kw):
    raw = _batch(last_bars, **kw)
    monkeypatch.setattr(scanner, "yf", _FakeYF(raw))
    uni = universe or {"S": list(last_bars)}
    return scanner.scan_sectors(["S"], universe=uni, now_et=now_et)


def _stale_tickers(out):
    return [row["ticker"] for row in out.attrs["stale"]]


# --- the strict boundary on the constant -------------------------------------

def test_roster_stale_max_sessions_is_the_governed_constant():
    assert N == 5
    assert scanner.ROSTER_STALE_MAX_SESSIONS is C.ROSTER_STALE_MAX_SESSIONS


def test_trading_sessions_between_convention_exactly_n_behind_counts_n():
    # (last_bar, ref]: Fri 12-11 -> Fri 12-18 is 5 sessions.
    assert data.trading_sessions_between(date(2026, 12, 11), date(2026, 12, 18)) == 5


def test_exactly_n_sessions_behind_is_kept_and_n_plus_one_is_stale(monkeypatch):
    # Reference Fri 2026-12-18. 12-11 is 5 sessions behind (kept); 12-10 is 6.
    out = _run(monkeypatch,
               {"AAA": date(2026, 12, 18), "KEPT": date(2026, 12, 11),
                "OLD": date(2026, 12, 10)},
               now_et=_et(2026, 12, 18, 16, 30))
    assert set(out["Ticker"]) == {"AAA", "KEPT"}
    assert out.attrs["stale"] == [{"ticker": "OLD", "last_bar": "2026-12-10"}]
    assert list(out["Rank"]) == [1, 2]


def test_one_to_n_sessions_behind_keeps_ranking(monkeypatch):
    # Reference Fri 12-18; 1..5 sessions behind all keep their ranking.
    lasts = {"AAA": date(2026, 12, 18), "B1": date(2026, 12, 17),
             "B2": date(2026, 12, 16), "B3": date(2026, 12, 15),
             "B4": date(2026, 12, 14), "B5": date(2026, 12, 11)}
    out = _run(monkeypatch, lasts, now_et=_et(2026, 12, 18, 16, 30))
    assert set(out["Ticker"]) == set(lasts)
    assert out.attrs["stale"] == []


def test_stale_name_is_not_scored_so_it_is_not_unscored_or_unread(monkeypatch):
    out = _run(monkeypatch,
               {"AAA": date(2026, 12, 18), "OLD": date(2026, 11, 2)},
               now_et=_et(2026, 12, 18, 16, 30))
    assert list(out["Ticker"]) == ["AAA"]
    assert _stale_tickers(out) == ["OLD"]
    assert out.attrs["unread"] == []
    assert out.attrs["unscored"] == []
    assert out.attrs["requested_tickers"] == ["AAA", "OLD"]


def test_stale_listed_in_request_order_with_iso_last_bar(monkeypatch):
    out = _run(monkeypatch,
               {"AAA": date(2026, 12, 18), "ZED": date(2026, 11, 2),
                "OLD": date(2026, 11, 20)},
               now_et=_et(2026, 12, 18, 16, 30),
               universe={"S": ["ZED", "AAA", "OLD"]})
    assert out.attrs["stale"] == [{"ticker": "ZED", "last_bar": "2026-11-02"},
                                  {"ticker": "OLD", "last_bar": "2026-11-20"}]


def test_all_names_equally_old_are_not_stale(monkeypatch):
    # The reference is relative to the batch (Yahoo lag / a quiet feed), so a
    # batch whose newest bar is old marks nothing stale.
    out = _run(monkeypatch,
               {"AAA": date(2026, 12, 4), "BBB": date(2026, 12, 4)},
               now_et=_et(2026, 12, 18, 16, 30))
    assert out.attrs["stale"] == []
    assert set(out["Ticker"]) == {"AAA", "BBB"}


# --- time-context matrix: (clock, expected reference, kept N behind, stale N+1)

_MATRIX = [
    # Saturday visit: reference = Friday 12-18.
    ("saturday", _et(2026, 12, 19, 12, 0), date(2026, 12, 18),
     date(2026, 12, 11), date(2026, 12, 10)),
    # Holiday Fri 2026-12-25: reference = Thu 12-24; 5 behind = Thu 12-17.
    ("christmas", _et(2026, 12, 25, 10, 0), date(2026, 12, 24),
     date(2026, 12, 17), date(2026, 12, 16)),
    # Day after Thanksgiving (11-26 skipped), after the close: reference = 11-27.
    ("thanksgiving_skip", _et(2026, 11, 27, 16, 30), date(2026, 11, 27),
     date(2026, 11, 19), date(2026, 11, 18)),
    # Thanksgiving Thursday itself: reference = Wed 11-25; 5 behind = 11-18.
    ("thanksgiving_day", _et(2026, 11, 26, 12, 0), date(2026, 11, 25),
     date(2026, 11, 18), date(2026, 11, 17)),
    # DST Sunday 2027-03-14 (clocks sprang forward at 02:00): reference = Fri 03-12.
    ("dst_sunday", _et(2027, 3, 14, 12, 0), date(2027, 3, 12),
     date(2027, 3, 5), date(2027, 3, 4)),
    # Monday 03-15 open (09:45 ET, bar exists): reference = today.
    ("dst_monday_open", _et(2027, 3, 15, 9, 45), date(2027, 3, 15),
     date(2027, 3, 8), date(2027, 3, 5)),
    # Monday 03-15 before the open (09:15 ET): reference = Fri 03-12.
    ("dst_monday_pre_open", _et(2027, 3, 15, 9, 15), date(2027, 3, 12),
     date(2027, 3, 5), date(2027, 3, 4)),
    # 16:30 ET Friday: reference = today.
    ("after_close", _et(2026, 12, 18, 16, 30), date(2026, 12, 18),
     date(2026, 12, 11), date(2026, 12, 10)),
]


@pytest.mark.parametrize("label,now_et,ref,kept,stale", _MATRIX,
                         ids=[m[0] for m in _MATRIX])
def test_time_context_matrix(monkeypatch, label, now_et, ref, kept, stale):
    out = _run(monkeypatch,
               {"CUR": ref, "KEPT": kept, "OLD": stale}, now_et=now_et)
    assert set(out["Ticker"]) == {"CUR", "KEPT"}, label
    assert out.attrs["stale"] == [
        {"ticker": "OLD", "last_bar": stale.isoformat()}], label


def test_saturday_phantom_monday_bar_does_not_move_the_reference(monkeypatch):
    # Saturday 12-19: cap = Fri 12-18. A phantom bar dated Mon 12-21 must not
    # become the reference; if it did, KEPT (5 behind Fri) would be 6 behind.
    out = _run(monkeypatch,
               {"CUR": date(2026, 12, 18), "KEPT": date(2026, 12, 11),
                "PHANTOM": date(2026, 12, 21)},
               now_et=_et(2026, 12, 19, 12, 0))
    assert out.attrs["stale"] == []
    assert set(out["Ticker"]) == {"CUR", "KEPT", "PHANTOM"}


def test_premarket_phantom_row_dated_today_does_not_make_the_others_stale(monkeypatch):
    # 09:00 ET Fri 12-18, before the open: cap = Thu 12-17. One pre-open phantom
    # row dated today must not push the reference to 12-18.
    out = _run(monkeypatch,
               {"CUR": date(2026, 12, 17), "KEPT": date(2026, 12, 10),
                "OLD": date(2026, 12, 9), "PHANTOM": date(2026, 12, 18)},
               now_et=_et(2026, 12, 18, 9, 0))
    assert set(out["Ticker"]) == {"CUR", "KEPT", "PHANTOM"}
    assert out.attrs["stale"] == [{"ticker": "OLD", "last_bar": "2026-12-09"}]


def test_krx_style_next_day_bar_does_not_move_the_reference(monkeypatch):
    # Thu 12-17 17:00 ET: a KRX name already has Fri 12-18's bar. The cap holds
    # the reference at 12-17, so the US names are not stale and N-behind-12-17 is kept.
    out = _run(monkeypatch,
               {"KRX": date(2026, 12, 18), "CUR": date(2026, 12, 17),
                "KEPT": date(2026, 12, 10), "OLD": date(2026, 12, 9)},
               now_et=_et(2026, 12, 17, 17, 0))
    assert set(out["Ticker"]) == {"KRX", "CUR", "KEPT"}
    assert _stale_tickers(out) == ["OLD"]


def test_name_dated_after_the_cap_is_ranked_not_stale(monkeypatch):
    out = _run(monkeypatch,
               {"KRX": date(2026, 12, 18), "CUR": date(2026, 12, 17)},
               now_et=_et(2026, 12, 17, 17, 0))
    assert "KRX" in set(out["Ticker"])
    assert out.attrs["stale"] == []


def test_close_only_last_bar_nan_volume_on_last_row_is_not_stale(monkeypatch):
    # AAA's last row has a valid Close but NaN Volume; the Close-valid last
    # bar is 12-18, so it is current (movers rule, same helper).
    raw = _batch({"AAA": date(2026, 12, 18), "BBB": date(2026, 12, 18)})
    raw.loc[raw.index[-1], ("Volume", "AAA")] = float("nan")
    monkeypatch.setattr(scanner, "yf", _FakeYF(raw))
    out = scanner.scan_sectors(["S"], universe={"S": ["AAA", "BBB"]},
                               now_et=_et(2026, 12, 18, 16, 30))
    assert out.attrs["stale"] == []
    assert "AAA" in set(out["Ticker"])


# --- C2a attrs on every return path -------------------------------------------

_ATTR_KEYS = {"requested", "requested_tickers", "unread", "unscored", "stale"}


def test_attrs_on_the_ranked_frame(monkeypatch):
    out = _run(monkeypatch, {"AAA": date(2026, 12, 18), "BBB": date(2026, 12, 18)},
               now_et=_et(2026, 12, 18, 16, 30))
    assert _ATTR_KEYS <= set(out.attrs)
    assert out.attrs["requested"] == 2
    assert out.attrs["requested_tickers"] == ["AAA", "BBB"]
    assert out.attrs["unread"] == [] and out.attrs["unscored"] == []
    assert out.attrs["stale"] == []


def test_attrs_on_the_no_results_empty_frame(monkeypatch):
    # Every requested name is unread (the batch has other tickers only).
    raw = _batch({"ZZZ": date(2026, 12, 18)})
    monkeypatch.setattr(scanner, "yf", _FakeYF(raw))
    out = scanner.scan_sectors(["S"], universe={"S": ["AAA", "BBB"]},
                               now_et=_et(2026, 12, 18, 16, 30))
    assert out.empty
    assert _ATTR_KEYS <= set(out.attrs)
    assert out.attrs["unread"] == ["AAA", "BBB"]
    assert out.attrs["requested_tickers"] == ["AAA", "BBB"]
    assert out.attrs["unscored"] == [] and out.attrs["stale"] == []


def test_attrs_on_the_download_failed_path(monkeypatch):
    monkeypatch.setattr(scanner, "yf", _RaisingYF())
    out = scanner.scan_sectors(["S"], universe={"S": ["AAA", "BBB"]},
                               now_et=_et(2026, 12, 18, 16, 30))
    assert out.empty
    assert _ATTR_KEYS <= set(out.attrs)
    assert out.attrs["download_failed"] is True
    assert out.attrs["requested_tickers"] == ["AAA", "BBB"]
    assert out.attrs["unread"] == ["AAA", "BBB"]
    assert out.attrs["unscored"] == []
    assert out.attrs["stale"] == []


def test_attrs_on_the_empty_request_path(monkeypatch):
    fake = _FakeYF(pd.DataFrame())
    monkeypatch.setattr(scanner, "yf", fake)
    out = scanner.scan_sectors(["S"], universe={}, now_et=_et(2026, 12, 18, 16, 30))
    assert out.empty and fake.calls == 0
    assert _ATTR_KEYS <= set(out.attrs)
    assert out.attrs["requested"] == 0
    assert out.attrs["requested_tickers"] == []
    assert out.attrs["unread"] == [] and out.attrs["unscored"] == []
    assert out.attrs["stale"] == []


def test_attrs_on_the_all_unscored_empty_frame(monkeypatch):
    # Every read name is unscored (5 rows each): the no-results path carries them.
    out = _run(monkeypatch,
               {"AAA": date(2026, 12, 18), "BBB": date(2026, 12, 18)},
               now_et=_et(2026, 12, 18, 16, 30),
               start_rows={"AAA": 5, "BBB": 5})
    assert out.empty
    assert out.attrs["unscored"] == ["AAA", "BBB"]
    assert out.attrs["unread"] == []
    assert out.attrs["stale"] == []


def test_requested_tickers_is_deduped_in_request_order_with_watchlist_last(monkeypatch):
    raw = _batch({t: date(2026, 12, 18) for t in ["CCC", "AAA", "BBB", "WWW"]})
    monkeypatch.setattr(scanner, "yf", _FakeYF(raw))
    out = scanner.scan_sectors(
        ["S", "T"], universe={"S": ["CCC", "AAA"], "T": ["AAA", "BBB"]},
        extra_tickers=["www", "CCC", " "], now_et=_et(2026, 12, 18, 16, 30))
    assert out.attrs["requested_tickers"] == ["CCC", "AAA", "BBB", "WWW"]
    assert out.attrs["requested"] == 4


def test_unscored_names_a_read_name_with_too_little_history(monkeypatch):
    out = _run(monkeypatch,
               {"AAA": date(2026, 12, 18), "BBB": date(2026, 12, 18),
                "CCC": date(2026, 12, 18)},
               now_et=_et(2026, 12, 18, 16, 30), start_rows={"BBB": 5})
    assert set(out["Ticker"]) == {"AAA", "CCC"}
    assert out.attrs["unscored"] == ["BBB"]
    assert out.attrs["unread"] == []
    assert out.attrs["stale"] == []


def test_unread_unscored_stale_and_ranked_partition_the_request(monkeypatch):
    raw = _batch({"OK": date(2026, 12, 18), "SHORT": date(2026, 12, 18),
                  "OLD": date(2026, 11, 2)}, start_rows={"SHORT": 5})
    monkeypatch.setattr(scanner, "yf", _FakeYF(raw))
    out = scanner.scan_sectors(
        ["S"], universe={"S": ["OK", "GONE", "SHORT", "OLD"]},
        now_et=_et(2026, 12, 18, 16, 30))
    a = out.attrs
    parts = (list(out["Ticker"]) + a["unread"] + a["unscored"]
             + _stale_tickers(out))
    assert sorted(parts) == sorted(a["requested_tickers"])
    assert a["unread"] == ["GONE"] and a["unscored"] == ["SHORT"]
    assert _stale_tickers(out) == ["OLD"]


def test_download_failure_empty_is_not_confused_with_stale(monkeypatch):
    # (guards the early-return ordering) a failed download never reaches the
    # stale rule and never claims a name is stale.
    monkeypatch.setattr(scanner, "yf", _RaisingYF())
    out = scanner.scan_sectors(["S"], universe={"S": ["AAA"]},
                               now_et=_et(2026, 12, 18, 16, 30))
    assert out.attrs["stale"] == []


# --- attrs survive pickle, copy and relabel -----------------------------------

def test_attrs_survive_pickle_and_copy(monkeypatch):
    out = _run(monkeypatch,
               {"AAA": date(2026, 12, 18), "OLD": date(2026, 11, 2)},
               now_et=_et(2026, 12, 18, 16, 30))
    for clone in (pickle.loads(pickle.dumps(out)), out.copy()):
        assert clone.attrs["stale"] == [{"ticker": "OLD", "last_bar": "2026-11-02"}]
        assert clone.attrs["requested_tickers"] == ["AAA", "OLD"]
        assert clone.attrs["unscored"] == []


def test_empty_frame_attrs_survive_pickle_and_copy(monkeypatch):
    monkeypatch.setattr(scanner, "yf", _RaisingYF())
    out = scanner.scan_sectors(["S"], universe={"S": ["AAA"]},
                               now_et=_et(2026, 12, 18, 16, 30))
    for clone in (pickle.loads(pickle.dumps(out)), out.copy()):
        assert clone.attrs["download_failed"] is True
        assert clone.attrs["requested_tickers"] == ["AAA"]
        assert clone.attrs["unscored"] == [] and clone.attrs["stale"] == []


# --- the movers rule still shares the same reference helper --------------------

def test_batch_reference_date_caps_at_the_current_session():
    ref = scanner._batch_reference_date(
        [date(2026, 12, 18), date(2026, 12, 17), None], _et(2026, 12, 17, 17, 0))
    assert ref == date(2026, 12, 17)
    assert scanner._batch_reference_date([None], _et(2026, 12, 17, 17, 0)) is None
    assert scanner._batch_reference_date([], _et(2026, 12, 17, 17, 0)) is None
    # Reference below the cap is the newest bar, not the cap.
    assert scanner._batch_reference_date(
        [date(2026, 12, 4)], _et(2026, 12, 18, 16, 30)) == date(2026, 12, 4)


def test_movers_stale_rule_unchanged_by_the_shared_helper(monkeypatch):
    raw = _batch({"AAA": date(2026, 12, 18), "OLD": date(2026, 12, 17)})
    raw.loc[raw.index[-1], ("Close", "AAA")] = raw[("Close", "AAA")].iloc[-2] * 1.10
    monkeypatch.setattr(scanner, "yf", _FakeYF(raw))
    out = scanner.scan_movers_checked(["AAA", "OLD"], now_et=_et(2026, 12, 18, 16, 30))
    assert list(out["Ticker"]) == ["AAA"]
    assert out.attrs["stale"] == ["OLD"]
    assert out.attrs["read"] == 1

"""R6 C4: the fundamentals write-through guard.

A thin live read (e.g. 1 of 4 core metrics) used to overwrite a fuller saved copy
(4 of 4) that the fallback could still serve on a later day when live fails
entirely. The guard keeps the fuller, still-servable saved copy.

Three layers:
  * fundamentals.should_write_through  -- the pure decision (boundaries)
  * db.load_fundamentals_cache_or_none -- the three-state read (None / {} / dict)
  * bundle_loader.load_bundle wiring   -- when live clears the gate
"""
import logging
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from stock_analyzer import bundle_loader, db
from stock_analyzer import fundamentals as fnd
from stock_analyzer.constants import FUNDAMENTALS_CACHE_MAX_AGE_DAYS

pytestmark = pytest.mark.fast

_MAX = FUNDAMENTALS_CACHE_MAX_AGE_DAYS
_KEYS = fnd.CORE_BQ_KEYS


def _fin(n):
    """A financials dict with exactly n of the core metrics present."""
    return {k: 1.0 for k in _KEYS[:n]}


# ─── should_write_through (pure) ──────────────────────────────────────────────

def test_no_cache_writes():
    assert fnd.should_write_through(_fin(1), None, None, _MAX) is True


def test_empty_cache_dict_writes():
    assert fnd.should_write_through(_fin(1), {}, 0, _MAX) is True


def test_fuller_fresh_cache_keeps_saved_copy():
    assert fnd.should_write_through(_fin(1), _fin(4), 0, _MAX) is False


def test_fuller_cache_at_max_age_is_still_protected():
    assert fnd.should_write_through(_fin(1), _fin(4), _MAX, _MAX) is False


def test_fuller_cache_one_day_past_max_writes():
    assert fnd.should_write_through(_fin(1), _fin(4), _MAX + 1, _MAX) is True


def test_unknown_age_writes():
    assert fnd.should_write_through(_fin(1), _fin(4), None, _MAX) is True


def test_equal_counts_write_live_is_fresher():
    assert fnd.should_write_through(_fin(2), _fin(2), 0, _MAX) is True


def test_thinner_cache_writes():
    assert fnd.should_write_through(_fin(3), _fin(1), 0, _MAX) is True


def test_garbage_inputs_write_and_never_raise():
    assert fnd.should_write_through(None, "junk", "x", None) is True
    assert fnd.should_write_through(object(), 5, 0, _MAX) is True
    assert fnd.should_write_through(_fin(1), [1, 2], 0, _MAX) is True
    assert fnd.should_write_through(_fin(1), _fin(4), 0, "7") is True
    assert fnd.should_write_through({}, _fin(2), 0, _MAX) is False   # live empty, cache fuller


# ─── db.load_fundamentals_cache_or_none (three-state read) ────────────────────

class _Exec:
    def __init__(self, data):
        self.data = data


class _FakeTable:
    def __init__(self, rows):
        self._rows = rows

    def select(self, _cols):
        return self

    def eq(self, _col, _val):
        return self

    def limit(self, _n):
        return self

    def maybe_single(self):                      # house rule: must NOT be used
        raise AssertionError("maybe_single is banned; use .limit(1).execute().data")

    def execute(self):
        return _Exec(self._rows)


class _FakeClient:
    def __init__(self, rows):
        self._rows = rows

    def table(self, name):
        assert name == "fundamentals_cache"
        return _FakeTable(self._rows)


class _RaisingClient:
    def table(self, _name):
        raise Exception('relation "fundamentals_cache" does not exist')


def _db_with(monkeypatch, client, has=True):
    monkeypatch.setattr(db, "has_db", lambda: has)
    monkeypatch.setattr(db, "_client", lambda: client)


def test_or_none_exception_is_none(monkeypatch):
    _db_with(monkeypatch, _RaisingClient())
    assert db.load_fundamentals_cache_or_none("AAPL") is None


def test_or_none_no_rows_is_empty_dict(monkeypatch):
    _db_with(monkeypatch, _FakeClient([]))
    assert db.load_fundamentals_cache_or_none("AAPL") == {}


@pytest.mark.parametrize("fin", [None, {}, "junk", [1, 2]])
def test_or_none_malformed_financials_is_empty_dict(monkeypatch, fin):
    _db_with(monkeypatch, _FakeClient([{"financials": fin, "fetched_at": "2026-12-01T00:00:00+00:00"}]))
    assert db.load_fundamentals_cache_or_none("AAPL") == {}


def test_or_none_good_row_is_dict(monkeypatch):
    fin = _fin(4)
    _db_with(monkeypatch, _FakeClient([{"financials": fin, "fetched_at": "2026-12-01T00:00:00+00:00"}]))
    out = db.load_fundamentals_cache_or_none("aapl")
    assert out == {"financials": fin, "fetched_at": "2026-12-01T00:00:00+00:00"}


def test_or_none_no_db_is_empty_dict(monkeypatch):
    _db_with(monkeypatch, _RaisingClient(), has=False)
    assert db.load_fundamentals_cache_or_none("AAPL") == {}


def test_legacy_load_unchanged_still_none_on_miss(monkeypatch):
    _db_with(monkeypatch, _FakeClient([]))
    assert db.load_fundamentals_cache("AAPL") is None


# ─── bundle_loader wiring ─────────────────────────────────────────────────────

_INFO_KEYS = {
    "revenue_growth": "revenueGrowth", "earnings_growth": "earningsGrowth",
    "profit_margins": "profitMargins", "debt_to_equity": "debtToEquity",
}


def _info(n):
    info = {"sector": ""}
    for k in _KEYS[:n]:
        info[_INFO_KEYS[k]] = 0.1
    return info


def _price_df(n=60):
    idx = pd.date_range("2024-01-01", periods=n, freq="D")
    closes = [100 + i * 0.3 for i in range(n)]
    return pd.DataFrame({"Close": closes, "High": [c + 1 for c in closes],
                         "Low": [c - 1 for c in closes], "Open": closes,
                         "Volume": [1_000_000.0] * n}, index=idx)


class _RecDb:
    """Records the fundamentals-cache calls; every other call is a safe no-op."""

    def __init__(self, or_none_result):
        self.or_none_result = or_none_result
        self.saves = []
        self.or_none_reads = 0
        self.legacy_reads = 0

    def save_fundamentals_cache(self, ticker, fin):
        self.saves.append((ticker, fin))
        return True

    def load_fundamentals_cache_or_none(self, ticker):
        self.or_none_reads += 1
        return self.or_none_result

    def load_fundamentals_cache(self, ticker):
        self.legacy_reads += 1
        return None

    save_bundle_cache = staticmethod(lambda *a, **k: None)
    load_bundle_cache = staticmethod(lambda *a, **k: None)
    load_analyst_coverage = staticmethod(lambda *a, **k: None)
    load_analyst_coverage_or_none = staticmethod(lambda *a, **k: None)
    save_sector_cache = staticmethod(lambda *a, **k: None)
    load_sector_cache = staticmethod(lambda *a, **k: "")
    save_etf_lookthrough_cache = staticmethod(lambda *a, **k: None)
    load_etf_lookthrough_cache = staticmethod(lambda *a, **k: None)
    load_sentiment_llm_cache = staticmethod(lambda *a, **k: None)
    save_sentiment_llm_cache = staticmethod(lambda *a, **k: None)


def _load(monkeypatch, live_n, or_none_result):
    rec = _RecDb(or_none_result)
    monkeypatch.setattr(bundle_loader, "db", rec)
    monkeypatch.setattr(bundle_loader, "fetch_ticker_bundle", lambda t, p: {
        "history": _price_df(), "info": _info(live_n), "news": [],
        "earnings": {}, "revisions": {}, "_info_source": "test"})
    bundle_loader.load_bundle("TESTX")
    return rec


def _row(n, age_days, extra_minutes=0):
    ts = datetime.now(timezone.utc) - timedelta(days=age_days, minutes=extra_minutes)
    return {"financials": _fin(n), "fetched_at": ts.isoformat()}


def test_live_complete_writes_without_reading_cache(monkeypatch):
    rec = _load(monkeypatch, 4, _row(4, 0))
    assert len(rec.saves) == 1
    assert rec.or_none_reads == 0


def test_thin_live_and_read_failed_skips_write_and_logs(monkeypatch, caplog):
    with caplog.at_level(logging.WARNING, logger=bundle_loader.__name__):
        rec = _load(monkeypatch, 1, None)
    assert rec.saves == []
    assert any(r.levelno == logging.WARNING and "TESTX" in r.getMessage()
               and "write-through skipped" in r.getMessage() for r in caplog.records)


def test_thin_live_and_no_saved_row_writes(monkeypatch):
    rec = _load(monkeypatch, 1, {})
    assert len(rec.saves) == 1


def test_thin_live_and_fresh_fuller_row_keeps_saved_copy(monkeypatch, caplog):
    with caplog.at_level(logging.INFO, logger=bundle_loader.__name__):
        rec = _load(monkeypatch, 1, _row(4, 1))
    assert rec.saves == []
    assert any(r.levelno == logging.INFO and "TESTX" in r.getMessage()
               for r in caplog.records)


def test_thin_live_and_stale_fuller_row_writes(monkeypatch):
    rec = _load(monkeypatch, 1, _row(4, _MAX + 1))
    assert len(rec.saves) == 1


def test_thin_live_and_thinner_saved_row_writes(monkeypatch):
    rec = _load(monkeypatch, 2, _row(1, 0))
    assert len(rec.saves) == 1


def test_thin_live_row_without_stamp_writes(monkeypatch):
    rec = _load(monkeypatch, 1, {"financials": _fin(4), "fetched_at": None})
    assert len(rec.saves) == 1


def test_live_below_gate_still_uses_legacy_fallback_read_and_never_writes(monkeypatch):
    rec = _load(monkeypatch, 0, _row(4, 0))
    assert rec.saves == []
    assert rec.legacy_reads == 1
    assert rec.or_none_reads == 0


# ─── guard and reader agree on age ────────────────────────────────────────────

def test_age_boundary_uses_the_fallback_readers_age(monkeypatch):
    # 7 days + 1 minute reads as 7 whole days -> still servable -> protected.
    rec = _load(monkeypatch, 1, _row(4, _MAX, extra_minutes=1))
    assert bundle_loader._cache_age_in_days(_row(4, _MAX, extra_minutes=1)["fetched_at"]) == _MAX
    assert rec.saves == []
    # 8 days reads as 8 -> not servable -> not protected.
    rec = _load(monkeypatch, 1, _row(4, _MAX + 1))
    assert len(rec.saves) == 1


def test_guard_age_comes_from_bundle_loader_cache_age_in_days(monkeypatch):
    # Patch the shared age function: the guard must follow it, proving it does not
    # compute its own age.
    monkeypatch.setattr(bundle_loader, "_cache_age_in_days", lambda _ts: _MAX + 50)
    rec = _load(monkeypatch, 1, _row(4, 0))
    assert len(rec.saves) == 1
    monkeypatch.setattr(bundle_loader, "_cache_age_in_days", lambda _ts: 0)
    rec = _load(monkeypatch, 1, _row(4, 400))
    assert rec.saves == []

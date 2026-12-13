"""R7 C9 (ScannerHydrateFailSilent): `db.load_scanner_cache_result` keeps the
read's outcome so a failed read is not mistaken for "no saved scan"."""
import pandas as pd

from stock_analyzer import db


class _Resp:
    def __init__(self, data):
        self.data = data


class _Builder:
    def __init__(self, rows, boom):
        self._rows, self._boom = rows, boom

    def _self(self, *a, **k):
        return self

    select = eq = limit = _self

    def execute(self):
        if self._boom:
            raise RuntimeError("network")
        return _Resp(self._rows)


class _Client:
    def __init__(self, rows, boom=False):
        self._rows, self._boom = rows, boom

    def table(self, name):
        assert name == "scanner_cache"
        return _Builder(self._rows, self._boom)


def _install(monkeypatch, rows, boom=False, has=True):
    monkeypatch.setattr(db, "has_db", lambda: has)
    monkeypatch.setattr(db, "_client", lambda: _Client(rows, boom))


def _row(df=None, **over):
    if df is None:
        df = pd.DataFrame({"Ticker": ["AAA", "BBB"], "Score": [1.5, 2.5]})
    row = {"results_json": df.to_json(orient="split"), "scan_date": "2026-12-11",
           "source": "cron", "scanned_at": "2026-12-11T15:00:00+00:00"}
    row.update(over)
    return row


def test_ok_returns_payload(monkeypatch):
    _install(monkeypatch, [_row()])
    status, payload = db.load_scanner_cache_result()
    assert status == "ok"
    assert list(payload["df"]["Ticker"]) == ["AAA", "BBB"]
    assert payload["scan_date"] == "2026-12-11"
    assert payload["source"] == "cron"
    assert payload["scanned_at"] == "2026-12-11T15:00:00+00:00"
    assert set(payload) == {"df", "scan_date", "source", "scanned_at"}


def test_no_db_is_none_not_failed(monkeypatch):
    _install(monkeypatch, [_row()], has=False)
    assert db.load_scanner_cache_result() == ("none", None)


def test_no_row_is_none(monkeypatch):
    _install(monkeypatch, [])
    assert db.load_scanner_cache_result() == ("none", None)


def test_empty_results_json_is_none(monkeypatch):
    _install(monkeypatch, [_row(results_json="")])
    assert db.load_scanner_cache_result() == ("none", None)
    _install(monkeypatch, [_row(results_json=None)])
    assert db.load_scanner_cache_result() == ("none", None)


def test_empty_frame_is_none(monkeypatch):
    empty = pd.DataFrame({"Ticker": [], "Score": []})
    _install(monkeypatch, [_row(df=empty)])
    assert db.load_scanner_cache_result() == ("none", None)


def test_network_exception_is_failed(monkeypatch):
    _install(monkeypatch, [], boom=True)
    assert db.load_scanner_cache_result() == ("failed", None)


def test_parse_exception_is_failed(monkeypatch):
    _install(monkeypatch, [_row(results_json="{not json")])
    assert db.load_scanner_cache_result() == ("failed", None)


def test_client_construction_failure_is_failed(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: True)

    def _boom():
        raise RuntimeError("no client")
    monkeypatch.setattr(db, "_client", _boom)
    assert db.load_scanner_cache_result() == ("failed", None)


def test_load_scanner_cache_unchanged_for_other_callers(monkeypatch):
    _install(monkeypatch, [_row()])
    out = db.load_scanner_cache()
    assert isinstance(out, dict) and list(out["df"]["Ticker"]) == ["AAA", "BBB"]
    _install(monkeypatch, [])
    assert db.load_scanner_cache() is None
    _install(monkeypatch, [], boom=True)
    assert db.load_scanner_cache() is None
    _install(monkeypatch, [_row()], has=False)
    assert db.load_scanner_cache() is None

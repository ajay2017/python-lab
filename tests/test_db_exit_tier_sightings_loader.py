"""Batch 1b C2a: `db.load_exit_tier_sightings_or_none(start, end)` and the new
`weekly_debriefs.decision_sections_version` column.

The loader pages through `_read_all_pages` (rows are many per day: one per held name per
build), filters on `session_date` between the two dates, and keeps the offline-sentinel
contract: None on no DB / an exception / a missing table; an EMPTY frame on zero rows.
"""
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import db

pytestmark = pytest.mark.fast

N = 2500


class _Resp:
    def __init__(self, data):
        self.data = data


class _Builder:
    def __init__(self, rows, log, fail=None):
        self._rows, self._log, self._fail = rows, log, fail
        self._range = None

    def select(self, *a, **k):
        self._log["select"] = a
        return self

    def gte(self, col, val):
        self._log.setdefault("filters", []).append(("gte", col, val))
        return self

    def lte(self, col, val):
        self._log.setdefault("filters", []).append(("lte", col, val))
        return self

    def order(self, col, desc=False):
        self._log["order"] = (col, bool(desc))
        return self

    def range(self, a, b):
        self._range = (a, b)
        self._log.setdefault("ranges", []).append((a, b))
        return self

    def execute(self):
        if self._fail is not None:
            raise self._fail
        if self._range is None:
            return _Resp(self._rows[:1000])      # an unpaged read would stop here
        a, b = self._range
        return _Resp(self._rows[a: b + 1])


class _Client:
    def __init__(self, rows, fail=None):
        self.rows, self.fail = rows, fail
        self.log: dict = {}
        self.tables: list = []

    def table(self, name):
        self.tables.append(name)
        return _Builder(self.rows, self.log, self.fail)


def _rows(n):
    return [{"id": i, "seen_at": "2026-12-24T14:45:00+00:00", "session_date": "2026-12-24",
             "ticker": f"T{i:05d}", "source": "cron_scan", "assessed": True, "tier": None,
             "risk_off": False, "price_session": "2026-12-24"} for i in range(n)]


def _install(monkeypatch, client):
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_client", lambda: client)


def test_none_when_there_is_no_db(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: False)
    assert db.load_exit_tier_sightings_or_none(date(2026, 12, 21), date(2026, 12, 27)) is None


def test_none_on_an_exception(monkeypatch):
    _install(monkeypatch, _Client([], fail=RuntimeError("network down")))
    assert db.load_exit_tier_sightings_or_none(date(2026, 12, 21), date(2026, 12, 27)) is None


def test_none_on_a_missing_table_without_recording_a_supabase_error(monkeypatch):
    errs = []
    monkeypatch.setattr(db, "_record_db_error", lambda m: errs.append(m))
    _install(monkeypatch, _Client([], fail=RuntimeError(
        'relation "public.exit_tier_sightings" does not exist')))
    assert db.load_exit_tier_sightings_or_none(date(2026, 12, 21), date(2026, 12, 27)) is None
    assert errs == []


def test_a_real_error_is_recorded(monkeypatch):
    errs = []
    monkeypatch.setattr(db, "_record_db_error", lambda m: errs.append(m))
    _install(monkeypatch, _Client([], fail=RuntimeError("JWT expired")))
    assert db.load_exit_tier_sightings_or_none(date(2026, 12, 21), date(2026, 12, 27)) is None
    assert errs and "exit_tier_sightings" in errs[0]


def test_an_empty_frame_with_the_table_columns_for_zero_rows(monkeypatch):
    _install(monkeypatch, _Client([]))
    got = db.load_exit_tier_sightings_or_none(date(2026, 12, 21), date(2026, 12, 27))
    assert isinstance(got, pd.DataFrame) and got.empty
    assert {"seen_at", "session_date", "price_session", "source", "ticker", "assessed",
            "tier", "risk_off"} <= set(got.columns)


def test_reads_every_page_ordered_by_the_unique_id(monkeypatch):
    c = _Client(_rows(N))
    _install(monkeypatch, c)
    got = db.load_exit_tier_sightings_or_none(date(2026, 12, 21), date(2026, 12, 27))
    assert len(got) == N and got["id"].tolist() == list(range(N))
    assert c.log["ranges"][0] == (0, 999) and len(c.log["ranges"]) == 4
    assert c.log["order"] == ("id", False)
    assert set(c.tables) == {"exit_tier_sightings"}


def test_filters_on_session_date_between_start_and_end_inclusive(monkeypatch):
    c = _Client(_rows(3))
    _install(monkeypatch, c)
    db.load_exit_tier_sightings_or_none(date(2026, 12, 21), date(2026, 12, 27))
    assert ("gte", "session_date", "2026-12-21") in c.log["filters"]
    assert ("lte", "session_date", "2026-12-27") in c.log["filters"]


def test_weekly_debrief_cols_carry_the_decision_sections_version():
    assert "decision_sections_version" in db._WEEKLY_DEBRIEF_COLS


def test_the_ddl_file_adds_the_nullable_integer_column():
    sql = (Path(__file__).resolve().parent.parent / "docs" / "sql"
           / "weekly-debriefs-decision-sections-version.sql").read_text(encoding="utf-8")
    assert ("ALTER TABLE public.weekly_debriefs ADD COLUMN IF NOT EXISTS "
            "decision_sections_version INTEGER;") in sql
    assert "DISABLE ROW LEVEL SECURITY" not in sql.upper()

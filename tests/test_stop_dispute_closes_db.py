"""DisputeGraceRepeats (S2b day 2, owner A' 2026-12-30): the `stop_dispute_closes` writer and the ONE
shared day-2 reader in `db`, the DDL (db.py docstring + docs/sql file) and the writer-set constant.

The writer records a prior-close straddle insert-if-absent; the reader answers "which held names
had a prior_close row for (close_session, seen_session) from a counted writer".  Neither raises.
"""
import ast
import json
import math
import re
from pathlib import Path

import pytest

from stock_analyzer import constants, db

pytestmark = pytest.mark.fast

_ROOT = Path(__file__).resolve().parents[1]
_DB_PY = _ROOT / "stock_analyzer" / "db.py"
_SQL = _ROOT / "docs" / "sql" / "stop-dispute-closes.sql"


class _Result:
    def __init__(self, data=None):
        self.data = data if data is not None else []


class _Builder:
    def __init__(self, client, name):
        self._c, self._name = client, name
        self.calls = []

    def upsert(self, payload, **kw):
        if self._c.upsert_raises is not None:
            exc = self._c.upsert_raises
            if isinstance(exc, TypeError) and "ignore_duplicates" not in kw:
                pass                       # the compat retry (no kwarg) succeeds
            else:
                self._c.upsert_calls.append((self._name, payload, kw))
                raise exc
        self._c.upsert_calls.append((self._name, payload, kw))
        return self

    def select(self, *a, **k):
        self.calls.append(("select", a))
        return self

    def in_(self, col, vals):
        self.calls.append(("in_", col, list(vals)))
        return self

    def eq(self, col, val):
        self.calls.append(("eq", col, val))
        return self

    def insert(self, *a, **k):          # pragma: no cover - must never be called
        self._c.insert_calls.append(a)
        return self

    def delete(self, *a, **k):          # pragma: no cover
        self._c.delete_calls.append(a)
        return self

    def update(self, *a, **k):          # pragma: no cover
        self._c.update_calls.append(a)
        return self

    def execute(self):
        if self._c.read_raises is not None and any(c[0] == "select" for c in self.calls):
            raise self._c.read_raises
        self._c.reads.append(list(self.calls))
        return _Result(self._c.read_data)


class _Client:
    def __init__(self):
        self.upsert_calls, self.insert_calls = [], []
        self.delete_calls, self.update_calls = [], []
        self.reads, self.tables = [], []
        self.upsert_raises = None
        self.read_raises = None
        self.read_data = []

    def table(self, name):
        self.tables.append(name)
        return _Builder(self, name)


@pytest.fixture
def client(monkeypatch):
    c = _Client()
    monkeypatch.setattr(db, "_client", lambda: c)
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    return c


def _row(**kw):
    r = {"ticker": "msft", "close_session": "2026-12-08", "seen_session": "2026-12-09",
         "kind": "prior_close", "stop": 99.5, "primary_close": 100.4, "history_close": 99.2,
         "primary_label": "Finnhub", "validator_label": "Yahoo Finance",
         "measured_at": "2026-12-09T10:00:00-05:00"}
    r.update(kw)
    return r


# ═════════ the writer ═════════════════════════════════════════════════════════════════
def test_read_only_viewer_writes_nothing_and_says_so(client, monkeypatch):
    monkeypatch.setattr(db, "is_readonly", lambda: True)
    assert db.save_stop_dispute_closes([_row()]) == {
        "attempted": 0, "saved": 0, "error": "read-only"}
    assert client.tables == [] and client.upsert_calls == []


def test_no_database_is_an_error_never_a_clean_none(client, monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: False)
    r = db.save_stop_dispute_closes([_row()])
    assert r == {"attempted": 0, "saved": 0, "error": "no database"}
    assert client.tables == []


def test_empty_rows_is_a_no_attempt(client):
    r = db.save_stop_dispute_closes([])
    assert r["attempted"] == 0 and r["saved"] == 0
    assert client.upsert_calls == []


def test_payload_is_coerced_and_carries_the_app_writer(client):
    r = db.save_stop_dispute_closes([_row(
        stop=float("nan"), primary_close=True, history_close=-3.0,
        primary_label="x" * 80, kind="anything")])
    assert r == {"attempted": 1, "saved": 1, "error": None}
    name, payload, _kw = client.upsert_calls[-1]
    assert name == "stop_dispute_closes"
    row = payload[0]
    assert row["ticker"] == "MSFT"
    assert row["close_session"] == "2026-12-08" and row["seen_session"] == "2026-12-09"
    assert row["kind"] == "prior_close" and row["writer"] == "app"
    assert row["stop"] is None and row["primary_close"] is None and row["history_close"] is None
    assert row["primary_label"] == "x" * 40
    assert row["validator_label"] == "Yahoo Finance"
    json.dumps(payload, allow_nan=False)
    for v in row.values():
        assert not (isinstance(v, float) and not math.isfinite(v))


def test_measured_at_keeps_its_time_and_offset(client):
    """DGR review round 1 (blocking): S2b passes the stamp as an ISO str; it must keep its time and
    offset (a bare date lands as midnight UTC, the evening before, in a never-updated table)."""
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    db.save_stop_dispute_closes([_row()])
    got = client.upsert_calls[-1][1][0]["measured_at"]
    assert datetime.fromisoformat(got).astimezone(timezone.utc) == datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)
    aware = datetime(2026, 12, 9, 10, 0, tzinfo=ZoneInfo("America/New_York"))
    for given, want in ((aware, aware.isoformat()), ("garbage", None), ("2026-12-09", None),
                        (datetime(2026, 12, 9, 10, 0), None), (None, None), (12345, None)):
        db.save_stop_dispute_closes([_row(measured_at=given)])
        assert client.upsert_calls[-1][1][0]["measured_at"] == want, given


def test_date_objects_and_positive_numbers_pass_through(client):
    from datetime import date
    db.save_stop_dispute_closes([_row(close_session=date(2026, 12, 8),
                                      seen_session=date(2026, 12, 9), stop=99.5)])
    row = client.upsert_calls[-1][1][0]
    assert row["close_session"] == "2026-12-08" and row["seen_session"] == "2026-12-09"
    assert row["stop"] == 99.5


def test_rows_missing_a_key_field_are_dropped(client):
    r = db.save_stop_dispute_closes([
        _row(ticker=""), _row(close_session=None), _row(seen_session=None), _row(ticker="ok")])
    assert r["attempted"] == 1
    assert [x["ticker"] for x in client.upsert_calls[-1][1]] == ["OK"]


def test_non_trading_dates_are_dropped_not_written(client):
    # 2026-12-05 is a Saturday: a close_session on a weekend is never a record
    r = db.save_stop_dispute_closes([_row(close_session="2026-12-05", seen_session="2026-12-07"),
                                     _row(ticker="ok")])
    assert r["attempted"] == 1
    r2 = db.save_stop_dispute_closes([_row(seen_session="2026-12-12")])    # a Saturday
    assert r2["attempted"] == 0 and r2["saved"] == 0


def test_upsert_is_insert_if_absent_on_the_writer_key(client):
    db.save_stop_dispute_closes([_row()])
    _name, _payload, kw = client.upsert_calls[-1]
    assert kw.get("on_conflict") == "ticker,close_session,writer"
    assert kw.get("ignore_duplicates") is True
    assert client.insert_calls == [] and client.delete_calls == [] and client.update_calls == []


def test_an_ignored_duplicate_still_counts_as_saved(client):
    # a re-upsert from a new browser session returns data=[]; saved is len(payload), not len(data)
    r = db.save_stop_dispute_closes([_row(), _row(ticker="aapl")])
    assert r == {"attempted": 2, "saved": 2, "error": None}


def test_type_error_retries_without_ignore_duplicates_and_never_inserts(client):
    client.upsert_raises = TypeError("unexpected keyword ignore_duplicates")
    r = db.save_stop_dispute_closes([_row()])
    assert r["attempted"] == 1 and r["saved"] == 1
    assert r["error"].startswith("compat:")
    assert len(client.upsert_calls) == 2
    assert "ignore_duplicates" not in client.upsert_calls[1][2]
    assert client.upsert_calls[1][2]["on_conflict"] == "ticker,close_session,writer"
    assert client.insert_calls == []


def test_any_other_failure_is_recorded_and_returned(client, monkeypatch):
    seen = []
    monkeypatch.setattr(db, "_record_db_error", lambda m: seen.append(m))
    client.upsert_raises = RuntimeError("relation stop_dispute_closes does not exist")
    r = db.save_stop_dispute_closes([_row()])
    assert r["attempted"] == 1 and r["saved"] == 0
    assert "does not exist" in r["error"]
    assert seen and seen[0].startswith("stop_dispute_closes_upsert")
    assert client.insert_calls == []


def test_the_compat_retry_failing_is_an_error(client, monkeypatch):
    seen = []
    monkeypatch.setattr(db, "_record_db_error", lambda m: seen.append(m))

    class _B(_Builder):
        def upsert(self, payload, **kw):
            raise TypeError("x") if "ignore_duplicates" in kw else RuntimeError("boom")

    monkeypatch.setattr(client, "table", lambda n: _B(client, n))
    r = db.save_stop_dispute_closes([_row()])
    assert r["saved"] == 0 and r["error"] and not r["error"].startswith("compat:")
    assert seen


# ═════════ the shared day-2 reader ════════════════════════════════════════════════════
def test_reader_filters_ticker_both_sessions_kind_and_the_counted_writers(client):
    client.read_data = [{"ticker": "msft"}, {"ticker": "AAPL"}, {"ticker": None}, {"x": 1}]
    got = db.load_stop_dispute_prior_or_none(["msft", "aapl"], "2026-12-07", "2026-12-08")
    assert got == frozenset({"MSFT", "AAPL"})
    calls = client.reads[-1]
    assert ("in_", "ticker", ["MSFT", "AAPL"]) in calls
    assert ("eq", "close_session", "2026-12-07") in calls
    assert ("eq", "seen_session", "2026-12-08") in calls
    assert ("eq", "kind", "prior_close") in calls
    assert ("in_", "writer", list(constants.STOP_DISPUTE_DAY2_WRITERS)) in calls
    assert client.tables == ["stop_dispute_closes"]


def test_reader_empty_list_is_an_empty_set_without_a_call(client):
    assert db.load_stop_dispute_prior_or_none([], "2026-12-07", "2026-12-08") == frozenset()
    assert client.tables == []


def test_reader_no_rows_is_an_empty_frozenset_not_none(client):
    client.read_data = []
    assert db.load_stop_dispute_prior_or_none(["MSFT"], "2026-12-07", "2026-12-08") == frozenset()


def test_reader_failure_and_no_db_are_none_and_never_raise(client, monkeypatch):
    client.read_raises = RuntimeError("relation does not exist")
    assert db.load_stop_dispute_prior_or_none(["MSFT"], "2026-12-07", "2026-12-08") is None
    monkeypatch.setattr(db, "has_db", lambda: False)
    assert db.load_stop_dispute_prior_or_none(["MSFT"], "2026-12-07", "2026-12-08") is None


def test_reader_is_allowed_for_the_read_only_viewer(client, monkeypatch):
    monkeypatch.setattr(db, "is_readonly", lambda: True)
    client.read_data = [{"ticker": "MSFT"}]
    assert db.load_stop_dispute_prior_or_none(["MSFT"], "2026-12-07", "2026-12-08") == frozenset(
        {"MSFT"})


# ═════════ the writer-set constant (A6 / A6 r3) ═══════════════════════════════════════
def test_day2_writers_constant_is_a_subset_of_the_ddl_check_and_has_app():
    w = constants.STOP_DISPUTE_DAY2_WRITERS
    assert isinstance(w, tuple) and w
    assert set(w) <= {"app", "cron"}
    assert "app" in w


def _fn(tree, name):
    return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)


def test_the_reader_uses_the_constant_not_a_literal_tuple():
    tree = ast.parse(_DB_PY.read_text(encoding="utf-8"))
    fn = _fn(tree, "load_stop_dispute_prior_or_none")
    names = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
    assert "STOP_DISPUTE_DAY2_WRITERS" in names
    # no literal "app" / "cron" writer value inside the reader
    consts = {n.value for n in ast.walk(fn) if isinstance(n, ast.Constant)
              and isinstance(n.value, str)}
    assert "app" not in consts and "cron" not in consts
    for n in ast.walk(fn):
        assert not isinstance(n, (ast.Tuple, ast.List)) or not any(
            isinstance(e, ast.Constant) and e.value in ("app", "cron") for e in n.elts)


# ═════════ the table is append-only from the app ══════════════════════════════════════
def test_db_py_has_no_delete_or_update_on_the_table():
    src = _DB_PY.read_text(encoding="utf-8")
    tree = ast.parse(src)
    bad = []
    for n in ast.walk(tree):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr in ("delete", "update", "insert")):
            seg = ast.get_source_segment(src, n) or ""
            if "stop_dispute_closes" in seg:
                bad.append(seg[:80])
    assert bad == []
    for name in (n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
        assert not re.match(r"(delete|update|clear|purge)_stop_dispute", name)


# ═════════ the DDL (docstring and file match) ═════════════════════════════════════════
def _create_block(text):
    m = re.search(r"CREATE TABLE IF NOT EXISTS public\.stop_dispute_closes \(.*?\n\s*\);", text,
                  re.S | re.I)
    assert m, "no CREATE TABLE block"
    return [re.sub(r"\s+", " ", ln.strip()) for ln in m.group(0).splitlines() if ln.strip()]


def test_the_ddl_file_and_the_db_docstring_carry_the_same_table():
    sql = _SQL.read_text(encoding="utf-8")
    doc = _DB_PY.read_text(encoding="utf-8")
    assert _create_block(sql) == _create_block(doc)
    for text in (sql, doc):
        low = re.sub(r"\s+", " ", text.lower())
        assert "primary key (ticker, close_session, writer)" in low
        assert "alter table public.stop_dispute_closes enable row level security" in low
        assert "for all to service_role" in low
        assert "stop_dispute_closes_kind" in low and "stop_dispute_closes_writer" in low
        assert "stop_dispute_closes_order" in low
        assert "writer text not null default 'app'" in low
        assert "check (writer in ('app', 'cron'))" in low


def test_the_ddl_file_has_the_verify_query_and_never_disables_rls():
    sql = _SQL.read_text(encoding="utf-8")
    assert "relrowsecurity" in sql and "pg_policies" in sql
    assert "disable row level security" not in sql.lower()

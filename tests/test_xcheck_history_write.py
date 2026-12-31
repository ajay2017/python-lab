"""ESDP O4 F10 / Q2a (c:/tmp/planner_1230/esdp_o4_v11.md §3.1): the daily price cross-check history
row now carries each source's prior close and the measurement time, and the write is phase-aware.

Three layers, each pinned here:

* ``xcheck_history_write.write_mode`` (pure): "overwrite" for an in-session stamp on the row's own ET
  day, "insert_if_absent" for any other same-day stamp or one that can't be dated, "skip" for a stamp
  whose ET date is not the row's day.  Stamps are built in UTC or with ``ET.localize``, NEVER
  ``tzinfo=ET`` (pytz would give LMT -4:56, so a "09:30" test would really test 09:34).
* ``db.save_price_xcheck_history_batch``: the three new columns (CHANGE 2 coercion), the
  ``insert_only`` mode (``ignore_duplicates=True``), the TypeError compat rule (the builder call only),
  and the CHANGE 1 strip-and-retry on an error naming a new column.
* app.py wiring (AST): the mode comes from ``write_mode`` called with ``_xc_today_str``, and the save
  and the ``_price_xcheck_logged_date`` assignment both sit inside the same non-skip branch.
"""
from __future__ import annotations

import ast
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from stock_analyzer import db
from stock_analyzer.market_time import ET
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

_ROOT = Path(__file__).resolve().parent.parent
APP_PY = _ROOT / "app.py"

_NEW_COLS = ("primary_pc", "other_pc", "measured_at")


def _xhw():
    # imported lazily so a missing module fails each test, not the whole file's collection
    from stock_analyzer import xcheck_history_write
    return xcheck_history_write


def _utc(y, mo, d, h, mi, s=0):
    return datetime(y, mo, d, h, mi, s, tzinfo=timezone.utc)


def _et(y, mo, d, h, mi, s=0):
    return ET.localize(datetime(y, mo, d, h, mi, s))


# ── write_mode boundaries ─────────────────────────────────────────────────────

def test_open_boundary_after_the_march_dst_change_is_0930_edt():
    # 2027-03-15 is the Monday after the 03-14 change: 09:30 EDT = 13:30Z
    assert _xhw().write_mode(_utc(2027, 3, 15, 13, 30, 0), "2027-03-15") == "overwrite"
    assert _xhw().write_mode(_utc(2027, 3, 15, 13, 29, 59), "2027-03-15") == "insert_if_absent"


def test_open_boundary_before_the_march_dst_change_is_0930_est():
    # 2027-03-12 (Friday) 09:30 EST = 14:30Z
    assert _xhw().write_mode(_utc(2027, 3, 12, 14, 30, 0), "2027-03-12") == "overwrite"
    assert _xhw().write_mode(_utc(2027, 3, 12, 14, 29, 59), "2027-03-12") == "insert_if_absent"


def test_the_close_and_the_early_close_are_not_in_session():
    assert _xhw().write_mode(_et(2027, 3, 15, 16, 0), "2027-03-15") == "insert_if_absent"
    assert _xhw().write_mode(_et(2027, 3, 15, 15, 59, 59), "2027-03-15") == "overwrite"
    # 2026-12-24 closes at 13:00 ET
    assert _xhw().write_mode(_et(2026, 12, 24, 13, 0), "2026-12-24") == "insert_if_absent"
    assert _xhw().write_mode(_et(2026, 12, 24, 12, 59, 59), "2026-12-24") == "overwrite"


def test_a_weekend_or_holiday_stamp_on_its_own_date_is_insert_if_absent():
    assert _xhw().write_mode(_et(2027, 3, 13, 11, 0), "2027-03-13") == "insert_if_absent"   # Saturday
    assert _xhw().write_mode(_et(2026, 12, 25, 11, 0), "2026-12-25") == "insert_if_absent"  # Christmas


def test_after_close_and_pre_open_on_the_same_date_are_insert_if_absent():
    assert _xhw().write_mode(_et(2026, 12, 29, 19, 0), "2026-12-29") == "insert_if_absent"
    assert _xhw().write_mode(_et(2026, 12, 29, 8, 0), "2026-12-29") == "insert_if_absent"


@pytest.mark.parametrize("stamp", [datetime(2026, 12, 29, 10, 0), "2026-12-29T10:00:00-05:00", None, 5])
def test_an_undatable_stamp_is_insert_if_absent(stamp):
    assert _xhw().write_mode(stamp, "2026-12-29") == "insert_if_absent"


# ── skip: the stamp's ET date is not the row's day ────────────────────────────

def test_a_stamp_from_the_previous_evening_is_skipped_for_a_str_and_a_date():
    stamp = _utc(2026, 12, 29, 4, 58)          # 23:58 EST on 2026-12-28
    assert stamp.astimezone(ET).date() == date(2026, 12, 28)
    assert _xhw().write_mode(stamp, "2026-12-29") == "skip"
    assert _xhw().write_mode(stamp, date(2026, 12, 29)) == "skip"


def test_a_datetime_check_date_is_reduced_to_its_date():
    stamp = _utc(2026, 12, 29, 4, 58)
    assert _xhw().write_mode(stamp, datetime(2026, 12, 29, 9, 0)) == "skip"
    assert _xhw().write_mode(_utc(2026, 12, 29, 15, 0), datetime(2026, 12, 29, 9, 0)) == "overwrite"


def test_a_stamp_just_after_midnight_on_the_trading_day_is_pre_open_not_skip():
    stamp = _utc(2026, 12, 29, 5, 2)           # 00:02 EST on 2026-12-29
    assert stamp.astimezone(ET).date() == date(2026, 12, 29)
    assert _xhw().write_mode(stamp, "2026-12-29") == "insert_if_absent"
    assert _xhw().write_mode(stamp, date(2026, 12, 29)) == "insert_if_absent"


def test_an_in_session_stamp_with_the_apps_str_check_date_is_never_skipped():
    assert _xhw().write_mode(_utc(2026, 12, 29, 15, 0), "2026-12-29") == "overwrite"   # 10:00 EST


@pytest.mark.parametrize("bad", ["garbage", "", None, 5, 2026.5, "2026-13-45"])
def test_an_unparseable_check_date_is_insert_if_absent_never_skip(bad):
    assert _xhw().write_mode(_utc(2026, 12, 29, 15, 0), bad) == "insert_if_absent"
    assert _xhw().write_mode(_utc(2026, 12, 29, 4, 58), bad) == "insert_if_absent"


def test_the_mode_names_are_the_modules_constants():
    m = _xhw()
    assert (m.OVERWRITE, m.INSERT_IF_ABSENT, m.SKIP) == ("overwrite", "insert_if_absent", "skip")


def test_the_module_is_a_gate_file_and_cites_its_spec():
    sys.path.insert(0, str(_ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/xcheck_history_write.py" in p._GATE_FILES
    assert "ESDP O4 F10/Q2a" in (_xhw().__doc__ or "")


# ── db.save_price_xcheck_history_batch ───────────────────────────────────────

class _FakeTable:
    def __init__(self, owner):
        self.o = owner

    def upsert(self, rows, **kw):
        self.o.upserts.append((rows, kw))
        if self.o.builder_exc is not None:
            raise self.o.builder_exc
        return self

    def execute(self):
        self.o.executes += 1
        if self.o.exec_excs:
            exc = self.o.exec_excs.pop(0)
            if exc is not None:
                raise exc
        return self


class _FakeClient:
    def __init__(self, exec_excs=None, builder_exc=None):
        self.exec_excs = list(exec_excs or [])
        self.builder_exc = builder_exc
        self.upserts: list = []
        self.executes = 0
        self.tables: list = []

    def table(self, name):
        self.tables.append(name)
        return _FakeTable(self)


_NEWCOL_ERR = ("{'code': 'PGRST204', 'message': \"Could not find the 'measured_at' column of "
               "'price_xcheck_history' in the schema cache\"}")


@pytest.fixture
def env(monkeypatch):
    """A has_db() True, a fresh once-per-process state, and every recorded db error captured."""
    recorded: list = []
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_record_db_error", lambda msg: recorded.append(msg))
    monkeypatch.setattr(db, "_xcheck_newcols_recorded", False, raising=False)
    monkeypatch.setattr(db, "_xcheck_insert_only_compat_recorded", False, raising=False)

    def _install(client):
        monkeypatch.setattr(db, "_client", lambda: client)
        return client
    _install.recorded = recorded
    return _install


def _row(**extra):
    r = {"ticker": "AAA", "check_date": "2026-12-29", "primary_source": "finnhub",
         "validator_source": "yahoo_finance", "prev_gap_pct": 0.1, "live_gap_pct": 0.2, "ok": True}
    r.update(extra)
    return r


def test_the_prior_closes_and_the_stamp_are_carried_and_json_safe(env):
    c = env(_FakeClient())
    stamp = _et(2026, 12, 29, 10, 0)
    db.save_price_xcheck_history_batch(
        [_row(primary_pc=100.0, other_pc=99.9, measured_at=stamp)])
    rows, kw = c.upserts[0]
    assert c.tables == ["price_xcheck_history"]
    assert rows[0]["primary_pc"] == 100.0 and rows[0]["other_pc"] == 99.9
    assert rows[0]["measured_at"] == stamp.isoformat()
    json.dumps(rows)                              # no datetime left in the payload, no default=
    assert kw["on_conflict"] == "ticker,check_date"


def test_a_naive_datetime_stamp_is_stored_as_none(env):
    c = env(_FakeClient())
    db.save_price_xcheck_history_batch([_row(measured_at=datetime(2026, 12, 29, 10, 0))])
    assert c.upserts[0][0][0]["measured_at"] is None


@pytest.mark.parametrize("bad", ["not a date", "2026-12-29T10:00:00", "", 5, None, ["x"]])
def test_a_malformed_or_naive_str_stamp_is_stored_as_none(env, bad):
    c = env(_FakeClient())
    db.save_price_xcheck_history_batch([_row(measured_at=bad)])
    assert c.upserts[0][0][0]["measured_at"] is None


def test_an_aware_str_stamp_passes(env):
    c = env(_FakeClient())
    s = "2026-12-29T10:00:00-05:00"
    db.save_price_xcheck_history_batch([_row(measured_at=s)])
    assert c.upserts[0][0][0]["measured_at"] == s


def test_a_legacy_row_without_the_new_keys_is_sent_as_is(env):
    c = env(_FakeClient())
    db.save_price_xcheck_history_batch([_row()])
    assert not (set(c.upserts[0][0][0]) & set(_NEW_COLS))


def test_an_empty_batch_or_no_db_writes_nothing(env, monkeypatch):
    c = env(_FakeClient())
    db.save_price_xcheck_history_batch([])
    monkeypatch.setattr(db, "has_db", lambda: False)
    db.save_price_xcheck_history_batch([_row()])
    assert c.upserts == []


def test_ignore_duplicates_is_set_exactly_when_insert_only(env):
    c = env(_FakeClient())
    db.save_price_xcheck_history_batch([_row()])
    db.save_price_xcheck_history_batch([_row()], insert_only=False)
    db.save_price_xcheck_history_batch([_row()], insert_only=True)
    plain1, plain2, only = (kw for _rows, kw in c.upserts)
    assert "ignore_duplicates" not in plain1 and "ignore_duplicates" not in plain2
    assert only["ignore_duplicates"] is True and only["on_conflict"] == "ticker,check_date"


def test_a_column_named_error_strips_the_new_columns_once_and_retries(env):
    c = env(_FakeClient(exec_excs=[Exception(_NEWCOL_ERR), None]))
    db.save_price_xcheck_history_batch(
        [_row(primary_pc=100.0, other_pc=99.9, measured_at=_et(2026, 12, 29, 10, 0))])
    assert len(c.upserts) == 2 and c.executes == 2
    first, second = c.upserts[0][0][0], c.upserts[1][0][0]
    assert set(_NEW_COLS) <= set(first)
    assert not (set(second) & set(_NEW_COLS))
    assert second["ticker"] == "AAA" and second["ok"] is True
    assert env.recorded == ["price_xcheck_history_newcols"]


def test_the_newcols_record_is_once_per_process(env):
    c = env(_FakeClient(exec_excs=[Exception(_NEWCOL_ERR), None, Exception(_NEWCOL_ERR), None]))
    for _ in range(2):
        db.save_price_xcheck_history_batch([_row(measured_at=_et(2026, 12, 29, 10, 0))])
    assert len(c.upserts) == 4                    # both calls still strip and retry
    assert env.recorded == ["price_xcheck_history_newcols"]


def test_a_generic_error_does_not_strip_or_retry(env):
    c = env(_FakeClient(exec_excs=[Exception("connection reset")]))
    db.save_price_xcheck_history_batch([_row(measured_at=_et(2026, 12, 29, 10, 0))])
    assert len(c.upserts) == 1 and c.executes == 1
    assert env.recorded == []


def test_a_missing_column_error_naming_another_column_does_not_strip(env):
    c = env(_FakeClient(exec_excs=[Exception(
        "{'code': 'PGRST204', 'message': \"Could not find the 'zzz' column of 'price_xcheck_history'\"}")]))
    db.save_price_xcheck_history_batch([_row(measured_at=_et(2026, 12, 29, 10, 0))])
    assert len(c.upserts) == 1
    assert env.recorded == []


def test_no_retry_on_success(env):
    c = env(_FakeClient())
    db.save_price_xcheck_history_batch([_row(measured_at=_et(2026, 12, 29, 10, 0))])
    assert len(c.upserts) == 1 and c.executes == 1
    assert env.recorded == []


def test_the_strip_and_retry_keeps_insert_only(env):
    c = env(_FakeClient(exec_excs=[Exception(_NEWCOL_ERR), None]))
    db.save_price_xcheck_history_batch([_row(measured_at=_et(2026, 12, 29, 19, 0))], insert_only=True)
    assert len(c.upserts) == 2
    assert all(kw.get("ignore_duplicates") is True for _r, kw in c.upserts)


def test_a_builder_typeerror_writes_nothing_and_records_compat_once(env):
    c = env(_FakeClient(builder_exc=TypeError("upsert() got an unexpected keyword 'ignore_duplicates'")))
    db.save_price_xcheck_history_batch([_row()], insert_only=True)
    db.save_price_xcheck_history_batch([_row()], insert_only=True)
    assert c.executes == 0                         # nothing written
    assert all(kw.get("ignore_duplicates") is True for _r, kw in c.upserts)   # no plain-upsert fallback
    assert len(env.recorded) == 1
    assert env.recorded[0].startswith("price_xcheck_history_insert_only_compat: ")
    assert "unexpected keyword" in env.recorded[0]


def test_an_execute_typeerror_is_swallowed_with_no_compat_record_strip_or_retry(env):
    c = env(_FakeClient(exec_excs=[TypeError("boom from execute")]))
    db.save_price_xcheck_history_batch([_row(measured_at=_et(2026, 12, 29, 10, 0))], insert_only=True)
    assert len(c.upserts) == 1 and c.executes == 1
    assert env.recorded == []


def test_a_legacy_row_without_the_new_columns_still_loads(monkeypatch):
    legacy = {"ticker": "AAA", "check_date": "2026-12-28", "ok": True, "prev_gap_pct": 0.1}

    class _Chain:
        def __getattr__(self, _name):
            return lambda *a, **k: self

        def execute(self):
            class _R:
                data = [legacy]
            return _R()

    class _C:
        def table(self, _n):
            return _Chain()

    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_client", lambda: _C())
    out = db.load_price_xcheck_history("AAA", "2026-12-29")
    assert out == legacy
    assert out.get("measured_at") is None and out.get("primary_pc") is None


# ── app.py wiring (AST) ──────────────────────────────────────────────────────

def _app_calls(attr):
    return [n for n in ast.walk(shared_tree(APP_PY))
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == attr]


def _enclosing_ifs(tree, target):
    """Every ast.If whose body contains `target` (outermost first)."""
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.If) and any(target is d for s in n.body for d in ast.walk(s)):
            out.append(n)
    return out


def test_the_app_takes_the_mode_from_write_mode_called_with_the_str_date():
    calls = _app_calls("write_mode")
    assert len(calls) == 1
    c = calls[0]
    assert isinstance(c.func.value, ast.Name) and c.func.value.id == "xcheck_history_write"
    assert len(c.args) == 2 and isinstance(c.args[1], ast.Name) and c.args[1].id == "_xc_today_str"
    # the stamp is the one measurement's stamp, taken from the stamped read's `measured_at`
    assert isinstance(c.args[0], ast.Name) and c.args[0].id == "_xc_measured_at"
    stamp_src = [ast.unparse(n.value) for n in ast.walk(shared_tree(APP_PY))
                 if isinstance(n, ast.Assign) and len(n.targets) == 1
                 and isinstance(n.targets[0], ast.Name) and n.targets[0].id == "_xc_measured_at"]
    assert len(stamp_src) == 1 and "_xc_stamped.get('measured_at')" in stamp_src[0]


def test_the_save_and_the_logged_flag_sit_in_the_same_non_skip_branch():
    tree = shared_tree(APP_PY)
    saves = _app_calls("save_price_xcheck_history_batch")
    assert len(saves) == 1
    save = saves[0]
    # insert_only comes from the mode, never a literal
    kws = {k.arg: k.value for k in save.keywords}
    assert "insert_only" in kws and not isinstance(kws["insert_only"], ast.Constant)
    flag = None
    for n in ast.walk(tree):
        if (isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Subscript)
                and isinstance(n.targets[0].slice, ast.Constant)
                and n.targets[0].slice.value == "_price_xcheck_logged_date"):
            flag = n
    assert flag is not None
    save_ifs = _enclosing_ifs(tree, save)
    flag_ifs = _enclosing_ifs(tree, flag)
    # the innermost If enclosing the save is the non-skip test, and it also encloses the flag
    inner = save_ifs[-1] if save_ifs else None
    assert inner is not None and inner in flag_ifs
    test_src = ast.unparse(inner.test)
    assert "SKIP" in test_src and "!=" in test_src, test_src
    # neither sits in the else branch, and the outer day-flag If encloses both
    assert any("_price_xcheck_logged_date" in ast.unparse(i.test) for i in save_ifs)


def test_the_history_rows_carry_the_three_new_fields():
    tree = shared_tree(APP_PY)
    found = []
    for n in ast.walk(tree):
        if (isinstance(n, ast.Assign) and len(n.targets) == 1
                and isinstance(n.targets[0], ast.Name) and n.targets[0].id == "_xc_rows"
                and isinstance(n.value, ast.ListComp) and isinstance(n.value.elt, ast.Dict)):
            found.append({k.value for k in n.value.elt.keys if isinstance(k, ast.Constant)})
    assert found == [{"ticker", "check_date", "primary_source", "validator_source",
                      "prev_gap_pct", "live_gap_pct", "ok", "primary_pc", "other_pc", "measured_at"}]


def test_the_module_is_imported_beside_the_other_stock_analyzer_imports():
    assert "from stock_analyzer import xcheck_history_write" in (APP_PY.read_text(encoding="utf-8"))


def test_the_two_session_comment_now_says_one_session():
    import re
    src = APP_PY.read_text(encoding="utf-8")
    assert not re.search(r"lagged two\s+#\s+sessions behind", src)
    assert re.search(r"lagged one\s+#\s+session behind", src)


# ── F11: the table is protected, not an orphan-cache sweep target ────────────

def test_price_xcheck_history_is_protected_and_not_an_orphan_cache_table():
    from stock_analyzer import data_maintenance as dm
    assert "price_xcheck_history" in dm._PROTECTED_TABLES
    assert "price_xcheck_history" not in dm._ORPHAN_CACHE_TABLES
    assert len(dm._ORPHAN_CACHE_TABLES) == 7
    with pytest.raises(ValueError):
        dm.would_delete_from("price_xcheck_history")


# ── the DDL file ─────────────────────────────────────────────────────────────

def test_the_ddl_file_adds_the_three_columns_and_a_read_only_verify():
    sql = (_ROOT / "docs" / "sql" / "price-xcheck-history-prev-closes.sql").read_text(encoding="utf-8")
    low = sql.lower()
    for col in _NEW_COLS:
        assert f"add column if not exists {col}" in low
    assert "primary_pc  numeric" in low or "primary_pc numeric" in low
    assert "timestamptz" in low
    assert "information_schema.columns" in low

"""db.load_owner_sectors_or_none / insert_owner_sector / delete_owner_sector
(SectorSetInApp C2, docs/plans/sector-set-in-app.md sections 2 and 5).

Contracts that matter: the loader's None-vs-{} offline sentinel (None = couldn't
read, {} = read and empty); the insert is `.insert()` never an upsert, runs the
read-only check and `validate_set` BEFORE any client call, and maps a duplicate key
to "exists"; the delete is a compare-and-delete (ticker AND expected sector) whose
empty result is "changed". Fake client only: no network, no DB."""
import pytest

from stock_analyzer import db, owner_sectors

# tests/conftest.py stubs the loader to `{}` for every test; keep the real one.
_REAL_LOAD = db.load_owner_sectors_or_none

MISSING_TABLE = ("{'code': 'PGRST205', 'message': \"Could not find the table "
                 "'public.owner_sectors' in the schema cache\"}")


class _Res:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, client):
        self._c = client
        self._op = None

    def select(self, cols):
        self._op = "select"
        self._c.selects.append(cols)
        return self

    def order(self, *a, **k):
        return self

    def insert(self, payload, **kw):
        self._op = "insert"
        self._c.inserts.append(payload)
        return self

    def upsert(self, *a, **k):  # the writer must never call this
        self._c.upserts.append((a, k))
        return self

    def delete(self):
        self._op = "delete"
        self._c.deletes.append(True)
        return self

    def eq(self, col, val):
        self._c.eqs.append((col, val))
        return self

    def execute(self):
        if self._c.exc is not None:
            raise self._c.exc
        if self._op == "select":
            return _Res(self._c.select_data)
        if self._op == "insert":
            return _Res(self._c.insert_data)
        return _Res(self._c.delete_data)


class _Client:
    def __init__(self, select_data=None, insert_data=None, delete_data=None, exc=None):
        self.select_data = select_data if select_data is not None else []
        self.insert_data = insert_data if insert_data is not None else []
        self.delete_data = delete_data if delete_data is not None else []
        self.exc = exc
        self.tables: list = []
        self.selects: list = []
        self.inserts: list = []
        self.upserts: list = []
        self.deletes: list = []
        self.eqs: list = []

    def table(self, name):
        self.tables.append(name)
        return _Query(self)

    @property
    def calls(self):
        return len(self.tables)


_ERRORS: list = []


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    monkeypatch.setattr(db, "load_owner_sectors_or_none", _REAL_LOAD)
    _ERRORS.clear()
    monkeypatch.setattr(db, "_record_db_error", _ERRORS.append)
    yield
    db._CLIENT = None


def _install(c):
    db._CLIENT = c
    return c


def _row(ticker="ZZZZ", sector="Semiconductors", **kw):
    r = {"ticker": ticker, "sector": sector, "provider_sector": "Technology",
         "provider_industry": "Semiconductors", "suggested_sector": sector,
         "set_via": "system_trust", "created_at": "2026-12-19T15:00:00+00:00",
         "updated_at": "2026-12-19T15:00:00+00:00"}
    r.update(kw)
    return r


def _ins(ticker="zzzz", sector="Semiconductors", **kw):
    args = dict(set_via="system_trust", provider_sector="Technology",
                provider_industry="Semiconductors", suggested_sector="Semiconductors",
                curated={"NVDA": "Semiconductors"}, is_fund=False, held_or_buying=True)
    args.update(kw)
    return db.insert_owner_sector(ticker, sector, **args)


# ── T-DB1: insert ─────────────────────────────────────────────────────────────
class _DupError(Exception):
    code = "23505"


def test_insert_ok_sends_normalised_ticker_and_no_timestamps():
    c = _install(_Client(insert_data=[_row()]))
    res = _ins(ticker=" zzzz ")
    assert res["ok"] is True and res["error"] is None and res["reason"] is None
    assert res["row"]["ticker"] == "ZZZZ" and res["row"]["sector"] == "Semiconductors"
    assert c.tables == ["owner_sectors"] and c.upserts == []
    payload = c.inserts[0]
    assert payload["ticker"] == "ZZZZ"
    assert payload["sector"] == "Semiconductors"
    assert payload["set_via"] == "system_trust"
    assert payload["provider_sector"] == "Technology"
    assert payload["provider_industry"] == "Semiconductors"
    assert payload["suggested_sector"] == "Semiconductors"
    assert "created_at" not in payload and "updated_at" not in payload
    assert _ERRORS == []


def test_insert_ok_when_response_carries_no_row_returns_the_normalised_payload():
    _install(_Client(insert_data=[]))
    res = _ins()
    assert res["ok"] is True
    assert res["row"]["ticker"] == "ZZZZ" and res["row"]["sector"] == "Semiconductors"


def test_insert_never_upserts():
    c = _install(_Client(insert_data=[_row()]))
    _ins()
    assert c.upserts == [] and len(c.inserts) == 1


def test_insert_duplicate_by_code_is_exists_and_not_recorded():
    c = _install(_Client(exc=_DupError("boom")))
    res = _ins()
    assert res == {"ok": False, "error": "exists", "reason": None, "row": None}
    assert c.calls == 1 and _ERRORS == []


def test_insert_duplicate_by_message_is_exists():
    _install(_Client(exc=RuntimeError(
        'duplicate key value violates unique constraint "owner_sectors_pkey"')))
    assert _ins()["error"] == "exists"


def test_insert_readonly_makes_no_client_call(monkeypatch):
    monkeypatch.setattr(db, "is_readonly", lambda: True)
    c = _install(_Client())
    res = _ins()
    assert res["ok"] is False and res["error"] == "readonly" and res["row"] is None
    assert c.calls == 0


@pytest.mark.parametrize("kw,sector,reason", [
    ({"curated": {"ZZZZ": "Semiconductors"}}, "Semiconductors", "curated"),
    ({}, "Other", "not_curated_label"),
    ({}, "Technology", "not_curated_label"),
    ({"is_fund": True}, "Semiconductors", "fund"),
    ({"held_or_buying": False}, "Semiconductors", "not_held"),
    ({"set_via": "somewhere"}, "Semiconductors", "bad_set_via"),
])
def test_insert_invalid_makes_no_client_call_and_carries_the_reason(kw, sector, reason):
    c = _install(_Client())
    res = _ins(sector=sector, **kw)
    assert res["ok"] is False and res["error"] == "invalid"
    assert res["reason"] == reason and res["row"] is None
    assert c.calls == 0


def test_insert_blank_ticker_is_invalid():
    c = _install(_Client())
    res = _ins(ticker="  ")
    assert res["error"] == "invalid" and res["reason"] == "blank_ticker"
    assert c.calls == 0


def test_insert_readonly_beats_invalid(monkeypatch):
    monkeypatch.setattr(db, "is_readonly", lambda: True)
    assert _ins(sector="Other")["error"] == "readonly"


def test_insert_no_db_is_failed_with_no_client_call(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: False)
    c = _install(_Client())
    res = _ins()
    assert res["ok"] is False and res["error"] == "failed" and res["row"] is None
    assert c.calls == 0


def test_insert_generic_exception_is_failed_and_recorded():
    _install(_Client(exc=RuntimeError("network down")))
    res = _ins()
    assert res["ok"] is False and res["error"] == "failed" and res["row"] is None
    assert "network down" in (res["reason"] or "")
    assert len(_ERRORS) == 1


# ── T-DB2: delete ─────────────────────────────────────────────────────────────
def test_delete_ok_is_compare_and_delete_on_ticker_and_sector():
    c = _install(_Client(delete_data=[_row()]))
    res = db.delete_owner_sector(" zzzz ", "Semiconductors")
    assert res == {"ok": True, "error": None}
    assert c.tables == ["owner_sectors"] and c.deletes == [True]
    assert ("ticker", "ZZZZ") in c.eqs and ("sector", "Semiconductors") in c.eqs


def test_delete_empty_data_is_changed():
    _install(_Client(delete_data=[]))
    assert db.delete_owner_sector("ZZZZ", "Semiconductors") == {"ok": False, "error": "changed"}


def test_delete_non_list_data_is_changed_not_ok():
    _install(_Client(delete_data=None))
    assert db.delete_owner_sector("ZZZZ", "Semiconductors")["error"] == "changed"


def test_delete_readonly_makes_no_client_call(monkeypatch):
    monkeypatch.setattr(db, "is_readonly", lambda: True)
    c = _install(_Client(delete_data=[_row()]))
    assert db.delete_owner_sector("ZZZZ", "Semiconductors") == {"ok": False, "error": "readonly"}
    assert c.calls == 0


def test_delete_exception_is_failed_and_recorded():
    _install(_Client(exc=RuntimeError("network down")))
    assert db.delete_owner_sector("ZZZZ", "Semiconductors") == {"ok": False, "error": "failed"}
    assert len(_ERRORS) == 1


def test_delete_no_db_is_failed(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: False)
    c = _install(_Client())
    assert db.delete_owner_sector("ZZZZ", "Semiconductors")["error"] == "failed"
    assert c.calls == 0


@pytest.mark.parametrize("ticker,sector", [("", "Semiconductors"), ("ZZZZ", ""), ("ZZZZ", None)])
def test_delete_never_issues_an_unfiltered_delete(ticker, sector):
    c = _install(_Client(delete_data=[_row()]))
    res = db.delete_owner_sector(ticker, sector)
    assert res["ok"] is False and res["error"] == "failed"
    assert c.calls == 0


def test_there_is_no_update_function():
    assert not hasattr(db, "update_owner_sector")
    assert not hasattr(db, "upsert_owner_sector")


# ── T-DB3: load ───────────────────────────────────────────────────────────────
def test_load_empty_table_is_an_empty_dict_not_none():
    _install(_Client(select_data=[]))
    assert db.load_owner_sectors_or_none() == {}


def test_load_returns_ticker_keyed_rows_with_the_documented_columns():
    _install(_Client(select_data=[_row("ZZZZ"), _row("YYYY", "Energy")]))
    out = db.load_owner_sectors_or_none()
    assert set(out) == {"ZZZZ", "YYYY"}
    assert set(out["ZZZZ"]) == {"sector", "provider_sector", "provider_industry",
                                "suggested_sector", "set_via", "created_at", "updated_at"}
    assert out["YYYY"]["sector"] == "Energy"
    assert out["ZZZZ"]["set_via"] == "system_trust"


def test_load_skips_bad_rows_without_raising():
    rows = [
        _row("GOOD"),
        _row("", "Energy"),            # blank ticker
        _row("  ", "Energy"),
        _row("lower", "Energy"),       # not already normalised
        _row(" PAD ", "Energy"),
        _row("NOSEC", None),           # no sector
        _row("BLANKSEC", "   "),
        _row("NUMSEC", 5),
        _row(None, "Energy"),
        "not a dict",
    ]
    _install(_Client(select_data=rows))
    assert set(db.load_owner_sectors_or_none()) == {"GOOD"}


def test_load_keeps_a_non_curated_sector_string():
    _install(_Client(select_data=[_row("OLD", "Retired Label")]))
    out = db.load_owner_sectors_or_none()
    assert out["OLD"]["sector"] == "Retired Label"
    assert owner_sectors.lookup("OLD", {"OLD": "Retired Label"}) is None


def test_load_exception_is_none_and_recorded():
    _install(_Client(exc=RuntimeError("network down")))
    assert db.load_owner_sectors_or_none() is None
    assert len(_ERRORS) == 1


def test_load_missing_table_is_none():
    _install(_Client(exc=RuntimeError(MISSING_TABLE)))
    assert db.load_owner_sectors_or_none() is None


def test_load_no_db_is_none_with_no_client_call(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: False)
    c = _install(_Client())
    assert db.load_owner_sectors_or_none() is None
    assert c.calls == 0


@pytest.mark.parametrize("data", [None, {}, "x", {"ticker": "ZZZZ"}, 0])
def test_load_non_list_response_is_none(data):
    c = _install(_Client())
    c.select_data = data
    assert db.load_owner_sectors_or_none() is None


def test_load_never_touches_streamlit_error_surfaces(monkeypatch):
    import streamlit as st
    called = []
    monkeypatch.setattr(st, "error", lambda *a, **k: called.append("error"), raising=False)
    monkeypatch.setattr(st, "warning", lambda *a, **k: called.append("warning"), raising=False)
    _install(_Client(exc=RuntimeError("network down")))
    db.load_owner_sectors_or_none()
    _install(_Client(exc=RuntimeError("network down")))
    _ins()
    db.delete_owner_sector("ZZZZ", "Energy")
    assert called == []

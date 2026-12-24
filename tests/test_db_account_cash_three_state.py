"""R1-A A4 (AccountCashTwoState, loader only): db.load_account_cash_or_none is the
three-state account-cash read. None = couldn't read (no DB / query failed / a row whose
balance is garbage); {} = read fine, no cash row set yet; else the same dict as
load_account_cash. load_account_cash itself is unchanged (it still collapses to None)."""
import pytest

from stock_analyzer import db

pytestmark = pytest.mark.fast


class _Res:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, client):
        self._c = client

    def select(self, cols):
        self._c.selects.append(cols)
        return self

    def eq(self, *a):
        self._c.eqs.append(a)
        return self

    def limit(self, *a):
        return self

    def execute(self):
        if self._c.raise_exc is not None:
            raise self._c.raise_exc
        return _Res(self._c.rows)


class _Client:
    def __init__(self, rows=None, raise_exc=None):
        self.rows, self.raise_exc = rows, raise_exc
        self.tables: list = []
        self.selects: list = []
        self.eqs: list = []

    def table(self, name):
        self.tables.append(name)
        return _Query(self)


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: True)
    yield
    db._CLIENT = None


def _install(c):
    db._CLIENT = c
    return c


_ROW = {"cash_balance": 1234.5, "note": "RH", "updated_at": "2026-12-04T15:00:00+00:00"}


def test_a_row_returns_the_dict_exactly_as_load_account_cash():
    c = _install(_Client(rows=[dict(_ROW)]))
    out = db.load_account_cash_or_none()
    assert out == {"cash_balance": 1234.5, "note": "RH",
                   "updated_at": "2026-12-04T15:00:00+00:00"}
    assert out == db.load_account_cash()
    assert c.tables[0] == "account_cash" and ("id", 1) in c.eqs


def test_the_same_query_as_load_account_cash():
    c = _install(_Client(rows=[dict(_ROW)]))
    db.load_account_cash_or_none()
    db.load_account_cash()
    assert c.selects[0] == c.selects[1] == "cash_balance,note,updated_at,broker_as_of"


def test_a_zero_balance_is_a_real_row_not_garbage():
    _install(_Client(rows=[{"cash_balance": 0, "note": None, "updated_at": "t"}]))
    assert db.load_account_cash_or_none() == {"cash_balance": 0.0, "note": None,
                                              "updated_at": "t"}


def test_a_negative_balance_is_kept():
    _install(_Client(rows=[{"cash_balance": -250.0, "note": None, "updated_at": "t"}]))
    assert db.load_account_cash_or_none()["cash_balance"] == -250.0


def test_no_row_is_an_empty_dict_not_none():
    _install(_Client(rows=[]))
    assert db.load_account_cash_or_none() == {}
    # the legacy loader still collapses it
    assert db.load_account_cash() is None


def test_a_query_that_raises_is_none():
    _install(_Client(raise_exc=RuntimeError("down")))
    assert db.load_account_cash_or_none() is None


def test_a_missing_data_payload_is_none_not_no_row():
    _install(_Client(rows=None))
    assert db.load_account_cash_or_none() is None


def test_no_db_is_none(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: False)
    assert db.load_account_cash_or_none() is None


@pytest.mark.parametrize("bad", [None, "abc", "", float("nan"), float("inf"), [], {}])
def test_a_garbage_balance_is_none_not_no_row(bad):
    _install(_Client(rows=[{"cash_balance": bad, "note": None, "updated_at": "t"}]))
    assert db.load_account_cash_or_none() is None


def test_a_row_with_no_balance_key_is_none():
    _install(_Client(rows=[{"note": "x", "updated_at": "t"}]))
    assert db.load_account_cash_or_none() is None


def test_a_numeric_string_balance_is_read_like_the_legacy_loader():
    _install(_Client(rows=[{"cash_balance": "99.5", "note": None, "updated_at": "t"}]))
    assert db.load_account_cash_or_none()["cash_balance"] == 99.5

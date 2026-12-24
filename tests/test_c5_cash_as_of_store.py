"""LeverageLimits C5-2a (docs/plans/c5-frozen-cash.md): the cron writes the selected
account's SnapTrade holdings stamp on the `account_cash` row, the loaders read it back,
and `cash_as_of.decide` reads it. (C5-2b wires the verdict into the sizing gates.)

The load-bearing invariant is the PRE-DDL one: until the owner applies
docs/sql/c5-account-cash-broker-as-of.sql the column does not exist, so the loaders must
retry the legacy select and return a dict WITHOUT the key (decide -> "legacy"). A present
None would read UNREAD and withhold every size.
"""
import datetime
import pathlib

import pytest

import cron_runner as cr
from stock_analyzer import broker_connection, broker_frame, cash_as_of, db

pytestmark = pytest.mark.fast

WIDE = "cash_balance,note,updated_at,broker_as_of"
LEGACY = "cash_balance,note,updated_at"
NOTE = broker_frame.BROKER_CASH_NOTE
SAVED = "2026-12-23T18:00:00+00:00"


# ── fakes ───────────────────────────────────────────────────────────────────
class _Res:
    def __init__(self, data):
        self.data = data


class _MissingCol(Exception):
    def __init__(self, msg, code=None):
        super().__init__(msg)
        self.code = code


class _Query:
    def __init__(self, client):
        self._c = client
        self._sel = None

    def select(self, cols):
        self._sel = cols
        self._c.selects.append(cols)
        return self

    def eq(self, *a):
        return self

    def limit(self, *a):
        return self

    def upsert(self, record, on_conflict=None):
        self._c.upserts.append(dict(record))
        self._sel = "__upsert__"
        return self

    def execute(self):
        c = self._c
        if self._sel == "__upsert__":
            exc = c.upsert_errors.pop(0) if c.upsert_errors else None
            if exc is not None:
                raise exc
            return _Res([])
        if self._sel == WIDE and c.wide_error is not None:
            raise c.wide_error
        if self._sel == LEGACY and c.legacy_error is not None:
            raise c.legacy_error
        if self._sel == LEGACY:
            return _Res([{k: v for k, v in c.row.items() if k != "broker_as_of"}])
        return _Res([dict(c.row)])


class _Client:
    def __init__(self, row=None, wide_error=None, legacy_error=None, upsert_errors=None):
        self.row = row if row is not None else {
            "cash_balance": 1000.0, "note": NOTE, "updated_at": SAVED,
            "broker_as_of": "2026-12-23T17:47:14+00:00"}
        self.wide_error = wide_error
        self.legacy_error = legacy_error
        self.upsert_errors = list(upsert_errors or [])
        self.selects: list = []
        self.upserts: list = []

    def table(self, name):
        assert name == "account_cash"
        return _Query(self)


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    monkeypatch.setattr(db, "_as_of_missing_at", None, raising=False)
    yield
    db._CLIENT = None


def _install(c):
    db._CLIENT = c
    return c


LOADERS = [db.load_account_cash, db.load_account_cash_or_none]
_MISSING_ERRORS = [
    _MissingCol("column account_cash.broker_as_of does not exist", code="42703"),
    _MissingCol("Could not find the 'broker_as_of' column of 'account_cash'", code="PGRST204"),
    Exception("column account_cash.broker_as_of does not exist"),
]


# ── S1 wide select ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("loader", LOADERS)
def test_s1_wide_select_returns_the_stamp(loader):
    c = _install(_Client())
    out = loader()
    assert out["broker_as_of"] == "2026-12-23T17:47:14+00:00"
    assert c.selects[0] == WIDE


@pytest.mark.parametrize("loader", LOADERS)
def test_s1_sql_null_is_a_present_none(loader):
    _install(_Client(row={"cash_balance": 5.0, "note": NOTE, "updated_at": SAVED,
                          "broker_as_of": None}))
    out = loader()
    assert "broker_as_of" in out and out["broker_as_of"] is None
    assert cash_as_of.decide(out)["state"] == "unread"


@pytest.mark.parametrize("loader", LOADERS)
def test_s1_decide_reads_the_stamp(loader):
    # C5-2b: a stamp a few hours before the save is current; only one more than 36 h before is floored
    _install(_Client())      # stamp 17:47 < saved 18:00
    assert cash_as_of.decide(loader())["state"] == "current"
    _install(_Client(row={"cash_balance": 5.0, "note": NOTE, "updated_at": SAVED,
                          "broker_as_of": "2026-12-21T17:47:14+00:00"}))
    assert cash_as_of.decide(loader())["state"] == "floored"
    _install(_Client(row={"cash_balance": 5.0, "note": NOTE, "updated_at": SAVED,
                          "broker_as_of": SAVED}))
    assert cash_as_of.decide(loader())["state"] == "current"


# ── S2 pre-DDL invariant ────────────────────────────────────────────────────
@pytest.mark.parametrize("loader", LOADERS)
@pytest.mark.parametrize("err", _MISSING_ERRORS)
def test_s2_missing_column_retries_legacy_and_reads_legacy(loader, err):
    c = _install(_Client(wide_error=err))
    out = loader()
    assert c.selects == [WIDE, LEGACY]
    assert "broker_as_of" not in out
    assert out["cash_balance"] == 1000.0
    assert cash_as_of.decide(out)["state"] == "legacy"


@pytest.mark.parametrize("loader", LOADERS)
def test_s2_reprobe_window_and_clear(loader, monkeypatch):
    clock = {"t": 1000.0}
    monkeypatch.setattr(db.time, "monotonic", lambda: clock["t"])
    c = _install(_Client(wide_error=_MISSING_ERRORS[0]))
    loader()
    assert c.selects == [WIDE, LEGACY]
    # inside the window: legacy directly, no wide select
    clock["t"] += db._AS_OF_REPROBE_S - 1
    loader()
    assert c.selects == [WIDE, LEGACY, LEGACY]
    # after it: the wide select is tried again; the DDL has now been applied
    clock["t"] += 2
    c.wide_error = None
    out = loader()
    assert c.selects[3] == WIDE and "broker_as_of" in out
    # a successful wide select cleared the flag: the next read goes wide first
    loader()
    assert c.selects[4] == WIDE


# ── S3 a non-column error is not a legacy retry ─────────────────────────────
@pytest.mark.parametrize("err", [_MissingCol("403 forbidden", code="403"),
                                 TimeoutError("timed out"), RuntimeError("boom"),
                                 Exception("column other_col does not exist")])
def test_s3_other_errors_do_not_retry_legacy(err):
    c = _install(_Client(wide_error=err))
    assert db.load_account_cash_or_none() is None
    assert db.load_account_cash() is None
    assert c.selects == [WIDE, WIDE]      # no LEGACY select
    assert db._as_of_missing_at is None


# ── S4 save_account_cash ────────────────────────────────────────────────────
def test_s4_default_writes_none():
    c = _install(_Client())
    assert db.save_account_cash(10.0, NOTE) is True
    assert c.upserts[0]["broker_as_of"] is None


def test_s4_as_of_is_written():
    c = _install(_Client())
    assert db.save_account_cash(10.0, NOTE, as_of="2026-12-23T17:47:14+00:00") is True
    assert c.upserts[0]["broker_as_of"] == "2026-12-23T17:47:14+00:00"


@pytest.mark.parametrize("bad", [123, 1.5, datetime.datetime(2026, 12, 23), object()])
def test_s4_non_str_as_of_writes_none(bad):
    c = _install(_Client())
    db.save_account_cash(10.0, NOTE, as_of=bad)
    assert c.upserts[0]["broker_as_of"] is None


@pytest.mark.parametrize("err", _MISSING_ERRORS)
def test_s4_missing_column_retries_once_without_the_key(err):
    c = _install(_Client(upsert_errors=[err]))
    info = {}
    assert db.save_account_cash(10.0, NOTE, as_of="2026-12-23T17:47:14+00:00",
                                info=info) is True
    assert len(c.upserts) == 2
    assert "broker_as_of" in c.upserts[0] and "broker_as_of" not in c.upserts[1]
    assert info["as_of_dropped"] is True


def test_s4_missing_column_without_info_still_true():
    _install(_Client(upsert_errors=[_MISSING_ERRORS[0]]))
    assert db.save_account_cash(10.0, NOTE, as_of="2026-12-23T17:47:14+00:00") is True


def test_s4_other_error_is_false_with_no_retry():
    c = _install(_Client(upsert_errors=[RuntimeError("down")]))
    info = {}
    assert db.save_account_cash(10.0, NOTE, info=info) is False
    assert len(c.upserts) == 1 and "as_of_dropped" not in info


def test_s4_other_missing_column_is_not_retried():
    c = _install(_Client(upsert_errors=[Exception("column account_cash.zzz does not exist")]))
    assert db.save_account_cash(10.0, NOTE) is False
    assert len(c.upserts) == 1


def test_s4_guards_unchanged(monkeypatch):
    c = _install(_Client())
    assert db.save_account_cash(float("nan")) is False
    assert db.save_account_cash(float("inf")) is False
    monkeypatch.setattr(db, "is_readonly", lambda: True)
    assert db.save_account_cash(10.0) is False
    assert c.upserts == []


# ── S5 constant + DDL ───────────────────────────────────────────────────────
def test_s5_column_name_matches_the_decision_key():
    assert db.ACCOUNT_CASH_AS_OF_COL == cash_as_of.AS_OF_KEY == "broker_as_of"


def test_s5_ddl_file():
    # One literal path, so the suite-input scan (tests/test_git_hook_adapter.py) sees it.
    p = pathlib.Path(__file__).resolve().parents[1] / "docs/sql/c5-account-cash-broker-as-of.sql"
    text = p.read_text(encoding="utf-8")
    assert "ADD COLUMN IF NOT EXISTS broker_as_of timestamptz" in text
    assert "UPDATE public.account_cash" in text
    assert f"'{broker_frame.BROKER_CASH_NOTE}'" in text


# ── S6 cron _run_broker ─────────────────────────────────────────────────────
def _acct(aid, stamp, shape):
    if shape == "dict":
        return {"id": aid, "name": aid,
                "sync_status": {"holdings": {"last_successful_sync": stamp}}}

    class _H:
        last_successful_sync = stamp

    class _S:
        holdings = _H()

    class _A:
        id = aid
        name = aid
        sync_status = _S()

        def get(self, k, d=None):          # the cron's selection loop uses .get
            return getattr(self, k, d)

    return _A()


def _run(monkeypatch, accounts, positions, capsys, *, balance=True, save_ok=True,
         save_info=None):
    saves = []
    monkeypatch.setattr(cr.snaptrade_client, "has_snaptrade", lambda: True)
    monkeypatch.setattr(cr.snaptrade_client, "list_accounts", lambda: accounts)
    monkeypatch.setattr(cr.snaptrade_client, "get_account_positions",
                        lambda aid: positions.get(aid))
    monkeypatch.setattr(cr.db, "save_broker_position_snapshot", lambda *_a, **_k: True)
    monkeypatch.setattr(cr.db, "save_broker_connection_status", lambda *_a, **_k: False)
    monkeypatch.setattr(cr.snaptrade_client, "get_account_balance",
                        lambda aid: {"cash": 1000.0})
    monkeypatch.setattr(cr.snaptrade_client, "get_account_activities",
                        lambda aid, d: [])
    monkeypatch.setattr(
        cr.broker_sync, "map_balances_to_cash",
        (lambda raw: {"cash_balance": 1000.0, "note": NOTE}) if balance else (lambda raw: None))

    def _save(cash, note=None, **kw):
        saves.append({"cash": cash, "note": note, **kw})
        if save_info:
            kw["info"].update(save_info)
        return save_ok

    monkeypatch.setattr(cr.db, "save_account_cash", _save)
    import pandas as pd
    monkeypatch.setattr(cr.db, "load_trades_or_none", lambda: pd.DataFrame())
    monkeypatch.setattr(cr.db, "save_account_flows", lambda *_a, **_k: 0)
    monkeypatch.setattr(cr.db, "save_snaptrade_pending_imports", lambda *_a, **_k: 0)
    monkeypatch.setattr(cr.db, "save_snaptrade_income_events", lambda *_a, **_k: 0)
    monkeypatch.setattr(cr, "_db_unavailable_detail", lambda: None)
    monkeypatch.setattr(cr, "_notify_broker_failure", lambda *_a, **_k: None)
    rc = cr._run_broker(cr.datetime.now(cr._ET), force=True)
    return saves, capsys.readouterr().out, rc


_STAMPS = {"cc": "2026-12-23T10:00:00Z", "crypto": "2026-12-20T09:00:00Z",
           "ira": "2026-12-23T23:59:59Z", "individual": "2026-12-23T17:47:14Z",
           "mgd": "2026-12-22T12:00:00Z"}
_POS = {"cc": [], "crypto": [], "ira": [], "mgd": [],
        "individual": [{"instrument": {"kind": "stock", "symbol": "DELL"}, "units": 20.0}]}


@pytest.mark.parametrize("shape", ["dict", "attr"])
def test_s6_selected_accounts_own_stamp_is_saved(monkeypatch, capsys, shape):
    accounts = [_acct(a, s, shape) for a, s in _STAMPS.items()]
    saves, out, rc = _run(monkeypatch, accounts, _POS, capsys)
    assert len(saves) == 1
    assert saves[0]["as_of"] == "2026-12-23T17:47:14+00:00"
    assert isinstance(saves[0]["info"], dict)
    assert "SnapTrade cash copy stamp" in out and "h before the save" in out
    assert "no SnapTrade holdings refresh stamp" not in out
    assert rc == 0


@pytest.mark.parametrize("junk", ["2026-12-23", "garbage", None, 12345])
def test_s6_unusable_stamp_saves_none_and_fails_the_lane(monkeypatch, capsys, junk):
    stamps = dict(_STAMPS, individual=junk)
    accounts = [_acct(a, s, "dict") for a, s in stamps.items()]
    saves, out, rc = _run(monkeypatch, accounts, _POS, capsys)
    assert saves[0]["as_of"] is None
    assert "no SnapTrade holdings refresh stamp for the synced account" in out
    assert rc == 1      # C5-2b: no stamp = every size withheld = a broker lane failure


def test_s6_as_of_dropped_logs_the_ddl_line(monkeypatch, capsys):
    accounts = [_acct(a, s, "dict") for a, s in _STAMPS.items()]
    saves, out, rc = _run(monkeypatch, accounts, _POS, capsys,
                          save_info={"as_of_dropped": True})
    assert "cash stamp NOT stored" in out
    assert "c5-account-cash-broker-as-of.sql" in out
    assert rc == 1      # C5-2b: a dropped stamp would let the 36 h floor age unseen


def test_s6_balance_unavailable_saves_nothing(monkeypatch, capsys):
    accounts = [_acct(a, s, "dict") for a, s in _STAMPS.items()]
    saves, out, rc = _run(monkeypatch, accounts, _POS, capsys, balance=False)
    assert saves == [] and rc == 1


# ── S7 holdings_stamp ───────────────────────────────────────────────────────
def test_s7_holdings_stamp():
    a = _acct("x", "2026-12-23T17:47:14Z", "dict")
    assert broker_connection.holdings_stamp(a) == datetime.datetime(
        2026, 12, 23, 17, 47, 14, tzinfo=datetime.timezone.utc)
    assert broker_connection.holdings_stamp(_acct("x", "2026-12-23T17:47:14", "dict")) == \
        datetime.datetime(2026, 12, 23, 17, 47, 14, tzinfo=datetime.timezone.utc)
    assert broker_connection.holdings_stamp(_acct("x", "2026-12-23", "dict")) is None
    assert broker_connection.holdings_stamp(_acct("x", "junk", "dict")) is None
    assert broker_connection.holdings_stamp(None) is None
    assert broker_connection.holdings_stamp(object()) is None
    assert broker_connection.holdings_stamp(_acct("x", "2026-12-23T17:47:14Z", "attr")) is not None

"""R7J C2: the cron + db half of OvernightFillSession (docs/plans/r7j-overnight-fill.md).

`snaptrade_client.get_account_orders` (owner Q6: a failure leaves api_health alone),
`db` writing / reading `snaptrade_pending_imports.executed_at` with a missing-column
retry (the DDL is applied by the owner, so every path must work before and after),
the two backfill helpers, and `cron_runner._run_broker` fetching the orders, joining
them and backfilling. Mocks only: no network, no database.
"""
from datetime import timezone

import pandas as pd
import pytest

import cron_runner as cr
from stock_analyzer import api_health, db
from stock_analyzer import snaptrade_client as sc
from stock_analyzer.constants import SNAPTRADE_ORDERS_MAX_DAYS, SNAPTRADE_SYNC_MAX_TXN_LOOKBACK_DAYS
from tests.test_broker_txn_sync_cron import _run
from tests.test_r7j_broker_orders import AAPL_E, AAPL_P, act, order

pytestmark = pytest.mark.fast


# ── snaptrade_client.get_account_orders ──────────────────────────────────────

class _Body:
    def __init__(self, body):
        self.body = body


class _SDK:
    """account_information.get_user_account_orders(**kw) -> body, or raises."""

    def __init__(self, body=None, exc=None):
        self.calls, self._body, self._exc = [], body, exc
        self.account_information = self

    def get_user_account_orders(self, **kw):
        self.calls.append(kw)
        if self._exc is not None:
            raise self._exc
        return _Body(self._body)


@pytest.fixture
def health(monkeypatch):
    rec = []
    monkeypatch.setattr(api_health, "record", lambda *a, **k: rec.append((a, k)))
    return rec


def _sdk(monkeypatch, sdk):
    monkeypatch.setattr(sc, "has_snaptrade", lambda: True)
    monkeypatch.setattr(sc, "_client", lambda: sdk)
    return sdk


def test_orders_success_returns_the_list_with_state_all_and_the_days_cap(monkeypatch, health):
    sdk = _sdk(monkeypatch, _SDK([{"id": 1}, {"id": 2}]))
    assert sc.get_account_orders("acct-1", 120) == [{"id": 1}, {"id": 2}]
    assert sdk.calls == [{"account_id": "acct-1", "state": "all",
                          "days": SNAPTRADE_ORDERS_MAX_DAYS}]


def test_orders_days_below_the_cap_pass_through(monkeypatch, health):
    sdk = _sdk(monkeypatch, _SDK([]))
    assert sc.get_account_orders("a", 30) == []          # an empty list is a real, successful read
    assert sdk.calls[0]["days"] == 30


def test_orders_accepts_a_dict_body_with_results_or_orders(monkeypatch, health):
    _sdk(monkeypatch, _SDK({"results": [{"id": 1}]}))
    assert sc.get_account_orders("a", 90) == [{"id": 1}]
    _sdk(monkeypatch, _SDK({"orders": [{"id": 2}]}))
    assert sc.get_account_orders("a", 90) == [{"id": 2}]


def test_orders_failure_and_odd_shapes_are_none(monkeypatch, health):
    _sdk(monkeypatch, _SDK(exc=RuntimeError("boom")))
    assert sc.get_account_orders("a", 90) is None
    _sdk(monkeypatch, _SDK({"detail": "nope"}))           # a dict with no order list: unreadable, not "empty"
    assert sc.get_account_orders("a", 90) is None
    _sdk(monkeypatch, _SDK("text"))
    assert sc.get_account_orders("a", 90) is None


def test_orders_no_credentials_is_none_without_building_a_client(monkeypatch, health):
    monkeypatch.setattr(sc, "has_snaptrade", lambda: False)

    def _boom():
        raise AssertionError("must not build a client")
    monkeypatch.setattr(sc, "_client", _boom)
    assert sc.get_account_orders("a", 90) is None


def test_orders_never_records_against_api_health_on_failure_or_success(monkeypatch, health, capsys):
    """Owner Q6: a failed orders read must not turn the main `snaptrade` source (🩺
    System Trust) amber or red, and no new source is added (it would still reach the
    sidebar roll-up); the failure is one log line, with no raw headers."""
    _sdk(monkeypatch, _SDK(exc=RuntimeError("secret-header-text")))
    assert sc.get_account_orders("a", 90) is None
    assert health == []
    out = capsys.readouterr().out
    assert "get_account_orders: failed (RuntimeError" in out and "secret-header-text" not in out
    _sdk(monkeypatch, _SDK([]))
    sc.get_account_orders("a", 90)
    assert health == []


# ── a fake PostgREST client for the db functions ─────────────────────────────

class _Res:
    def __init__(self, data):
        self.data = data


class _MissingCol(Exception):
    code = "42703"


class _Table:
    def __init__(self, client):
        self.c = client
        self.cols = ""
        self.payload = None
        self.mode = "select"
        self.range_ = None
        self.mentions_exec = False

    def select(self, cols):
        self.cols = cols
        self.c.log.append(("select", cols))
        self.mentions_exec = "executed_at" in cols
        return self

    def upsert(self, records, on_conflict=None, ignore_duplicates=False):
        if self.c.upsert_typeerror:
            raise TypeError("ignore_duplicates")
        self.mode, self.payload = "upsert", records
        self.c.log.append(("upsert", [dict(r) for r in records]))
        self.mentions_exec = any("executed_at" in r for r in records)
        return self

    def insert(self, rec):
        self.mode, self.payload = "insert", rec
        self.c.log.append(("insert", dict(rec)))
        self.mentions_exec = "executed_at" in rec
        return self

    def update(self, payload):
        self.mode, self.payload = "update", payload
        self.c.log.append(("update", dict(payload)))
        self.mentions_exec = "executed_at" in payload
        return self

    def eq(self, col, val):
        self.c.log.append(("eq", col, val))
        return self

    def gte(self, col, val):
        self.c.log.append(("gte", col, val))
        return self

    def is_(self, col, val):
        self.c.log.append(("is_", col, val))
        self.mentions_exec = self.mentions_exec or col == "executed_at"
        return self

    def order(self, col, desc=False):
        self.c.log.append(("order", col, desc))
        return self

    def range(self, a, b):
        self.range_ = (a, b)
        return self

    def execute(self):
        if self.c.error is not None:
            raise self.c.error
        if self.c.missing_col and self.mentions_exec:
            raise _MissingCol("column snaptrade_pending_imports.executed_at does not exist")
        if self.mode == "update":
            return _Res(list(self.c.update_rows))
        if self.mode in ("upsert", "insert"):
            return _Res([])
        rows = [dict(r) for r in self.c.rows]
        if not self.mentions_exec:
            for r in rows:
                r.pop("executed_at", None)
        if self.range_ is not None:
            a, b = self.range_
            return _Res(rows[a:b + 1])
        return _Res(rows)


class _Client:
    def __init__(self, rows=None, *, missing_col=False, error=None, update_rows=(),
                 upsert_typeerror=False):
        self.rows, self.missing_col, self.error = rows or [], missing_col, error
        self.update_rows, self.upsert_typeerror = update_rows, upsert_typeerror
        self.log = []

    def table(self, name):
        assert name == "snaptrade_pending_imports"
        return _Table(self)


def _use(monkeypatch, client, *, readonly=False, has_db=True):
    monkeypatch.setattr(db, "has_db", lambda: has_db)
    monkeypatch.setattr(db, "is_readonly", lambda: readonly)
    monkeypatch.setattr(db, "_client", lambda: client)
    return client


def _pend(i, **extra):
    r = {"id": i, "snaptrade_txn_id": f"T{i}", "ticker": "AAPL", "action": "SELL", "shares": 4,
         "price": 345.0, "trade_date": "2026-12-03", "raw_json": {"price": 345.0}, "status": "pending",
         "fetched_at": "2026-12-04T13:00:00+00:00", "executed_at": "2026-12-04T05:06:00+00:00"}
    r.update(extra)
    return r


def _row(i, **extra):
    r = {"snaptrade_txn_id": f"T{i}", "ticker": "AAPL", "action": "SELL", "shares": 4,
         "price": 345.0, "trade_date": "2026-12-03", "raw_json": {"x": 1}}
    r.update(extra)
    return r


# ── save_snaptrade_pending_imports ───────────────────────────────────────────

def test_save_without_executed_at_writes_the_pre_r7j_record(monkeypatch):
    c = _use(monkeypatch, _Client())
    assert db.save_snaptrade_pending_imports([_row(1), _row(2)]) == 2
    (_op, recs), = [x for x in c.log if x[0] == "upsert"]
    assert all("executed_at" not in r for r in recs)
    assert set(recs[0]) == {"snaptrade_txn_id", "ticker", "action", "shares", "price",
                            "trade_date", "raw_json", "status"}


def test_save_writes_executed_at_when_the_rows_carry_it(monkeypatch):
    c = _use(monkeypatch, _Client())
    rows = [_row(1, executed_at="2026-12-04T05:06:00+00:00"), _row(2, executed_at=None)]
    assert db.save_snaptrade_pending_imports(rows) == 2
    (_op, recs), = [x for x in c.log if x[0] == "upsert"]
    assert [r["executed_at"] for r in recs] == ["2026-12-04T05:06:00+00:00", None]
    assert all(r["status"] == "pending" for r in recs)


def test_save_drops_executed_at_on_a_missing_column_and_still_saves(monkeypatch, capsys):
    c = _use(monkeypatch, _Client(missing_col=True))
    n = db.save_snaptrade_pending_imports([_row(1, executed_at="2026-12-04T05:06:00+00:00")])
    assert n == 1
    ups = [x[1] for x in c.log if x[0] == "upsert"]
    assert len(ups) == 2                                   # one try with, one retry without
    assert "executed_at" in ups[0][0] and "executed_at" not in ups[1][0]
    assert "executed_at column missing" in capsys.readouterr().out


def test_save_retry_also_covers_the_old_library_insert_path(monkeypatch):
    c = _use(monkeypatch, _Client(missing_col=True, upsert_typeerror=True))
    n = db.save_snaptrade_pending_imports([_row(1, executed_at="x"), _row(2, executed_at="y")])
    assert n == 2
    ins = [x[1] for x in c.log if x[0] == "insert"]
    assert "executed_at" in ins[0] and all("executed_at" not in r for r in ins[1:])


def test_save_any_other_error_is_zero_and_not_retried(monkeypatch):
    c = _use(monkeypatch, _Client(error=RuntimeError("down")))
    assert db.save_snaptrade_pending_imports([_row(1, executed_at="x")]) == 0
    assert len([x for x in c.log if x[0] == "upsert"]) == 1
    _use(monkeypatch, _Client(), readonly=True)
    assert db.save_snaptrade_pending_imports([_row(1)]) == 0


# ── the three pending loaders ────────────────────────────────────────────────

_LOADERS = [
    ("load_snaptrade_pending_imports_or_none", (),
     "id,snaptrade_txn_id,ticker,action,shares,price,trade_date,raw_json,status,fetched_at"),
    ("load_snaptrade_pending_fills_or_none", ("2026-12-01",),
     "id,snaptrade_txn_id,ticker,action,shares,price,trade_date,raw_json"),
    ("load_snaptrade_fills_or_none", ("2026-12-01",),
     "id,snaptrade_txn_id,ticker,action,shares,price,trade_date,raw_json,status"),
]


@pytest.mark.parametrize("name,args,cols", _LOADERS)
def test_loaders_select_executed_at_and_return_it(monkeypatch, name, args, cols):
    c = _use(monkeypatch, _Client([_pend(1), _pend(2, executed_at=None)]))
    got = getattr(db, name)(*args)
    assert [r["executed_at"] for r in got] == ["2026-12-04T05:06:00+00:00", None]
    assert [x[1] for x in c.log if x[0] == "select"][0] == cols + ",executed_at"


@pytest.mark.parametrize("name,args,cols", _LOADERS)
def test_loaders_retry_without_the_column_and_rows_carry_none(monkeypatch, name, args, cols, capsys):
    c = _use(monkeypatch, _Client([_pend(1), _pend(2)], missing_col=True))
    got = getattr(db, name)(*args)
    assert [r["id"] for r in got] == [1, 2]
    assert all(r["executed_at"] is None for r in got)
    sels = [x[1] for x in c.log if x[0] == "select"]
    assert sels[0] == cols + ",executed_at" and cols in sels and sels[-1] == cols
    assert "executed_at column missing" in capsys.readouterr().out


@pytest.mark.parametrize("name,args,cols", _LOADERS)
def test_loaders_keep_their_none_on_failure_contract(monkeypatch, name, args, cols):
    _use(monkeypatch, _Client([_pend(1)], error=RuntimeError("down")))
    assert getattr(db, name)(*args) is None
    _use(monkeypatch, _Client(), has_db=False)
    assert getattr(db, name)(*args) is None
    _use(monkeypatch, _Client([]))
    assert getattr(db, name)(*args) == []                  # read, nothing there: a list, not None


# ── load_pending_imports_missing_executed_or_none ────────────────────────────

def test_missing_executed_loader_filters_null_and_date(monkeypatch):
    c = _use(monkeypatch, _Client([_pend(1, executed_at=None), _pend(2, executed_at=None, status="logged")]))
    got = db.load_pending_imports_missing_executed_or_none("2026-09-14")
    assert [r["id"] for r in got] == [1, 2]                # any status: a logged row still gets its time
    assert ("is_", "executed_at", "null") in c.log and ("gte", "trade_date", "2026-09-14") in c.log
    assert not [x for x in c.log if x[0] == "eq"]


def test_missing_executed_loader_missing_column_is_empty_and_other_failures_none(monkeypatch, capsys):
    _use(monkeypatch, _Client([_pend(1)], missing_col=True))
    assert db.load_pending_imports_missing_executed_or_none("2026-09-14") == []
    assert "nothing to backfill" in capsys.readouterr().out
    _use(monkeypatch, _Client([_pend(1)], error=RuntimeError("down")))
    assert db.load_pending_imports_missing_executed_or_none("2026-09-14") is None
    _use(monkeypatch, _Client(), has_db=False)
    assert db.load_pending_imports_missing_executed_or_none("2026-09-14") is None


# ── set_pending_import_executed_at ───────────────────────────────────────────

def test_set_executed_at_payload_is_exactly_the_column_filtered_on_null_and_never_status(monkeypatch):
    c = _use(monkeypatch, _Client(update_rows=[{"id": 1}]))
    assert db.set_pending_import_executed_at("T1", "2026-12-04T05:06:00+00:00") is True
    assert ("update", {"executed_at": "2026-12-04T05:06:00+00:00"}) in c.log
    assert ("eq", "snaptrade_txn_id", "T1") in c.log
    assert ("is_", "executed_at", "null") in c.log
    assert not [x for x in c.log if x[0] == "update" and "status" in x[1]]


def test_set_executed_at_false_for_no_match_missing_column_error_readonly_no_db(monkeypatch):
    _use(monkeypatch, _Client(update_rows=[]))
    assert db.set_pending_import_executed_at("T1", "x") is False         # already set / no such id
    _use(monkeypatch, _Client(update_rows=[{"id": 1}], missing_col=True))
    assert db.set_pending_import_executed_at("T1", "x") is False
    _use(monkeypatch, _Client(update_rows=[{"id": 1}], error=RuntimeError("down")))
    assert db.set_pending_import_executed_at("T1", "x") is False
    _use(monkeypatch, _Client(update_rows=[{"id": 1}]), readonly=True)
    assert db.set_pending_import_executed_at("T1", "x") is False
    _use(monkeypatch, _Client(update_rows=[{"id": 1}]), has_db=False)
    assert db.set_pending_import_executed_at("T1", "x") is False
    _use(monkeypatch, _Client(update_rows=[{"id": 1}]))
    assert db.set_pending_import_executed_at(None, "x") is False


def test_the_embedded_schema_text_lists_the_column():
    import inspect
    assert "executed_at       timestamptz" in inspect.getsource(db)


# ── cron_runner._run_broker ──────────────────────────────────────────────────

def _aapl():
    return [act("T1", "AAPL", "SELL", 4, AAPL_P, price=345.0)]


def _aapl_orders():
    return [order("AAPL", "SELL", 4, 4, AAPL_P, AAPL_E)]


def test_orders_failure_falls_back_with_one_log_line_rc_unchanged_stamp_kept(monkeypatch, capsys):
    rc, rec = _run(monkeypatch, trades=pd.DataFrame(), activities=_aapl(), orders=None)
    assert rc == 0 and rec["detail"] is None
    assert len(rec["stamp"]) == 1                          # the completed-sync stamp is not withheld
    assert rec["executed_by_txn"] == [None]                # classify gets None: byte-identical rows
    out = capsys.readouterr().out
    assert out.count("orders unavailable: 1 fills dated by order time") == 1
    assert "orders: " not in out.replace("orders unavailable", "")


def test_orders_are_fetched_for_the_lookback_window_when_activities_and_trades_came_back(monkeypatch):
    _rc, rec = _run(monkeypatch, trades=pd.DataFrame(), activities=_aapl(), orders=[])
    assert rec["orders_calls"] == [("individual", SNAPTRADE_SYNC_MAX_TXN_LOOKBACK_DAYS)]


def test_orders_are_not_fetched_when_the_trades_read_failed(monkeypatch):
    rc, rec = _run(monkeypatch, trades=None, activities=_aapl(), orders=_aapl_orders())
    assert rec["orders_calls"] == [] and rec["classify"] == [] and rc == 1


def test_orders_are_not_fetched_when_the_activities_fetch_failed(monkeypatch):
    orig = cr._run_broker

    def _wrapped(now_et, force):
        monkeypatch.setattr(cr.snaptrade_client, "get_account_activities", lambda *_a, **_k: None)
        return orig(now_et, force)
    monkeypatch.setattr(cr, "_run_broker", _wrapped)
    rc, rec = _run(monkeypatch, trades=pd.DataFrame(), classify_none=True, orders=_aapl_orders())
    assert rec["orders_calls"] == [] and rc == 1
    assert rec["executed_by_txn"] == [None]


def test_orders_are_not_fetched_for_an_empty_activities_window(monkeypatch):
    rc, rec = _run(monkeypatch, trades=pd.DataFrame(), activities=[], orders=_aapl_orders())
    assert rec["orders_calls"] == [] and rec["executed_by_txn"] == [None] and rc == 0


def test_a_successful_but_empty_join_passes_an_empty_dict_not_none(monkeypatch, capsys):
    rc, rec = _run(monkeypatch, trades=pd.DataFrame(), activities=_aapl(), orders=[])
    assert rec["executed_by_txn"] == [{}] and rc == 0
    out = capsys.readouterr().out
    assert "orders: 0 of 1 fills got Robinhood's fill time; 0 backfilled" in out
    assert "orders unavailable" not in out


def test_a_joined_fill_time_reaches_classify_as_aware_utc(monkeypatch):
    _rc, rec = _run(monkeypatch, trades=pd.DataFrame(), activities=_aapl(), orders=_aapl_orders())
    (got,) = rec["executed_by_txn"]
    assert set(got) == {"T1"} and got["T1"] == AAPL_E.astimezone(timezone.utc)


def _frozen_lane(monkeypatch):
    """Capture the `now_et` the lane is started with, so the expected `since` is
    derived from the same instant (two wall-clock reads could straddle ET midnight)."""
    seen = []
    orig = cr._run_broker

    def _wrapped(now_et, force):
        seen.append(now_et)
        return orig(now_et, force)
    monkeypatch.setattr(cr, "_run_broker", _wrapped)
    return seen


def test_backfill_updates_only_matched_rows_that_are_missing_executed_at(monkeypatch, capsys):
    seen = _frozen_lane(monkeypatch)
    rc, rec = _run(monkeypatch, trades=pd.DataFrame(), activities=_aapl(), orders=_aapl_orders(),
                   missing_executed=[{"id": 1, "snaptrade_txn_id": "T1", "status": "logged"},
                                     {"id": 9, "snaptrade_txn_id": "T9", "status": "pending"}])
    assert rc == 0
    assert rec["set_executed"] == [("T1", AAPL_E.astimezone(timezone.utc).isoformat())]   # T9 never joined
    assert len(rec["load_missing"]) == 1                    # one read, not one per fill
    assert rec["load_missing"][0] == (
        seen[0].date() - cr.timedelta(days=SNAPTRADE_SYNC_MAX_TXN_LOOKBACK_DAYS)).isoformat()
    assert "orders: 1 of 1 fills got Robinhood's fill time; 1 backfilled" in capsys.readouterr().out


def test_backfill_is_skipped_when_nothing_joined_or_orders_failed(monkeypatch):
    for orders in ([], None):
        _rc, rec = _run(monkeypatch, trades=pd.DataFrame(), activities=_aapl(), orders=orders,
                        missing_executed=[{"id": 9, "snaptrade_txn_id": "T9"}])
        assert rec["load_missing"] == [] and rec["set_executed"] == []


def test_backfill_read_or_write_failure_is_a_log_line_not_a_lane_failure(monkeypatch, capsys):
    rc, rec = _run(monkeypatch, trades=pd.DataFrame(), activities=_aapl(), orders=_aapl_orders(),
                   missing_executed=None)
    assert rc == 0 and rec["detail"] is None and len(rec["stamp"]) == 1
    assert "executed_at backfill read failed" in capsys.readouterr().out
    rc, rec = _run(monkeypatch, trades=pd.DataFrame(), activities=_aapl(), orders=_aapl_orders(),
                   missing_executed=[{"id": 1, "snaptrade_txn_id": "T1"}], set_executed_ok=False)
    assert rc == 0 and len(rec["stamp"]) == 1
    assert "0 backfilled" in capsys.readouterr().out


def test_any_exception_in_the_orders_step_is_the_same_fallback(monkeypatch, capsys):
    """Owner Q6: the sync never fails because of orders. A raising fetch or join
    gives executed_by_txn None, the one log line, rc unchanged, the pending save and
    close still run, and the completed-sync stamp is not withheld."""
    def _raises(*_a, **_k):
        raise ValueError("bad order payload")
    monkeypatch.setattr(cr.broker_orders, "executed_times_by_txn", _raises)
    rc, rec = _run(monkeypatch, trades=pd.DataFrame(), activities=_aapl(), orders=_aapl_orders(),
                   classified=_classified_with_pending())
    assert rc == 0 and rec["detail"] is None
    assert rec["executed_by_txn"] == [None]
    assert len(rec["save_pending"]) == 1 and rec["save_pending"][0]    # the pending save ran
    assert rec["close"] == [["L1"]]                                    # so did the close
    assert len(rec["stamp"]) == 1
    out = capsys.readouterr().out
    assert out.count("orders unavailable: 1 fills dated by order time") == 1
    assert "orders step raised ValueError" in out
    assert rec["load_missing"] == []                                   # no backfill without a join


def test_a_raising_orders_fetch_is_the_same_fallback(monkeypatch, capsys):
    def _fetch_raises(*_a, **_k):
        raise RuntimeError("socket")
    # `_run` installs its own fetch stub; swap in the raising one right before the lane.
    orig = cr._run_broker

    def _wrapped(now_et, force):
        monkeypatch.setattr(cr.snaptrade_client, "get_account_orders", _fetch_raises)
        return orig(now_et, force)
    monkeypatch.setattr(cr, "_run_broker", _wrapped)
    rc, rec = _run(monkeypatch, trades=pd.DataFrame(), activities=_aapl(), orders=[])
    assert rc == 0 and rec["executed_by_txn"] == [None] and len(rec["stamp"]) == 1
    assert "orders unavailable: 1 fills dated by order time" in capsys.readouterr().out


def _classified_with_pending():
    from tests.test_broker_txn_sync_cron import _classified
    return _classified(new_pending=[{"snaptrade_txn_id": "T1"}], linked_txn_ids=["L1"])

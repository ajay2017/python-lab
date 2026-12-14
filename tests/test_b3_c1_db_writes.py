"""B3 C1: journal / DB write integrity in stock_analyzer/db.py.

  1. SaveTradeKeylessRetry: `save_trade_result`'s optional-column retry drops only
     the columns the latest error names; broker_txn_id / idempotency_key only on a
     MISSING-column error; unique violations are re-checked on every retry; bounded.
  2. ZeroRowWriterTrue: five single-row writers no longer report success on a 0-row
     update (same rule as `backfill_trade_broker_txn_id`).
  3. TrPage f/u: `load_unmatured_model_predictions` and the `save_exit_signals_batch`
     pre-read are paged.
  4. RbAsset: `recalculate_from_trades` returns an `Asset Type` column.
"""
import pandas as pd
import pytest

from stock_analyzer import db

pytestmark = pytest.mark.fast


@pytest.fixture(autouse=True)
def _db_on(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    monkeypatch.setattr(db.st, "error", lambda *a, **k: None)
    yield
    db._CLIENT = None


# ── 1. save_trade_result ─────────────────────────────────────────────────────

class _Res:
    def __init__(self, data=None):
        self.data = data


class _InsBuilder:
    def __init__(self, client):
        self._c = client

    def insert(self, record):
        self._c.calls.append(dict(record))
        return self

    def execute(self):
        i = len(self._c.calls) - 1                  # 0-based index of this insert
        exc = self._c.errors[i] if i < len(self._c.errors) else None
        if exc is not None:
            raise exc
        return _Res(None)


class _InsClient:
    """The i-th insert raises errors[i] (None = succeeds); past the list, succeeds."""

    def __init__(self, errors=(), always=None):
        self.calls: list[dict] = []
        self.errors = list(errors)
        if always is not None:
            self.errors = [always] * 50

    def table(self, _name):
        return _InsBuilder(self)


def _save(fake, record):
    db._CLIENT = fake
    try:
        return db.save_trade_result(record)
    finally:
        db._CLIENT = None


def _missing(col):
    return Exception(f"Could not find the '{col}' column of 'trades' in the schema cache")


_REC = {"ticker": "AAPL", "action": "BUY", "shares": 1.0, "price": 10.0,
        "broker_txn_id": "snap-1", "idempotency_key": "k-1",
        "fill_time_typed": True, "asset_type": "stock"}


def test_two_missing_columns_in_sequence_are_saved_and_keys_survive():
    fake = _InsClient(errors=[_missing("fill_time_typed"), _missing("asset_type")])
    assert _save(fake, dict(_REC)) == "saved"
    assert len(fake.calls) == 3
    assert "fill_time_typed" not in fake.calls[1] and "asset_type" in fake.calls[1]
    assert "asset_type" not in fake.calls[2] and "fill_time_typed" not in fake.calls[2]
    assert fake.calls[2]["broker_txn_id"] == "snap-1"
    assert fake.calls[2]["idempotency_key"] == "k-1"


def test_non_missing_error_naming_broker_txn_id_fails_with_no_keyless_insert():
    exc = Exception("'value too long for type character varying(64)' broker_txn_id")
    fake = _InsClient(errors=[exc])
    assert _save(fake, dict(_REC)) == "failed"
    assert len(fake.calls) == 1


def test_non_missing_error_naming_idempotency_key_fails_with_no_keyless_insert():
    fake = _InsClient(errors=[Exception("invalid input syntax for type uuid: idempotency_key")])
    assert _save(fake, dict(_REC)) == "failed"
    assert len(fake.calls) == 1


def test_missing_broker_txn_id_column_is_dropped_and_saved():
    fake = _InsClient(errors=[_missing("broker_txn_id")])
    assert _save(fake, dict(_REC)) == "saved"
    assert len(fake.calls) == 2
    assert "broker_txn_id" not in fake.calls[1]
    assert fake.calls[1]["idempotency_key"] == "k-1"          # only the named column went


@pytest.mark.parametrize("text", [
    "{'code': 'PGRST204', 'message': \"Could not find the 'broker_txn_id' column of 'trades' in the schema cache\"}",
    '{\'code\': \'42703\', \'message\': \'column "broker_txn_id" of relation "trades" does not exist\'}',
])
def test_a_real_missing_key_column_error_lets_that_key_drop(text):
    fake = _InsClient(errors=[Exception(text)])
    assert _save(fake, dict(_REC)) == "saved"
    assert "broker_txn_id" not in fake.calls[1]
    assert fake.calls[1]["idempotency_key"] == "k-1"


@pytest.mark.parametrize("text", [
    # a marker plus the key named only in a hint / failing-row detail
    "PGRST204: Could not find the 'lesson_cat' column of 'trades' in the schema cache. "
    "Perhaps you meant broker_txn_id",
    'column "foo" of relation "trades" does not exist; Failing row contains (broker_txn_id=snap-1)',
    "PGRST204: broker_txn_id",
])
def test_a_key_named_outside_the_missing_column_phrase_never_drops(text):
    fake = _InsClient(errors=[Exception(text)])
    assert _save(fake, dict(_REC)) == "failed"
    assert len(fake.calls) == 1                                 # no keyless insert


def test_a_retry_error_that_is_the_broker_txn_id_unique_violation_is_already_logged():
    dup = Exception('duplicate key value violates unique constraint "trades_broker_txn_id_unique"')
    fake = _InsClient(errors=[_missing("fill_time_typed"), dup])
    assert _save(fake, dict(_REC)) == "already_logged"
    assert len(fake.calls) == 2                                # no keyless third insert


def test_a_retry_error_that_is_the_idempotency_unique_violation_is_saved():
    dup = Exception('duplicate key value violates unique constraint "trades_idempotency_key_unique"')
    fake = _InsClient(errors=[_missing("fill_time_typed"), dup])
    assert _save(fake, dict(_REC)) == "saved"
    assert len(fake.calls) == 2


def test_a_retry_error_naming_nothing_new_fails():
    fake = _InsClient(errors=[_missing("fill_time_typed"), Exception("connection reset")])
    assert _save(fake, dict(_REC)) == "failed"
    assert len(fake.calls) == 2


def test_a_retry_error_naming_a_non_missing_key_error_fails():
    fake = _InsClient(errors=[_missing("fill_time_typed"),
                              Exception("value too long for broker_txn_id")])
    assert _save(fake, dict(_REC)) == "failed"
    assert len(fake.calls) == 2


def test_retry_count_is_bounded_when_the_same_dropped_column_keeps_being_named():
    fake = _InsClient(always=_missing("fill_time_typed"))
    assert _save(fake, dict(_REC)) == "failed"
    # the second error names nothing new, so it stops after exactly one retry
    assert len(fake.calls) == 2


def test_retry_count_never_exceeds_the_optional_column_count():
    """A record carrying every optional column, each error naming the next one."""
    cols = ("thesis_source", "decision_context", "premortem_case_against",
            "premortem_commitment", "premortem_trigger_price",
            "premortem_trigger_direction", "lesson_category", "idempotency_key",
            "broker_txn_id", "situational_category", "asset_type", "fill_time_typed")
    rec = {"ticker": "AAPL", "action": "BUY", **{c: "x" for c in cols}}
    fake = _InsClient(errors=[_missing(c) for c in cols] + [_missing(cols[0])] * 5)
    out = _save(fake, rec)
    # every one of the 12 errors names one new column: 1 insert + 12 retries, and
    # the 13th call's error (cols[0] again, already dropped) ends it as failed
    assert len(fake.calls) == 1 + len(cols)
    assert out == "failed"


def test_unrelated_non_optional_error_still_fails_in_one_call():
    fake = _InsClient(errors=[Exception("connection reset")])
    assert _save(fake, dict(_REC)) == "failed"
    assert len(fake.calls) == 1


# ── 2. ZeroRowWriterTrue ─────────────────────────────────────────────────────

class _UpdBuilder:
    def __init__(self, client):
        self._c = client
        self._mode = "select"

    def select(self, *_a, **_k):
        self._mode = "select"
        return self

    def update(self, payload):
        self._mode = "update"
        self._c.updates.append(dict(payload))
        return self

    def eq(self, *_a):
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, *_a):
        return self

    def execute(self):
        return _Res(self._c.update_data if self._mode == "update" else self._c.select_data)


class _UpdClient:
    def __init__(self, update_data=None, select_data=None):
        self.update_data = update_data
        self.select_data = select_data
        self.updates: list[dict] = []

    def table(self, _name):
        return _UpdBuilder(self)


_WRITERS = [
    ("update_trade_realized_pnl", (5, 1.5)),
    ("update_user_thesis", ("AAPL", "a thesis")),
    ("mark_snaptrade_pending_import_logged", (5,)),
    ("dismiss_snaptrade_pending_import", (5,)),
    ("update_analyst_coverage_price", (5, 12.3)),
]


def _call_writer(name, args, update_data):
    db._CLIENT = _UpdClient(update_data=update_data, select_data=[{"id": 7}])
    try:
        return getattr(db, name)(*args)
    finally:
        db._CLIENT = None


@pytest.mark.parametrize("name,args", _WRITERS)
@pytest.mark.parametrize("data", [[], None])
def test_a_zero_row_update_is_not_a_write(name, args, data):
    assert _call_writer(name, args, data) is False


@pytest.mark.parametrize("name,args", _WRITERS)
def test_a_one_row_update_is_a_write(name, args):
    assert _call_writer(name, args, [{"id": 5}]) is True


def test_update_user_thesis_with_no_buy_row_is_still_false():
    db._CLIENT = _UpdClient(update_data=[{"id": 7}], select_data=[])
    try:
        assert db.update_user_thesis("AAPL", "t") is False
    finally:
        db._CLIENT = None


# ── 3a. load_unmatured_model_predictions: paged ──────────────────────────────

class _PagedBuilder:
    def __init__(self, rows, fail_from=None):
        self._rows, self._fail_from, self._range = rows, fail_from, None

    def select(self, *_a, **_k):
        return self

    def is_(self, *_a, **_k):
        return self

    def eq(self, *_a, **_k):
        return self

    def order(self, *_a, **_k):
        return self

    def range(self, start, end):
        self._range = (start, end)
        return self

    def execute(self):
        start, end = self._range
        if self._fail_from is not None and start >= self._fail_from:
            raise RuntimeError("page failure")
        return _Res(self._rows[start:end + 1])


class _PagedClient:
    def __init__(self, rows, fail_from=None):
        self._rows, self._fail_from = rows, fail_from
        self.ranges: list = []

    def table(self, _name):
        return _PagedBuilder(self._rows, self._fail_from)


def test_unmatured_predictions_two_pages_return_every_row(monkeypatch):
    monkeypatch.setattr(db, "_MODEL_PREDICTIONS_PAGE_SIZE", 2)
    rows = [{"id": i, "ticker": f"T{i}"} for i in range(5)]
    monkeypatch.setattr(db, "_client", lambda: _PagedClient(rows))
    out = db.load_unmatured_model_predictions("vol_forecast_ewma")
    assert list(out["id"]) == [0, 1, 2, 3, 4]


def test_unmatured_predictions_failure_on_page_two_is_none(monkeypatch):
    monkeypatch.setattr(db, "_MODEL_PREDICTIONS_PAGE_SIZE", 2)
    rows = [{"id": i, "ticker": f"T{i}"} for i in range(5)]
    monkeypatch.setattr(db, "_client", lambda: _PagedClient(rows, fail_from=2))
    assert db.load_unmatured_model_predictions() is None


def test_unmatured_predictions_empty_keeps_the_columns(monkeypatch):
    monkeypatch.setattr(db, "_client", lambda: _PagedClient([]))
    out = db.load_unmatured_model_predictions()
    assert out is not None and out.empty
    assert list(out.columns) == db._MODEL_PREDICTIONS_COLS


# ── 3b. save_exit_signals_batch pre-read: paged ──────────────────────────────

class _ExitSelect:
    def __init__(self, store, fail_from):
        self._store, self._fail_from = store, fail_from
        self._f, self._range = {}, None

    def in_(self, col, values):
        self._f[col] = {str(v) for v in values}
        return self

    def order(self, *_a, **_k):
        return self

    def range(self, start, end):
        self._range = (start, end)
        return self

    def execute(self):
        start, end = self._range
        if self._fail_from is not None and start >= self._fail_from:
            raise RuntimeError("page failure")
        rows = [dict(r) for r in self._store
                if all(str(r.get(c)) in v for c, v in self._f.items())]
        return _Res(rows[start:end + 1])


class _ExitUpsert:
    def __init__(self, sink, records):
        self._sink, self._records = sink, records

    def execute(self):
        self._sink.extend(dict(r) for r in self._records)
        return _Res([])


class _ExitTable:
    def __init__(self, client):
        self._c = client

    def select(self, _cols):
        return _ExitSelect(self._c.existing, self._c.fail_from)

    def upsert(self, records, on_conflict=None):
        return _ExitUpsert(self._c.upserted, records)


class _ExitClient:
    def __init__(self, existing, fail_from=None):
        self.existing, self.fail_from, self.upserted = existing, fail_from, []

    def table(self, _name):
        return _ExitTable(self)


def _existing(n):
    return [{"ticker": f"T{i}", "signal_date": "2026-08-05", "signal_type": "TRIM",
             "price_at_signal": 100.0 + i} for i in range(n)]


def _incoming(ticker):
    return {"ticker": ticker, "signal_date": "2026-08-05", "signal_type": "TRIM",
            "price_at_signal": None, "composite_score": None, "dd_from_peak_pct": None,
            "pnl_pct": None, "below_ma_count": None, "rel_strength": None}


def test_exit_signals_preread_reads_every_page_so_the_merge_sees_a_late_row(monkeypatch):
    monkeypatch.setattr(db, "_EXIT_SIGNALS_PAGE_SIZE", 2)
    fake = _ExitClient(_existing(5))
    db._CLIENT = fake
    batch = [_incoming(f"T{i}") for i in range(5)]       # the filter matches all 5 rows
    assert db.save_exit_signals_batch(batch) is True
    by = {r["ticker"]: r for r in fake.upserted}
    assert by["T4"]["price_at_signal"] == 104.0          # row 5 sits on page 3: still merged
    assert by["T0"]["price_at_signal"] == 100.0


def test_exit_signals_preread_failure_on_page_two_skips_the_merge(monkeypatch):
    monkeypatch.setattr(db, "_EXIT_SIGNALS_PAGE_SIZE", 2)
    fake = _ExitClient(_existing(5), fail_from=2)
    db._CLIENT = fake
    with pytest.warns(UserWarning, match="pre-read merge skipped"):
        ok = db.save_exit_signals_batch([_incoming(f"T{i}") for i in range(5)])
    assert ok is True                                                  # the upsert itself ran
    assert all(r["price_at_signal"] is None for r in fake.upserted)    # merge skipped, as-is


# ── 4. RbAsset: recalculate_from_trades returns an Asset Type column ─────────

_COLS = ["Ticker", "Shares", "Avg Cost ($)", "Asset Type"]


def _trades(rows, with_asset_type=True):
    recs = []
    for i, (tk, action, sh, px, at) in enumerate(rows, start=1):
        r = {"id": i, "ticker": tk, "action": action, "shares": sh, "price": px,
             "traded_at": f"2026-08-{i:02d}T15:00:00+00:00",
             "realized_pnl": None, "cost_basis": None}
        if with_asset_type:
            r["asset_type"] = at
        recs.append(r)
    return pd.DataFrame(recs)


def _by_ticker(res):
    df = res["holdings_df"]
    return dict(zip(df["Ticker"], df["Asset Type"]))


def test_etf_ticker_with_an_etf_trade_row_is_etf():
    res = db.recalculate_from_trades(_trades([("SPY", "BUY", 2, 500.0, "etf")]))
    assert list(res["holdings_df"].columns) == _COLS
    assert _by_ticker(res) == {"SPY": "etf"}


def test_no_asset_type_column_reads_stock():
    res = db.recalculate_from_trades(
        _trades([("SPY", "BUY", 2, 500.0, None)], with_asset_type=False))
    assert _by_ticker(res) == {"SPY": "stock"}


def test_mixed_tickers():
    res = db.recalculate_from_trades(_trades([
        ("AAPL", "BUY", 1, 100.0, "stock"),
        ("SPY", "BUY", 2, 500.0, "etf"),
        ("MSFT", "BUY", 3, 300.0, None),
    ]))
    assert _by_ticker(res) == {"AAPL": "stock", "SPY": "etf", "MSFT": "stock"}


def test_any_row_naming_the_ticker_counts_even_a_later_sell_or_a_skipped_row():
    res = db.recalculate_from_trades(_trades([
        ("QQQ", "BUY", 5, 400.0, "stock"),        # legacy row, no etf tag
        ("QQQ", "SELL", 1, 410.0, "etf"),          # a later row says etf
        ("VTI", "BUY", 4, 250.0, "stock"),
        ("VTI", "SELL", 0, 0.0, "etf"),            # skipped by the share/price guard
    ]))
    assert _by_ticker(res) == {"QQQ": "etf", "VTI": "etf"}


def test_empty_frame_has_the_four_columns():
    for empty in (None, pd.DataFrame()):
        res = db.recalculate_from_trades(empty)
        assert list(res["holdings_df"].columns) == _COLS
        assert res["holdings_df"].empty


def test_a_fully_sold_ticker_is_not_in_the_frame_and_columns_hold():
    res = db.recalculate_from_trades(_trades([
        ("SPY", "BUY", 2, 500.0, "etf"), ("SPY", "SELL", 2, 510.0, "etf")]))
    assert res["holdings_df"].empty
    assert list(res["holdings_df"].columns) == _COLS


def test_save_holdings_reads_the_rebuilt_asset_type(monkeypatch):
    """The consumer end: save_holdings keeps the replay's 'etf' rather than
    normalising a missing value to 'stock'."""
    captured = {}

    class _Up:
        def __init__(self, recs):
            captured["recs"] = recs

        def execute(self):
            return _Res([])

    class _Tbl:
        def upsert(self, recs, on_conflict=None):
            return _Up(recs)

        def delete(self):
            return self

        @property
        def not_(self):
            return self

        def in_(self, *_a, **_k):
            return self

        def neq(self, *_a, **_k):
            return self

        def execute(self):
            return _Res([])

    class _Cl:
        def table(self, _n):
            return _Tbl()

    res = db.recalculate_from_trades(_trades([("SPY", "BUY", 2, 500.0, "etf")]))
    db._CLIENT = _Cl()
    try:
        db.save_holdings(res["holdings_df"])
    finally:
        db._CLIENT = None
    assert [r["asset_type"] for r in captured["recs"]] == ["etf"]


# ── the pager refuses a non-list page (B3 C1 hook OOM, 2026-12-13) ─────────────

def test_read_all_pages_fails_fast_on_a_non_list_page():
    """A MagicMock client's page is truthy, iterates empty and has len 0, so before
    this guard `_read_all_pages` ran all 10,000 pages (1.5 GB, 25 s per call) and the
    commit hook's workers ran out of memory."""
    from unittest.mock import MagicMock
    calls = {"n": 0}

    def _build():
        calls["n"] += 1
        return MagicMock()

    with pytest.raises(TypeError):
        db._read_all_pages(_build, 1000)
    assert calls["n"] == 1                       # one page, not 10,000


def test_paged_readers_under_a_magicmock_client_return_fast():
    from unittest.mock import MagicMock
    db._CLIENT = MagicMock()
    try:
        assert db.load_unmatured_model_predictions() is None      # failed read, not "none pending"
        with pytest.warns(UserWarning, match="pre-read merge skipped"):
            db.save_exit_signals_batch(
                [{"ticker": "AAPL", "signal_date": "2026-12-11", "signal_type": "EXIT"}])
    finally:
        db._CLIENT = None

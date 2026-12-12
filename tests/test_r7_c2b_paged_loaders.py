"""R7 C2b (TrPage f/u (2) + (4)): the growing loaders read every page through
`db._read_all_pages`, ordered by a UNIQUE key, each keeping its own failure
value (a failed page is the loader's failure value, never a partial list).
rec_events dedupes on its composite primary key."""
import pandas as pd
import pytest

from stock_analyzer import db

N = 2500   # three pages of 1,000 (1,000 + 1,000 + 500)


class _Resp:
    def __init__(self, data):
        self.data = data


class _Builder:
    """Pass-through filters; records `.order()` calls; `.range(a, b)` +
    `.execute()` serve rows[a : b + 1] and can fail on the Nth range call."""

    def __init__(self, rows, calls, orders, fail_on_call):
        self._rows, self._calls, self._orders = rows, calls, orders
        self._fail_on_call = fail_on_call
        self._range = None

    def _self(self, *a, **k):
        return self

    select = eq = gte = lte = _self

    def order(self, col, desc=False):
        self._orders.append((col, bool(desc)))
        return self

    def range(self, a, b):
        self._range = (a, b)
        self._calls.append((a, b))
        return self

    def execute(self):
        if self._range is None:
            # An unpaged read would land here: serve a server-capped 1,000.
            return _Resp(self._rows[:1000])
        if self._fail_on_call is not None and len(self._calls) == self._fail_on_call:
            raise RuntimeError("boom")
        a, b = self._range
        return _Resp(self._rows[a: b + 1])


class _Client:
    def __init__(self, tables, fail_on_call=None):
        self._tables = tables
        self._fail_on_call = fail_on_call
        self.calls: list = []
        self.orders: list = []

    def table(self, name):
        self.orders.clear()   # one query chain per read; keep the latest
        return _Builder(self._tables.get(name, []), self.calls, self.orders,
                        self._fail_on_call)


def _install(monkeypatch, client):
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_client", lambda: client)


def _thesis_rows(n=N):
    return [{"id": f"id-{i:05d}", "ticker": "AAA", "trade_date": "2026-01-01",
             "reviewed_at": f"2026-01-01T00:00:{i % 60:02d}", "status": "HOLDING",
             "summary": "s", "inputs_hash": "h", "created_at": None,
             "evidence_snapshot": None} for i in range(n)]


def _dated_rows(n=N):
    return [{"snapshot_date": f"d{i:05d}", "v": i} for i in range(n)]


def _flow_rows(n=N):
    return [{"id": i, "flow_date": f"d{i:05d}", "flow_type": "deposit",
             "amount": float(i), "note": None, "snaptrade_txn_id": None,
             "created_at": None} for i in range(n)]


def _income_rows(n=N):
    return [{"id": i, "event_type": "dividend", "ticker": "AAA", "amount": 1.0,
             "event_date": f"d{i:05d}"} for i in range(n)]


def _rec_rows(n=N):
    return [{"rec_type": "rebal_trim", "ticker": f"T{i:05d}",
             "fired_date": "2026-01-01", "source": "cron"} for i in range(n)]


# ── every routed loader returns all 2,500 rows, in order ─────────────────────

def test_load_thesis_reviews_returns_all_rows_in_order(monkeypatch):
    rows = _thesis_rows()
    c = _Client({"thesis_reviews": rows})
    _install(monkeypatch, c)
    df = db.load_thesis_reviews()
    assert df["id"].tolist() == [r["id"] for r in rows]
    assert c.calls[0] == (0, 999) and len(c.calls) == 4


def test_load_thesis_reviews_or_none_returns_all_rows_in_order(monkeypatch):
    rows = _thesis_rows()
    c = _Client({"thesis_reviews": rows})
    _install(monkeypatch, c)
    df = db.load_thesis_reviews_or_none()
    assert df["id"].tolist() == [r["id"] for r in rows]
    df2 = db.load_thesis_reviews_or_none("aaa")     # filtered path still pages
    assert len(df2) == N


def test_load_account_daily_snapshots_returns_all_rows_in_order(monkeypatch):
    rows = _dated_rows()
    _install(monkeypatch, _Client({"account_daily_snapshots": rows}))
    df = db.load_account_daily_snapshots("2026-01-01", "2026-12-31")
    assert df["snapshot_date"].tolist() == [r["snapshot_date"] for r in rows]


def test_load_portfolio_risk_snapshots_returns_all_rows_in_order(monkeypatch):
    rows = _dated_rows()
    _install(monkeypatch, _Client({"portfolio_risk_snapshots": rows}))
    df = db.load_portfolio_risk_snapshots()
    assert df["snapshot_date"].tolist() == [r["snapshot_date"] for r in rows]


def test_load_account_flows_returns_all_rows_in_order(monkeypatch):
    rows = _flow_rows()
    _install(monkeypatch, _Client({"account_flows": rows}))
    out = db.load_account_flows()
    assert [r["id"] for r in out] == list(range(N))
    assert set(out[0]) == {"id", "flow_date", "flow_type", "amount", "note"}


def test_load_account_flows_for_dedup_check_returns_all_rows(monkeypatch):
    rows = _flow_rows()
    _install(monkeypatch, _Client({"account_flows": rows}))
    out = db.load_account_flows_for_dedup_check()
    assert [r["id"] for r in out] == list(range(N))
    assert "snaptrade_txn_id" in out[0]


def test_load_snaptrade_income_events_returns_all_rows_in_order(monkeypatch):
    rows = _income_rows()
    _install(monkeypatch, _Client({"snaptrade_income_events": rows}))
    out = db.load_snaptrade_income_events("2026-01-01")
    assert [r["id"] for r in out] == list(range(N))


def test_load_snaptrade_income_events_or_none_returns_all_rows(monkeypatch):
    rows = _income_rows()
    _install(monkeypatch, _Client({"snaptrade_income_events": rows}))
    out = db.load_snaptrade_income_events_or_none()
    assert [r["id"] for r in out] == list(range(N))


def test_load_rec_events_returns_all_rows(monkeypatch):
    rows = _rec_rows()
    _install(monkeypatch, _Client({"rec_events": rows}))
    out = db.load_rec_events()
    assert out == rows


# ── unique ORDER BY (the table's unique key is the final tie-break) ──────────

@pytest.mark.parametrize("table,call,expected", [
    ("thesis_reviews", lambda: db.load_thesis_reviews(),
     [("reviewed_at", True), ("id", True)]),
    ("thesis_reviews", lambda: db.load_thesis_reviews_or_none("AAA"),
     [("reviewed_at", True), ("id", True)]),
    ("account_daily_snapshots", lambda: db.load_account_daily_snapshots(),
     [("snapshot_date", False)]),                   # snapshot_date IS the PK
    ("portfolio_risk_snapshots", lambda: db.load_portfolio_risk_snapshots(),
     [("snapshot_date", False)]),                   # snapshot_date IS the PK
    ("account_flows", lambda: db.load_account_flows(),
     [("flow_date", False), ("id", False)]),
    ("account_flows", lambda: db.load_account_flows_for_dedup_check(),
     [("flow_date", False), ("id", False)]),
    ("snaptrade_income_events", lambda: db.load_snaptrade_income_events(),
     [("event_date", False), ("id", False)]),
    ("rec_events", lambda: db.load_rec_events(),
     [("fired_date", False), ("ticker", False), ("rec_type", False),
      ("source", False)]),                          # the full composite PK
])
def test_order_by_ends_on_the_unique_key(monkeypatch, table, call, expected):
    c = _Client({table: [{"id": 1, "snapshot_date": "d", "flow_date": "d",
                          "event_date": "d", "reviewed_at": "d"}]})
    _install(monkeypatch, c)
    call()
    assert c.orders == expected


# ── composite dedupe: rec_events (TrPage f/u 4) ──────────────────────────────

def test_rec_events_duplicate_across_a_page_boundary_is_returned_once(monkeypatch):
    rows = _rec_rows(2500)
    # a row written mid-read shifts the offsets: page 2 repeats page 1's last row
    shifted = rows[:1000] + [rows[999]] + rows[1000:]
    _install(monkeypatch, _Client({"rec_events": shifted}))
    out = db.load_rec_events()
    assert out == rows


def test_rec_events_distinct_keys_differing_in_one_part_are_all_kept(monkeypatch):
    a = {"rec_type": "rebal_trim", "ticker": "AAA", "fired_date": "2026-01-01",
         "source": "cron"}
    rows = [a, {**a, "source": "app"}, {**a, "rec_type": "beta_trim"},
            {**a, "fired_date": "2026-01-02"}, {**a, "ticker": "BBB"}]
    _install(monkeypatch, _Client({"rec_events": rows}))
    assert db.load_rec_events() == rows


def test_single_column_dedupe_callers_unchanged(monkeypatch):
    # income events + flows dedupe on "id"; the helper's str key is unchanged
    dup = [{"id": 1, "event_date": "d1"}, {"id": 1, "event_date": "d1"},
           {"id": 2, "event_date": "d2"}]
    _install(monkeypatch, _Client({"snaptrade_income_events": dup}))
    assert [r["id"] for r in db.load_snaptrade_income_events()] == [1, 2]
    assert [r["id"] for r in db._read_all_pages(
        lambda: _Builder(dup, [], [], None), 10)] == [1, 2]
    assert len(db._read_all_pages(
        lambda: _Builder(dup, [], [], None), 10, dedupe_key=None)) == 3


# ── a failed page is the loader's failure value, never a partial list ────────

def _failing(monkeypatch, table, rows):
    # call 2 = the second page (page 1 succeeds); the call counter lives on the
    # client, so each loader call under test needs its own _failing() client
    _install(monkeypatch, _Client({table: rows}, fail_on_call=2))


def test_failed_second_page_thesis_reviews(monkeypatch):
    _failing(monkeypatch, "thesis_reviews", _thesis_rows())
    df = db.load_thesis_reviews()
    assert isinstance(df, pd.DataFrame) and df.empty        # empty-frame contract
    assert list(df.columns) == db._THESIS_REVIEW_COLS
    _failing(monkeypatch, "thesis_reviews", _thesis_rows())  # fresh call counter
    assert db.load_thesis_reviews_or_none() is None          # None contract
    _failing(monkeypatch, "thesis_reviews", _thesis_rows())
    assert db.load_thesis_reviews_or_none("AAA") is None


def test_failed_second_page_account_and_risk_snapshots_are_none(monkeypatch):
    _failing(monkeypatch, "account_daily_snapshots", _dated_rows())
    assert db.load_account_daily_snapshots() is None
    _failing(monkeypatch, "portfolio_risk_snapshots", _dated_rows())
    assert db.load_portfolio_risk_snapshots() is None


def test_failed_second_page_account_flows(monkeypatch):
    _failing(monkeypatch, "account_flows", _flow_rows())
    assert db.load_account_flows() == []                     # [] contract
    _failing(monkeypatch, "account_flows", _flow_rows())     # fresh call counter
    assert db.load_account_flows_for_dedup_check() is None   # None contract


def test_failed_second_page_income_events(monkeypatch):
    _failing(monkeypatch, "snaptrade_income_events", _income_rows())
    assert db.load_snaptrade_income_events() == []           # [] contract
    _failing(monkeypatch, "snaptrade_income_events", _income_rows())
    assert db.load_snaptrade_income_events_or_none() is None  # None contract


def test_failed_second_page_rec_events_is_none(monkeypatch):
    _failing(monkeypatch, "rec_events", _rec_rows())
    assert db.load_rec_events() is None


# ── DB offline: unchanged ────────────────────────────────────────────────────

def test_db_offline_returns_each_loaders_existing_value(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: False)
    assert db.load_thesis_reviews().empty
    assert db.load_thesis_reviews_or_none() is None
    assert db.load_account_daily_snapshots() is None
    assert db.load_portfolio_risk_snapshots() is None
    assert db.load_account_flows() == []
    assert db.load_account_flows_for_dedup_check() is None
    assert db.load_snaptrade_income_events() == []
    assert db.load_snaptrade_income_events_or_none() is None
    assert db.load_rec_events() is None


# ── empty table: an empty result, not a failure ──────────────────────────────

def test_empty_tables_keep_their_empty_values(monkeypatch):
    _install(monkeypatch, _Client({}))
    assert db.load_thesis_reviews().empty
    assert db.load_thesis_reviews_or_none().empty
    assert db.load_account_daily_snapshots().empty
    assert db.load_portfolio_risk_snapshots().empty
    assert db.load_account_flows() == []
    assert db.load_account_flows_for_dedup_check() == []
    assert db.load_snaptrade_income_events() == []
    assert db.load_snaptrade_income_events_or_none() == []
    assert db.load_rec_events() == []

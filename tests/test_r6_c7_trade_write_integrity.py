"""R6 C7: trade-journal write integrity (HoldDup, TJDup f/u (1), TJDate C4 f/u (1)).

  1. `db.save_trade_result`: "saved" | "already_logged" (a broker_txn_id unique
     violation ONLY) | "failed"; `db.save_trade` stays a bool wrapper.
  2. `trade_confirm.confirm_outcome`: what a Confirm press does with each result.
  3. `trade_confirm.find_duplicate_entries`: a broker-path entry with NO staged
     txn id no longer skips linked journal rows.
  4. `db.backfill_trade_broker_txn_id`: a 0-row update is not a backfill.
  5. app.py wiring (no test imports app.py: AST pins, BOTH ends): the two Confirm
     handlers call `save_trade_result`, run `confirm_outcome`, and apply holdings
     only under `apply_holdings`; the already-logged branch never touches holdings.
"""
import ast
import copy
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import db, trade_confirm as tc
from tests._ast_cache import parse_file_cached

pytestmark = pytest.mark.fast

_APP = Path(__file__).resolve().parent.parent / "app.py"


# ── a mocked supabase client (same shape as tests/test_db_save_trade.py) ─────

class _Res:
    def __init__(self, data=None):
        self.data = data


class _Builder:
    def __init__(self, client):
        self._c = client

    def insert(self, record):
        self._c.calls.append(dict(record))
        return self

    def update(self, payload):
        self._c.updates.append(dict(payload))
        return self

    def eq(self, *_a):
        return self

    def execute(self):
        n = len(self._c.calls) + len(self._c.updates)
        if self._c.raise_exc is not None and n == self._c.raise_on_call:
            raise self._c.raise_exc
        return _Res(self._c.update_data)


class _Client:
    def __init__(self, raise_exc=None, raise_on_call=1, update_data=None):
        self.calls: list[dict] = []
        self.updates: list[dict] = []
        self.raise_exc = raise_exc
        self.raise_on_call = raise_on_call
        self.update_data = update_data

    def table(self, _name):
        return _Builder(self)


@pytest.fixture(autouse=True)
def _db_on(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    monkeypatch.setattr(db.st, "error", lambda *a, **k: None)
    yield
    db._CLIENT = None


def _run(fake, record, fn="save_trade_result"):
    db._CLIENT = fake
    try:
        return getattr(db, fn)(record)
    finally:
        db._CLIENT = None


_REC = {"ticker": "AAPL", "action": "BUY", "shares": 1.0, "price": 10.0,
        "broker_txn_id": "snap-1", "idempotency_key": "k-1"}


# ── 1. save_trade_result ─────────────────────────────────────────────────────

def test_normal_insert_is_saved():
    fake = _Client()
    assert _run(fake, dict(_REC)) == "saved"
    assert len(fake.calls) == 1


def test_broker_txn_id_constraint_violation_is_already_logged_with_no_retry():
    exc = Exception('duplicate key value violates unique constraint "trades_broker_txn_id_unique"')
    fake = _Client(raise_exc=exc)
    assert _run(fake, dict(_REC)) == "already_logged"
    assert len(fake.calls) == 1       # no drop-and-retry: it must never insert a keyless twin


def test_broker_txn_id_duplicate_by_column_text_is_already_logged():
    exc = Exception("23505: Key (broker_txn_id)=(snap-1) already exists. duplicate key")
    fake = _Client(raise_exc=exc)
    assert _run(fake, dict(_REC)) == "already_logged"
    assert len(fake.calls) == 1


def test_idempotency_key_duplicate_stays_saved():
    exc = Exception('duplicate key value violates unique constraint "trades_idempotency_key_unique"')
    fake = _Client(raise_exc=exc)
    assert _run(fake, dict(_REC)) == "saved"
    assert len(fake.calls) == 1


def test_idempotency_key_duplicate_by_column_text_stays_saved():
    exc = Exception("23505 duplicate key: Key (idempotency_key)=(k-1) already exists")
    fake = _Client(raise_exc=exc)
    assert _run(fake, dict(_REC)) == "saved"


def test_other_unique_violation_is_failed():
    exc = Exception('duplicate key value violates unique constraint "some_other_constraint"')
    fake = _Client(raise_exc=exc)
    assert _run(fake, dict(_REC)) == "failed"


def test_plain_error_is_failed():
    fake = _Client(raise_exc=Exception("connection reset"))
    assert _run(fake, dict(_REC)) == "failed"


def test_optional_column_retry_still_works_and_is_saved():
    exc = Exception("Could not find the 'fill_time_typed' column of 'trades' in the schema cache")
    fake = _Client(raise_exc=exc)
    rec = dict(_REC, fill_time_typed=False)
    assert _run(fake, rec) == "saved"
    assert len(fake.calls) == 2
    assert "broker_txn_id" in fake.calls[1]          # B3 C1: drops only the named column
    assert "fill_time_typed" not in fake.calls[1]


def test_retry_that_also_fails_is_failed():
    exc = Exception("Could not find the 'fill_time_typed' column of 'trades' in the schema cache")
    fake = _Client()
    n = {"i": 0}

    class _B(_Builder):
        def execute(self):
            n["i"] += 1
            raise exc if n["i"] == 1 else Exception("second failure")

    fake.table = lambda _n: _B(fake)
    assert _run(fake, dict(_REC, fill_time_typed=False)) == "failed"


def test_readonly_and_no_db_are_failed(monkeypatch):
    monkeypatch.setattr(db, "is_readonly", lambda: True)
    assert _run(_Client(), dict(_REC)) == "failed"
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    monkeypatch.setattr(db, "has_db", lambda: False)
    assert _run(_Client(), dict(_REC)) == "failed"


@pytest.mark.parametrize("exc,expected", [
    (None, True),
    (Exception('violates unique constraint "trades_broker_txn_id_unique"'), True),
    (Exception('violates unique constraint "trades_idempotency_key_unique"'), True),
    (Exception("boom"), False),
])
def test_save_trade_stays_a_bool_wrapper(exc, expected):
    fake = _Client(raise_exc=exc)
    out = _run(fake, dict(_REC), fn="save_trade")
    assert out is expected


# ── 2. confirm_outcome ───────────────────────────────────────────────────────

_NOTICE = ("This Robinhood fill is already in the journal — nothing saved, "
           "holdings unchanged")


@pytest.mark.parametrize("result,has_db,expected", [
    ("saved", True, {"apply_holdings": True, "flip_pending": True, "notice": None}),
    ("saved", False, {"apply_holdings": True, "flip_pending": True, "notice": None}),
    ("failed", False, {"apply_holdings": True, "flip_pending": True, "notice": None}),
    ("already_logged", True,
     {"apply_holdings": False, "flip_pending": True, "notice": _NOTICE}),
    ("failed", True, {"apply_holdings": False, "flip_pending": False, "notice": None}),
    ("something_new", True, {"apply_holdings": False, "flip_pending": False, "notice": None}),
    (None, True, {"apply_holdings": False, "flip_pending": False, "notice": None}),
    (True, True, {"apply_holdings": False, "flip_pending": False, "notice": None}),
])
def test_confirm_outcome_table(result, has_db, expected):
    assert tc.confirm_outcome(result, has_db) == expected


def test_the_notice_text_is_exact():
    assert tc.NOTICE_ALREADY_LOGGED == _NOTICE


def test_every_result_the_db_returns_is_a_branch_of_confirm_outcome():
    """Producer end: feed what save_trade_result really returns into the decision."""
    exc_b = Exception('violates unique constraint "trades_broker_txn_id_unique"')
    got = {
        "saved": _run(_Client(), dict(_REC)),
        "already_logged": _run(_Client(raise_exc=exc_b), dict(_REC)),
        "failed": _run(_Client(raise_exc=Exception("boom")), dict(_REC)),
    }
    assert got == {"saved": "saved", "already_logged": "already_logged", "failed": "failed"}
    assert tc.confirm_outcome(got["saved"], True)["apply_holdings"] is True
    assert tc.confirm_outcome(got["already_logged"], True)["apply_holdings"] is False
    assert tc.confirm_outcome(got["already_logged"], True)["notice"] is not None
    assert tc.confirm_outcome(got["failed"], True)["apply_holdings"] is False


# ── 3. TJDup f/u (1): broker path without a staged txn id ────────────────────

def _journal(**row):
    base = {"id": 7, "ticker": "CSCO", "action": "BUY", "shares": 3.0, "price": 102.0,
            "traded_at": "2026-11-04T21:00:00+00:00", "broker_txn_id": "T-OLD",
            "trigger_type": "MANUAL"}
    base.update(row)
    return pd.DataFrame([base])


_NEW = {"ticker": "CSCO", "action": "BUY", "shares": 3.0, "price": 102.0,
        "traded_at": "2026-11-04T21:00:00+00:00"}


def test_broker_path_with_no_staged_txn_id_still_compares_linked_rows():
    """Before: `broker_path and txn_row is not None` skipped every linked row, so a
    broker-path entry that carried no txn id compared with nothing and a duplicate
    of a linked row passed unflagged."""
    r = tc.find_duplicate_entries(dict(_NEW), _journal(), broker_path=True)
    assert [m["kind"] for m in r["matches"]] == [tc.KIND_SAME_PRICE]
    assert r["matches"][0]["linked"] is True


def test_broker_path_with_a_staged_txn_id_still_skips_a_different_linked_fill():
    r = tc.find_duplicate_entries(dict(_NEW, broker_txn_id="T-NEW"), _journal(),
                                  broker_path=True)
    assert r["matches"] == [] and r["hard"] == []


def test_broker_path_same_txn_id_is_still_hard():
    r = tc.find_duplicate_entries(dict(_NEW, broker_txn_id="T-OLD"), _journal(),
                                  broker_path=True)
    assert [h["kind"] for h in r["hard"]] == [tc.KIND_BROKER_TXN]


def test_manual_path_behaviour_unchanged():
    r = tc.find_duplicate_entries(dict(_NEW), _journal(), broker_path=False)
    assert [m["kind"] for m in r["matches"]] == [tc.KIND_SAME_PRICE]


# ── 4. backfill_trade_broker_txn_id ──────────────────────────────────────────

def test_backfill_zero_rows_is_false():
    fake = _Client(update_data=[])
    db._CLIENT = fake
    try:
        assert db.backfill_trade_broker_txn_id(99, "T-1") is False
    finally:
        db._CLIENT = None
    assert fake.updates == [{"broker_txn_id": "T-1"}]


def test_backfill_none_data_is_false():
    db._CLIENT = _Client(update_data=None)
    try:
        assert db.backfill_trade_broker_txn_id(99, "T-1") is False
    finally:
        db._CLIENT = None


def test_backfill_one_row_is_true():
    db._CLIENT = _Client(update_data=[{"id": 5, "broker_txn_id": "T-1"}])
    try:
        assert db.backfill_trade_broker_txn_id(5, "T-1") is True
    finally:
        db._CLIENT = None


def test_backfill_error_and_readonly_are_false(monkeypatch):
    db._CLIENT = _Client(raise_exc=Exception("boom"), update_data=[{"id": 1}])
    try:
        assert db.backfill_trade_broker_txn_id(1, "T-1") is False
    finally:
        db._CLIENT = None
    monkeypatch.setattr(db, "is_readonly", lambda: True)
    assert db.backfill_trade_broker_txn_id(1, "T-1") is False


# ── 5. app.py wiring (AST, both ends) ────────────────────────────────────────

_TREE = parse_file_cached(_APP)
_SRC = _APP.read_text(encoding="utf-8")


def _call_attr(node):
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def _stmt_lists(tree):
    for n in ast.walk(tree):
        for f in ("body", "orelse", "finalbody"):
            lst = getattr(n, f, None)
            if isinstance(lst, list) and lst and isinstance(lst[0], ast.stmt):
                yield lst


def _handler_stmts(var):
    """The statement list that holds `<var> = db.save_trade_result(...)`."""
    for lst in _stmt_lists(_TREE):
        for i, s in enumerate(lst):
            if (isinstance(s, ast.Assign) and len(s.targets) == 1
                    and isinstance(s.targets[0], ast.Name) and s.targets[0].id == var
                    and _call_attr(s.value) == "save_trade_result"):
                return lst, i
    raise AssertionError(f"{var} = db.save_trade_result(...) not found")


def _names(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def _calls(node, attr):
    return [n for n in ast.walk(node) if _call_attr(n) == attr]


def _out_key_if(s, out_var, key):
    """`if <out_var>["<key>"]:` (the whole test)."""
    return (isinstance(s, ast.If) and isinstance(s.test, ast.Subscript)
            and isinstance(s.test.value, ast.Name) and s.test.value.id == out_var
            and isinstance(s.test.slice, ast.Constant) and s.test.slice.value == key)


@pytest.mark.parametrize("saved,out,side,rec", [
    ("_ps_saved", "_ps_out", "sell", "_pending_sell"),
    ("_pb_saved", "_pb_out", "buy", "_pending_buy"),
])
def test_confirm_handler_branches_on_confirm_outcome(saved, out, side, rec):
    lst, i = _handler_stmts(saved)
    rest = lst[i + 1:]
    # the result feeds confirm_outcome(<saved>, db.has_db())
    outs = [s for s in rest if isinstance(s, ast.Assign)
            and isinstance(s.targets[0], ast.Name) and s.targets[0].id == out
            and _call_attr(s.value) == "confirm_outcome"]
    assert outs, f"{out} = trade_confirm.confirm_outcome(...) missing"
    call = outs[0].value
    assert ast.unparse(call.args[0]) == saved
    assert ast.unparse(call.args[1]) == "db.has_db()"
    j = rest.index(outs[0])
    after = rest[j + 1:]
    # holdings are applied only under apply_holdings (the block that saves holdings)
    apply_ifs = [s for s in after if _out_key_if(s, out, "apply_holdings")]
    assert len(apply_ifs) == 1
    assert _calls(apply_ifs[0], "save_holdings"), "holdings must be saved under apply_holdings"
    # nothing outside that block touches holdings
    for s in after:
        if s is apply_ifs[0]:
            continue
        assert not _calls(s, "save_holdings"), ast.unparse(s)[:80]
        assert "holdings_df" not in ast.unparse(s)
    # the old entry gate (a bare save result / has_db test) is gone
    assert not any(isinstance(s, ast.If) and saved in _names(s.test) for s in rest)
    # the already-logged branch: closes via the helper, then reruns, BEFORE the apply block
    dup_ifs = [s for s in after if isinstance(s, ast.If)
               and "flip_pending" in ast.unparse(s.test) and "apply_holdings" in ast.unparse(s.test)]
    assert len(dup_ifs) == 1
    assert after.index(dup_ifs[0]) < after.index(apply_ifs[0])
    helper = [n for n in ast.walk(dup_ifs[0]) if isinstance(n, ast.Call)
              and isinstance(n.func, ast.Name) and n.func.id == "_tj_close_already_logged"]
    assert len(helper) == 1
    assert ast.unparse(helper[0].args[0]) == repr(side)
    assert ast.unparse(helper[0].args[1]) == rec
    assert ast.unparse(helper[0].args[2]) == f"{out}['notice']"
    assert _calls(dup_ifs[0], "rerun")
    assert not _calls(dup_ifs[0], "save_holdings")


def test_only_the_two_handlers_use_save_trade_result_and_the_rest_keep_save_trade():
    res = [n for n in ast.walk(_TREE) if _call_attr(n) == "save_trade_result"]
    plain = [n for n in ast.walk(_TREE) if _call_attr(n) == "save_trade"]
    assert sorted(ast.unparse(n.args[0]) for n in res) == ["_pending_buy", "_pending_sell"]
    # SPLIT row (at Apply, and its R7 C8 Home retry of the same stored record) + the
    # two import loops: no broker_txn_id in their records
    assert len(plain) == 4
    assert [ast.unparse(n.args[0]) for n in plain].count("_sp_ue['record']") == 1


def test_the_already_logged_helper_never_touches_holdings_and_closes_the_import():
    fn = next(n for n in _TREE.body
              if isinstance(n, ast.FunctionDef) and n.name == "_tj_close_already_logged")
    fn = copy.deepcopy(fn)                     # the parsed tree is shared across tests
    fn.body = fn.body[1:]                      # drop the docstring (it names holdings)
    src = ast.unparse(fn)
    assert "holdings" not in src
    assert not _calls(fn, "save_trade") and not _calls(fn, "save_trade_result")
    assert _calls(fn, "pending_import_to_flip")
    assert _calls(fn, "mark_snaptrade_pending_import_logged")
    assert "_reset_tj_decision_context()" in src
    assert "_tj_confirm_flash" in src


def test_the_flash_is_shown_once_before_the_confirm_cards():
    pop = _SRC.index('st.session_state.pop("_tj_confirm_flash", None)')
    card = _SRC.index('_pending_sell = st.session_state.get("_tj_pending_sell")')
    assert pop < card
    seg = _SRC[pop: pop + 200]
    assert "st.info(_tj_flash)" in seg
    assert "unsafe_allow_html" not in seg

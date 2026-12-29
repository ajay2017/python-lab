"""LenientCashReaders: four app.py readers used the lenient `db.load_account_cash()`, which
folds "read failed" and "no cash row" into None, so a FAILED read was worded as a fact
("No margin debit on file", "Set your cash balance"). They now read the strict
`db.load_account_cash_or_none()` and route a failed read to its own copy.

Pure pieces are tested directly; app.py is pinned as source text (no test imports app.py).
"""
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import account_cash_state as acs
from stock_analyzer import db, margin
from stock_analyzer.beta_repair import leverage_side_effect

pytestmark = pytest.mark.fast

_NOW = pd.Timestamp("2026-12-15 12:00", tz="UTC")
_LIMIT = 7  # arbitrary window for the pure helper; the app passes ACCOUNT_CASH_STALE_DAYS
_APP = (Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")


# ── 1. resolve_basis ─────────────────────────────────────────────────────────

def test_unread_basis_constant():
    assert acs.UNREAD_BASIS == "unread"


@pytest.mark.parametrize("rec", [None, "x", 5, [], 1.5])
def test_a_failed_read_is_unread_never_unlevered(rec):
    assert acs.resolve_basis(10_000.0, rec, _LIMIT, _NOW) == (None, "unread")


def test_no_row_is_unlevered_like_margin():
    assert acs.resolve_basis(10_000.0, {}, _LIMIT, _NOW) == (None, "unlevered")
    assert acs.resolve_basis(10_000.0, {}, _LIMIT, _NOW) == margin.resolve_net_capital(
        10_000.0, {}, _LIMIT, _NOW)


def test_fresh_debit_is_levered_exactly_as_margin():
    rec = {"cash_balance": -2800.55, "note": None, "updated_at": "2026-12-15T11:00:00+00:00"}
    got = acs.resolve_basis(10_000.0, rec, _LIMIT, _NOW)
    assert got == margin.resolve_net_capital(10_000.0, rec, _LIMIT, _NOW)
    assert got[1] == "levered"


def test_positive_balance_is_unlevered():
    rec = {"cash_balance": 500.0, "note": None, "updated_at": "2026-12-15T11:00:00+00:00"}
    got = acs.resolve_basis(10_000.0, rec, _LIMIT, _NOW)
    assert got == margin.resolve_net_capital(10_000.0, rec, _LIMIT, _NOW)
    assert got[1] == "unlevered"


def test_old_debit_is_stale():
    rec = {"cash_balance": -2800.55, "note": None, "updated_at": "2026-11-01T11:00:00+00:00"}
    got = acs.resolve_basis(10_000.0, rec, _LIMIT, _NOW)
    assert got == margin.resolve_net_capital(10_000.0, rec, _LIMIT, _NOW)
    assert got[1] == "stale"


def test_called_matches_margin():
    rec = {"cash_balance": -12_000.0, "note": None, "updated_at": "2026-12-15T11:00:00+00:00"}
    got = acs.resolve_basis(10_000.0, rec, _LIMIT, _NOW)
    assert got == margin.resolve_net_capital(10_000.0, rec, _LIMIT, _NOW)
    assert got[1] == "called"


# ── 2. leverage_side_effect "unread" ─────────────────────────────────────────

def test_leverage_unread_state_has_no_direction():
    r = leverage_side_effect(
        kind="trim", dollars=100, current_beta=1.88, new_beta=1.5,
        gross_book=24_500.0, net_capital=None, basis="unread",
    )
    assert r == {"state": "unread", "kind": "trim"}
    assert "direction" not in r


def test_leverage_unlevered_still_not_levered():
    r = leverage_side_effect(
        kind="trim", dollars=100, current_beta=1.88, new_beta=1.5,
        gross_book=24_500.0, net_capital=None, basis="unlevered",
    )
    assert r["state"] == "not_levered"


# ── 3. save_account_cash refuses non-finite ──────────────────────────────────

class _NoTouchClient:
    def __init__(self):
        self.tables: list = []

    def table(self, name):
        self.tables.append(name)
        raise AssertionError("client must not be touched")


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_save_account_cash_refuses_non_finite(monkeypatch, bad):
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    c = _NoTouchClient()
    db._CLIENT = c
    try:
        assert db.save_account_cash(bad) is False
        assert c.tables == []
    finally:
        db._CLIENT = None


# ── 4. app.py wiring pins ────────────────────────────────────────────────────

def test_only_the_home_reader_keeps_the_lenient_loader():
    # LeverageReadoutStaleCashMix: Home's `_leverage_cache` publish was the last lenient reader;
    # it now relays the leverage limit's own figures, so no page keeps the lenient loader.
    stripped = _APP.replace("`db.load_account_cash()`", "")
    assert stripped.count("db.load_account_cash()") == 0
    assert "_me_db.load_account_cash()" not in _APP


def test_beta_card_called_read_is_strict_and_an_unread_is_no_claim():
    # A4 C1: the beta card's leverage block (the old `_bl_acct_cash` read and its
    # UNREAD_TRIM_CAPTION) is gone with the card's sale. Its one remaining cash reader is the
    # strict `_beta_card_called`: a failed read is basis "unread", which
    # `tuneup_decision.called_from_basis` maps to None (no claim), never "not called".
    assert "_bl_acct_cash" not in _APP and "_bl_effect = leverage_side_effect(" not in _APP
    a = _APP.index("def _beta_card_called(gross_book):")
    b = _APP.index("\ndef ", a + 10)
    block = _APP[a:b]
    assert "db.load_account_cash_or_none()" in block
    assert "db.load_account_cash()" not in block
    assert "account_cash_state.resolve_basis(" in block
    assert "tuneup_decision.called_from_basis(" in block


def test_margin_shock_block_checks_unread_before_unlevered():
    a = _APP.index("_mg_acct = db.load_account_cash_or_none()")
    block = _APP[a:a + 2500]
    i_unread = block.index("_mg_basis == account_cash_state.UNREAD_BASIS")
    i_unlev = block.index('_mg_basis == "unlevered"')
    assert i_unread < i_unlev
    assert "account_cash_state.UNREAD_SHOCK_CAPTION" in block


def test_regime_block_checks_unread_before_set_your_cash():
    a = _APP.index("_rgt_acct = db.load_account_cash_or_none()")
    block = _APP[a:a + 4500]
    i_unread = block.index("account_cash_state.UNREAD_CASH_FLOOR_CAPTION")
    i_set = block.index("Set your cash balance on 💰 Account to see the cash-floor read")
    assert i_unread < i_set


def test_dietz_block_reads_strict_and_uses_unread_basis():
    a = _APP.index("_me_db.load_account_cash_or_none()")
    block = _APP[a:a + 2500]
    assert "account_cash_state.UNREAD_DIETZ_BASIS" in block


# ── 5. wording ───────────────────────────────────────────────────────────────

_CAPTIONS = [
    acs.UNREAD_TRIM_CAPTION if hasattr(acs, "UNREAD_TRIM_CAPTION") else None,
    acs.UNREAD_SHOCK_CAPTION if hasattr(acs, "UNREAD_SHOCK_CAPTION") else None,
    acs.UNREAD_CASH_FLOOR_CAPTION if hasattr(acs, "UNREAD_CASH_FLOOR_CAPTION") else None,
    acs.UNREAD_DIETZ_BASIS if hasattr(acs, "UNREAD_DIETZ_BASIS") else None,
]


def test_all_four_captions_exist():
    assert all(isinstance(c, str) and c for c in _CAPTIONS)


@pytest.mark.parametrize("cap", [c for c in _CAPTIONS if c])
def test_unread_captions_make_no_false_claim_and_no_markup_hazard(cap):
    for banned in ("No margin debit", "Set your cash", "$", "**"):
        assert banned not in cap
    assert "couldn't be read" in cap

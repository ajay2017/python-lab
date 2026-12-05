"""R1-B B5 (AccountCashTwoState): the 💰 Account page tells an unread cash record from an unset one."""
from pathlib import Path

import pytest

from stock_analyzer import account_cash_state as acs

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("rec,expected", [
    (None, "unread"),
    ({}, "unset"),
    ({"cash_balance": 0.0, "note": None, "updated_at": None}, "set"),
    ({"cash_balance": -500.0}, "set"),
    ("x", "unread"),
    ([], "unread"),
    (0, "unread"),
])
def test_state_table(rec, expected):
    assert acs.state(rec) == expected


def test_unread_warning_text_is_pinned():
    assert acs.UNREAD_WARNING == (
        "💰 Your account cash couldn't be read just now, so the whole-account figures below "
        "aren't shown. Refresh the page; this isn't the same as no cash being set."
    )


def _account_block() -> str:
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    i = src.index("_acct_raw = db.load_account_cash_or_none()")
    j = src.index("# ── Growth & Contributions (account-baseline v2)", i)
    return src[i:j]


def test_account_page_uses_the_strict_loader_and_the_state_helper():
    blk = _account_block()
    assert "account_cash_state.state(_acct_raw)" in blk
    assert "st.warning(account_cash_state.UNREAD_WARNING)" in blk
    import re
    assert not re.search(r"^\s+_acct = db\.load_account_cash\(\)", (ROOT / "app.py").read_text(encoding="utf-8"), re.M)


def test_account_page_unread_hides_the_set_cash_prompt_and_form():
    blk = _account_block()
    # the unread branch comes before the set-your-cash info, and the cash form is skipped
    assert blk.index("_acct_state == account_cash_state.UNREAD") < blk.index("Set your uninvested **cash balance**")
    assert 'if _acct_state == account_cash_state.UNREAD:\n            pass' in blk
    assert "elif not db.is_readonly():" in blk


def test_effective_net_capital_reads_cash_strictly_and_withholds_when_unread():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    i = src.index("def _effective_net_capital(")
    j = src.index("\ndef ", i + 10)
    body = src[i:j]
    assert "db.load_account_cash()" not in body.replace("`db.load_account_cash()`", "")
    assert "db.load_account_cash_or_none()" in body
    assert "account_cash_state.state(_nc_raw) == account_cash_state.UNREAD" in body
    # unread skips resolve_net_capital and takes the existing "unknown" failure value
    assert "if not book_known or _cash_unread:" in body
    assert '_jn, _js = None, "unknown"' in body
    assert "acct_rec = _nc_raw if _nc_raw else None" in body

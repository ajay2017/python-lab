"""Three-state reading of the account-cash record (AccountCashTwoState).

`db.load_account_cash_or_none()` returns None when the read failed, `{}` when it read
fine and no cash row is set, and a dict when a cash row exists. The 💰 Account page had
only the lenient `db.load_account_cash()`, which folds the first two into None, so a
failed read looked like "you have not set your cash" and offered the set-your-cash form.
`state()` is the one place that names the three cases; the page renders from it.
LenientCashReaders: `resolve_basis()` and the UNREAD_* captions carry the same split to the
four app.py readers (beta-trim card, margin-shock panel, cash-floor read, Modified Dietz).
"""
from __future__ import annotations

from stock_analyzer import margin as _margin

UNREAD = "unread"
UNSET = "unset"
SET = "set"

# The `basis` value `resolve_basis` returns for a failed read (never "unlevered").
UNREAD_BASIS = "unread"

UNREAD_WARNING = (
    "💰 Your account cash couldn't be read just now, so the whole-account figures below "
    "aren't shown. Refresh the page; this isn't the same as no cash being set."
)

UNREAD_TRIM_CAPTION = (
    "📐 Leverage impact of this trim withheld — your account cash couldn't be read just "
    "now. Refresh the page; this isn't the same as no margin debit."
)
UNREAD_SHOCK_CAPTION = (
    "📐 Margin cushion not modelled — your account cash couldn't be read just now, so "
    "whether you carry a margin debit isn't known. Refresh the page."
)
UNREAD_CASH_FLOOR_CAPTION = (
    "Your account cash couldn't be read just now — refresh the page to see the cash-floor read"
)
UNREAD_DIETZ_BASIS = (
    "invested equity only — your account cash couldn't be read just now (refresh the page)"
)


def state(rec) -> str:
    """"unread" (None, or not a dict), "unset" (an empty dict: read fine, no row) or "set"
    (a non-empty dict). Pure; never raises."""
    if not isinstance(rec, dict):
        return UNREAD
    return SET if rec else UNSET


def resolve_basis(gross_book, rec, stale_days_limit, now):
    """(net_capital, basis) from a STRICT read (db.load_account_cash_or_none). A failed read
    (state UNREAD) is (None, "unread"), never "unlevered"; otherwise exactly
    margin.resolve_net_capital(gross_book, rec, stale_days_limit, now). Pure."""
    if state(rec) == UNREAD:
        return None, UNREAD_BASIS
    return _margin.resolve_net_capital(gross_book, rec, stale_days_limit, now)

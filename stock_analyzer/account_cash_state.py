"""Three-state reading of the account-cash record (AccountCashTwoState).

`db.load_account_cash_or_none()` returns None when the read failed, `{}` when it read
fine and no cash row is set, and a dict when a cash row exists. The 💰 Account page had
only the lenient `db.load_account_cash()`, which folds the first two into None, so a
failed read looked like "you have not set your cash" and offered the set-your-cash form.
`state()` is the one place that names the three cases; the page renders from it.
"""
from __future__ import annotations

UNREAD = "unread"
UNSET = "unset"
SET = "set"

UNREAD_WARNING = (
    "💰 Your account cash couldn't be read just now, so the whole-account figures below "
    "aren't shown. Refresh the page; this isn't the same as no cash being set."
)


def state(rec) -> str:
    """"unread" (None, or not a dict), "unset" (an empty dict: read fine, no row) or "set"
    (a non-empty dict). Pure; never raises."""
    if not isinstance(rec, dict):
        return UNREAD
    return SET if rec else UNSET

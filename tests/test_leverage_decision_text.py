"""Batch 1d Part C, re-pointed for LeverageLimits B-core (spec C.15, owner U1 2026-12-23):
`leverage_decision_text.decision_text` states the leverage limit's decision
(docs/plans/batch-1d-sell-card-text.md, owner Q3 2026-12-20).

One pure function over the Home budget cache (`budget_view.postpass`'s `cache`): held, not
held, or couldn't be decided, always ending with "No trim for leverage today." The
comparison against the limit stays inside `leverage_limits` (`called_by`, `leverage_room`);
this module never compares against `LEVERAGE_LIMIT_X`. The room clause, the masking and
`holds_buys` are pinned in tests/test_leverage_limits_core.py.
"""
import ast
import math
import re
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import (broker_frame, budget_view, daily_budget, hold_reasons,
                            leverage_decision_text as ldt, leverage_limits)
from stock_analyzer.constants import LEVERAGE_LIMIT_X

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
_TODAY = "2026-12-21"
_TAIL = " No trim for leverage today."


def _cache(**kw):
    base = {"state": "ok", "day": _TODAY, "called_by": None, "leverage": 2.02,
            "leverage_max": LEVERAGE_LIMIT_X, "basis_source": "journal"}
    base.update(kw)
    return base


def test_the_held_state_reuses_the_budget_banner_text_and_adds_the_tail():
    c = _cache(state="called", called_by=leverage_limits.CALLED_BY, leverage=3.14,
               basis_source="broker")
    banner = hold_reasons.leverage_banner_text(3.14, "broker", LEVERAGE_LIMIT_X)
    assert ldt.decision_text(c, _TODAY) == banner + _TAIL


def test_not_held_names_the_figure_basis_and_limit():
    got = ldt.decision_text(_cache(), _TODAY)
    lim = leverage_limits.limit_text(LEVERAGE_LIMIT_X)
    assert got == (
        f"New buys aren't held for leverage today: account leverage is 2.02× "
        f"({leverage_limits.basis_text('journal')}), under your {lim}× limit." + _TAIL)


def test_the_module_reads_state_ok_as_not_held_it_never_compares_the_limit_itself():
    # `leverage_limits.apply` (INCLUSIVE) decides: a real cache at the limit is "called". This
    # module never compares, so a fabricated state "ok" cache is still read as not held.
    got = ldt.decision_text(_cache(leverage=LEVERAGE_LIMIT_X), _TODAY)
    assert got.startswith("New buys aren't held for leverage today")


@pytest.mark.parametrize("bad", [None, "x", 5, [], ()])
def test_a_missing_or_non_dict_cache_couldnt_be_checked(bad):
    assert ldt.decision_text(bad, _TODAY) == (
        "No new-position sizes today: today's budget couldn't be checked, so the leverage "
        "limit couldn't be applied." + _TAIL)


@pytest.mark.parametrize("day", ["2026-12-19", "", None, 20261221])
def test_a_cache_not_built_today_says_so(day):
    assert ldt.decision_text(_cache(day=day), _TODAY) == (
        "No leverage decision on new-position sizes: today's budget hasn't been built "
        "yet (open 🏠 Home)." + _TAIL)


def test_a_cache_with_no_day_field_is_not_todays():
    c = _cache()
    del c["day"]
    assert "hasn't been built yet" in ldt.decision_text(c, _TODAY)


@pytest.mark.parametrize("kw", [
    {"leverage": None}, {"leverage": float("nan")}, {"leverage": math.inf},
    {"leverage": "abc"}, {"leverage_max": None}, {"leverage_max": float("nan")},
    {"state": "unknown", "leverage": None},
])
def test_a_budget_with_no_measured_leverage_couldnt_be_measured(kw):
    assert ldt.decision_text(_cache(**kw), _TODAY) == (
        "No leverage decision on new-position sizes: account leverage couldn't be "
        "measured." + _TAIL)


def test_a_called_state_for_another_reason_is_never_read_as_not_held():
    c = _cache(state="called", called_by="something_else", leverage=9.0)
    assert "aren't held" not in ldt.decision_text(c, _TODAY)


@pytest.mark.parametrize("cache,today", [
    (None, None), ({}, _TODAY), ({"state": object()}, _TODAY), (_cache(), None),
    (_cache(leverage=object()), _TODAY), ({"day": _TODAY, "state": "called",
                                           "called_by": "leverage"}, _TODAY),
    (object(), object()),
])
def test_malformed_inputs_never_raise_and_always_end_with_the_tail(cache, today):
    out = ldt.decision_text(cache, today)
    assert isinstance(out, str) and out.endswith(_TAIL)


def test_no_output_carries_a_dollar_sign_bold_or_html():
    outs = [
        ldt.decision_text(_cache(), _TODAY),
        ldt.decision_text(_cache(state="called", called_by="leverage", leverage=3.5), _TODAY),
        ldt.decision_text(None, _TODAY),
        ldt.decision_text(_cache(day="2026-01-01"), _TODAY),
        ldt.decision_text(_cache(leverage=None), _TODAY),
    ]
    for o in outs:
        assert "$" not in o and "**" not in o and "<" not in o and ">" not in o


def test_the_module_does_not_import_margin_or_compare_against_the_limit_constant():
    src = (ROOT / "stock_analyzer" / "leverage_decision_text.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            assert not any(a.name.startswith("stock_analyzer.margin") for a in n.names)
        if isinstance(n, ast.ImportFrom):
            mod = n.module or ""
            assert not mod.startswith("stock_analyzer.margin")
            assert not (mod == "stock_analyzer" and any(a.name == "margin" for a in n.names))
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {
        a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    assert "LEVERAGE_LIMIT_X" not in names                  # (the docstring may name it)
    assert not re.search(r"\bimport margin\b", src)


# -- state "called" for another cause: sizes ARE held, so never "couldn't be measured" -----------

def test_a_net_capital_called_cache_says_sizes_are_held_with_the_budgets_reason():
    c = _cache(state="called", called_by=None, leverage=None, leverage_max=None,
               reason=daily_budget.CALLED_REASON)
    assert ldt.decision_text(c, _TODAY) == (
        "⛔ Not buying today: net capital is at or below zero." + _TAIL)


def test_the_robinhood_basis_reason_is_used_verbatim():
    why = broker_frame.CALLED_BY_BROKER_REASON
    c = _cache(state="called", called_by=None, leverage=None, reason=why)
    got = ldt.decision_text(c, _TODAY)
    assert got == "⛔ Not buying today: " + why.rstrip(".") + "." + _TAIL
    assert "couldn't be measured" not in got and "$" not in got


@pytest.mark.parametrize("reason", [None, "", "   ", 5])
def test_a_called_cache_without_a_readable_reason_falls_back_to_the_journal_one(reason):
    c = _cache(state="called", called_by=None, leverage=None, reason=reason)
    assert ldt.decision_text(c, _TODAY) == (
        "⛔ Not buying today: " + daily_budget.CALLED_REASON + "." + _TAIL)


def test_a_dollar_sign_in_a_reason_is_dropped():
    c = _cache(state="called", called_by=None, reason="short by $500")
    assert "$" not in ldt.decision_text(c, _TODAY)


# -- the REAL cache shape: budget_view.postpass -> decision_text ---------------------------------

def _real_cache(**inputs):
    base = {"gross_book": 14000.0, "net_capital": 10000.0, "basis_state": "levered",
            "cash_balance": -4000.0, "cash_as_of": "2026-10-16T13:45:00+00:00"}
    base.update(inputs)
    day = date(2026, 10, 16)
    now = datetime(2026, 10, 16, 13, 50, tzinfo=timezone.utc)      # 09:50 ET
    trades = pd.DataFrame(columns=["traded_at", "action", "ticker", "shares", "price"])
    out = budget_view.postpass(
        {"act_today": [], "review_list": [], "grow_today": {
            "tone": "bull", "new_picks": [], "add_positions": [], "overflow_picks": []}},
        base, trades, {}, day, now)
    assert out["crashed"] is None and isinstance(out["cache"], dict), out
    return out["cache"], day.isoformat()


def test_pipeline_leverage_over_the_limit_reads_held_by_the_limit():
    cache, today = _real_cache(gross_book=40000.0)             # 4.0x net capital
    assert cache["state"] == "called" and cache["called_by"] == leverage_limits.CALLED_BY
    got = ldt.decision_text(cache, today)
    assert got == hold_reasons.leverage_banner_text(
        cache["leverage"], cache["basis_source"], cache["leverage_max"]) + _TAIL
    assert got.startswith("⛔ Not buying today: account leverage is 4.00×")


def test_pipeline_net_capital_at_or_below_zero_reads_held_not_unmeasured():
    cache, today = _real_cache(net_capital=-500.0, basis_state="called")
    assert cache["state"] == "called" and cache["called_by"] is None
    got = ldt.decision_text(cache, today)
    assert got.startswith("⛔ Not buying today: net capital is at or below zero")
    assert "couldn't be measured" not in got and "aren't held" not in got and "$" not in got


def test_pipeline_leverage_exactly_at_the_limit_reads_held():
    cache, today = _real_cache(gross_book=22500.0)             # exactly 2.25x: INCLUSIVE
    assert cache["state"] == "called" and cache["called_by"] == leverage_limits.CALLED_BY
    got = ldt.decision_text(cache, today)
    assert got.startswith("⛔ Not buying today: account leverage is 2.25×")
    assert "at or above your 2.25× limit" in got


def test_pipeline_leverage_under_the_limit_states_the_room_left():
    cache, today = _real_cache()                                # 1.4x: room 22,500 - 14,000
    assert cache["state"] == "ok" and not cache.get("called_by")
    got = ldt.decision_text(cache, today)
    assert got.startswith("New buys aren't held for leverage today: account leverage is 1.40×")
    assert "under your 2.25× limit, with room for about $8,500 of new buys under it." in got


def test_pipeline_a_cache_from_another_day_says_not_built_yet():
    cache, _today = _real_cache()
    assert "hasn't been built yet (open 🏠 Home)." in ldt.decision_text(cache, "2026-10-17")

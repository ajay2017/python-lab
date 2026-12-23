"""LeverageLimits B -- the account-leverage limit (the A2 stopgap's suite, ported:
docs/plans/entry-holds-batch-a.md "Commit A2" items A2-1 / A2-2, then
docs/plans/leverage-limits-b-core-spec.md C.17).

At or above `LEVERAGE_LIMIT_X` account leverage (gross book / the budget's net-capital
basis, INCLUSIVE) every new-position SIZE is held: the daily budget's existing "called"
state carries `called_by: "leverage"`, the BUY call itself is untouched (sizes only).
`leverage_limits.apply` is the one decision, wired as the last line of
`effective_capital.reconciled_basis`, so the app and the cron agree. The boundary and
time-context tests keep the A2 shapes with the numbers moved from 3.0x to 2.25x; the new
room / floor / property / flow tests are in tests/test_leverage_limits_core.py and
tests/test_leverage_limits_flow.py.

Scenario world: tickers AAA / BBB priced $100; a Robinhood sync = the pair of a
positions snapshot and a broker-note cash record (same helper shape as
tests/test_effective_capital.py).
"""
import ast
import datetime
import html as _html
import json
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import broker_frame as bf
from stock_analyzer import budget_view as bv
from stock_analyzer import daily_budget as dbud
from stock_analyzer import effective_capital as ec
from stock_analyzer import entry_day_view as edv
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import hold_reasons as hr
from stock_analyzer import leverage_limits as ls
from stock_analyzer import margin
from stock_analyzer import notify
from stock_analyzer.constants import (
    ACCOUNT_CASH_STALE_DAYS,
    LEVERAGE_LIMIT_X,
)

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
PX = {"AAA": 100.0, "BBB": 100.0}
_TRADE_COLS = ["traded_at", "action", "ticker", "shares", "price", "traded_at_time_kind"]
MON = datetime.date(2026, 11, 16)           # a Monday; EST (UTC-5)
LIMIT = LEVERAGE_LIMIT_X
# the broker source needs a post-sync record (`effective_capital.broker_post_sync`)
ZERO_POST = {"buy": 0.0, "sell": 0.0, "unknown_buy": 0.0, "unknown_sell": 0.0,
             "unknown_tickers": []}


# ------------------------------------------------------------------ helpers
def _ok(basis, source="journal", adj=None, **extra):
    d = {"state": "ok", "basis": basis, "reason": None, "lag_adjustment": 0.0,
         "lag_uncertain": 0.0, "lag_uncertain_tickers": [], "source": source,
         "gap": 0.0, "checked": adj is not None, "journal_net": basis,
         "frame_state": "ok" if adj is not None else None, "frame_adjust": adj}
    d.update(extra)
    return d


def _utc(s):
    return datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))


def _trades(rows):
    return pd.DataFrame(
        [{"traded_at": t, "action": a, "ticker": tk, "shares": sh, "price": px,
          "traded_at_time_kind": k} for t, a, tk, sh, px, k in rows],
        columns=_TRADE_COLS)


def _pick(tk, comp, shares=24, price=100.0):
    return {"ticker": tk, "composite_score": comp, "score": 70.0, "price": price,
            "sector": "Tech", "thesis": "t",
            "sizing": {"shares": shares, "total_cost": round(shares * price, 2),
                       "stop": 94.0, "stop_pct": 6.0, "port_pct": 17.1,
                       "risk_budget": 100.0, "entry_lo": 99.0, "entry_hi": 101.0,
                       "ceiling_capped": False, "uncapped_shares": shares,
                       "portfolio_value": 14000.0, "sizing_version": 3,
                       "capital_capped": False, "capital_pct": float(shares)}}


def _brief(*picks):
    return {"act_today": [], "review_list": [],
            "grow_today": {"tone": "bull", "new_picks": list(picks) or [_pick("CCC", 80)],
                           "add_positions": [], "overflow_picks": []}}


def _world(holdings, cash, cash_at, snap, snap_at, rows, now_iso, today=MON, brief=None):
    """-> (eff, postpass output, trades_df, now); the REAL resolve + postpass."""
    hold = pd.DataFrame(holdings, columns=["Ticker", "Shares"])
    gross = sum(sh * PX[t] for t, sh in holdings)
    cash_rec = {"cash_balance": cash, "note": bf.BROKER_CASH_NOTE, "updated_at": cash_at}
    snapshot = {"positions": dict(snap), "captured_at": snap_at,
                "account_ids": ["x"], "all_accounts_ok": True, "kinds": {}}
    now = _utc(now_iso)
    jnet, jstate = margin.resolve_net_capital(gross, cash_rec, ACCOUNT_CASH_STALE_DAYS, now)
    trades = _trades(rows)
    eff = ec.resolve(gross, cash_rec, jnet, jstate, snapshot, hold, PX, now,
                     trades_df=trades)
    out = bv.postpass(brief if brief is not None else _brief(),
                      eff["budget_inputs"], trades, {}, today, now)
    return eff, out, trades, now


# A book at 10,000 gross with 6,900 of margin debit: net 3,100 -> 3.23x.
HOT = dict(holdings=[("AAA", 20), ("BBB", 80)], cash=-6900.0,
           cash_at="2026-11-16T16:15:00Z", snap={"AAA": 20, "BBB": 80},
           snap_at="2026-11-16T16:14:00Z", rows=[], now_iso="2026-11-16T18:00:00Z")
HOT_X = 10000.0 / 3100.0
# The same book at 10,000 gross / 4,000 debit: net 6,000 -> 1.67x (clear: room 3,500 under 2.25x).
COOL = dict(HOT, cash=-4000.0)


def _hot_called():
    eff, out, trades, now = _world(**HOT)
    return eff, out, trades, now


# ============================================================ the pure decision
def test_the_constant_is_the_owners_2_25():
    assert LIMIT == 2.25


@pytest.mark.parametrize("gross, expect", [
    (2250.0, "called"),             # exactly 2.25x: INCLUSIVE, at the limit is held
    (2250.000001, "called"),
    (2249.999999, "ok"),            # a hair under: sized again
    (2249.0, "ok"),
    (1000.0, "ok"),                 # 1.0x
    (500.0, "ok"),                  # below 1x
])
def test_boundary_is_inclusive_at_the_limit(gross, expect):
    out = ls.apply(_ok(1000.0), gross)
    assert out["state"] == expect


def test_a_called_result_carries_the_leverage_fields_and_a_reason_from_the_constant():
    out = ls.apply(_ok(3100.0), 10000.0)
    assert out["state"] == "called" and out["called_by"] == "leverage" == ls.CALLED_BY
    assert out["leverage"] == pytest.approx(HOT_X)
    assert out["leverage_max"] == LIMIT
    r = out["reason"]
    assert f"{HOT_X:.2f}×" in r and "2.25×" in r
    assert "at or above your" in r and "until leverage limits are set" not in r
    # the basis is untouched; only the state / reason / called fields move
    assert out["basis"] == 3100.0 and out["source"] == "journal"


def test_the_limit_in_the_reason_comes_from_the_constant_not_a_literal(monkeypatch):
    monkeypatch.setattr(ls, "LEVERAGE_LIMIT_X", 2.0)
    assert ls.apply(_ok(1000.0), 2500.0)["state"] == "called"
    assert ls.apply(_ok(1000.0), 2500.0)["leverage_max"] == 2.0
    assert "2.0×" in ls.apply(_ok(1000.0), 2500.0)["reason"]
    assert ls.apply(_ok(1000.0), 1999.0)["state"] == "ok"
    assert ls.apply(_ok(1000.0), 2000.0)["state"] == "called"        # inclusive


def test_a_clear_result_keeps_the_basis_and_records_the_measured_leverage():
    out = ls.apply(_ok(6000.0), 10000.0)
    assert out["state"] == "ok" and out["basis"] == 6000.0
    assert out["leverage"] == pytest.approx(10000.0 / 6000.0)
    assert out["leverage_room"] == pytest.approx(3500.0)             # 2.25 x 6,000 - 10,000
    assert out.get("called_by") is None


@pytest.mark.parametrize("res", [
    {"state": "unknown", "basis": None, "reason": "no cash record"},
    {"state": "called", "basis": -50.0, "reason": dbud.CALLED_REASON},
    {"state": "called", "basis": 5.0, "reason": bf.CALLED_BY_BROKER_REASON,
     "source": "broker", "frame_adjust": 1.0},
])
def test_unknown_and_net_zero_called_pass_through_unchanged(res):
    for gross in (10000.0, None, 5.0):
        assert ls.apply(res, gross) == res
        assert ls.apply(res, gross, post_sync=ZERO_POST) == res
    assert ls.apply(res, 10000.0) is not res          # a copy, never the input


def test_journal_source_uses_the_gross_book_and_broker_source_nets_the_frame_adjust():
    # basis 1,000; book 2,600; the broker holds 700 less than the journal (nothing logged
    # after the sync: ZERO_POST).
    j = ls.apply(_ok(1000.0, source="journal", adj=700.0), 2600.0, post_sync=ZERO_POST)
    assert j["state"] == "called" and j["leverage"] == pytest.approx(2.6)
    b = ls.apply(_ok(1000.0, source="broker", adj=700.0), 2600.0, post_sync=ZERO_POST)
    assert b["state"] == "ok" and b["leverage"] == pytest.approx(1.9)
    # a broker book that is still over the line is called, on the broker's gross
    b2 = ls.apply(_ok(1000.0, source="broker", adj=200.0), 2600.0, post_sync=ZERO_POST)
    assert b2["state"] == "called" and b2["leverage"] == pytest.approx(2.4)
    assert b2["source"] == "broker"


@pytest.mark.parametrize("res_kw, gross", [
    ({}, None),                                    # gross missing
    ({}, "n/a"),
    ({}, float("nan")),
    ({}, 0.0),                                     # non-positive
    ({}, -5.0),
    ({"source": "broker", "adj": None}, 3000.0),   # broker source, no adjust
    ({"source": "broker", "adj": 3000.0}, 3000.0), # broker gross nets to zero
    ({"source": "broker", "adj": 0.0, "post": None}, 3000.0),   # no post-sync record
])
def test_a_gross_that_cannot_be_measured_is_unknown_never_clear(res_kw, gross):
    res = _ok(1000.0, source=res_kw.get("source", "journal"), adj=res_kw.get("adj"))
    if res_kw.get("source") == "broker":
        res["frame_adjust"] = res_kw.get("adj")
    post = res_kw["post"] if "post" in res_kw else ZERO_POST
    out = ls.apply(res, gross, post_sync=post)
    assert out["state"] == "unknown"
    assert out["reason"] == "account leverage couldn't be measured"
    assert out.get("called_by") is None


def test_a_non_positive_basis_on_an_ok_result_is_unknown():
    for basis in (0.0, -1.0, None):
        out = ls.apply(_ok(basis), 3000.0)
        assert out["state"] == "unknown"
        assert out["reason"] == "account leverage couldn't be measured"


def test_apply_never_raises_and_never_mutates():
    for bad in (None, 5, "x", [], {"state": "ok"}, {"state": "ok", "basis": "x"},
                {"state": "ok", "basis": object()}):
        for g in (None, "x", 10.0, object()):
            ls.apply(bad, g)
    res = _ok(3100.0)
    snap = dict(res)
    ls.apply(res, 10000.0)
    assert res == snap
    assert ls.apply(None, 10000.0) == {}


def test_no_margin_import_and_no_numeric_threshold_literal():
    text = (ROOT / "stock_analyzer" / "leverage_limits.py").read_text(encoding="utf-8")
    tree = ast.parse(text)
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            assert not any(a.name.endswith("margin") for a in n.names)
        if isinstance(n, ast.ImportFrom):
            assert "margin" not in (n.module or "").split(".")[-1]
            assert not any(a.name == "margin" for a in n.names)
    # the limit is imported, never typed (the only literals allowed are 0 / 1 / 2 style
    # plumbing; 2.25 must not appear)
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, float):
            assert n.value != 2.25, "the 2.25x limit must come from constants.py"
    assert "LEVERAGE_LIMIT_X" in text


def test_gate_membership():
    import sys
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/leverage_limits.py" in p._GATE_FILES
    margin_tests = (ROOT / "tests" / "test_margin.py").read_text(encoding="utf-8")
    assert '"stock_analyzer.leverage_limits"' in margin_tests


# =========================================== through reconciled_basis (app + cron)
def test_reconciled_basis_is_where_the_limit_is_wired():
    tree = ast.parse((ROOT / "stock_analyzer" / "effective_capital.py")
                     .read_text(encoding="utf-8-sig"))
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "reconciled_basis")
    src = ast.unparse(fn)
    assert "leverage_limits.apply" in src
    assert src.strip().splitlines()[-1].lstrip().startswith("return leverage_limits.apply")


def test_hot_journal_book_is_called_by_leverage_through_the_real_pipeline():
    eff, out, trades, now = _hot_called()
    c = out["cache"]
    assert c["state"] == "called" and c["called_by"] == "leverage"
    assert c["leverage"] == pytest.approx(HOT_X) and c["leverage_max"] == LIMIT
    assert c["basis_source"] == "journal"
    assert f"{HOT_X:.2f}×" in c["reason"] and "net capital is at or below zero" not in c["reason"]
    s = out["brief"]["grow_today"]["new_picks"][0]["sizing"]
    assert "shares" not in s and s["budget_exhausted"] is True
    assert s["budget_leverage_held"] is True and s["budget_reason"] == c["reason"]
    assert c["per_ticker"]["CCC"]["called_by"] == "leverage"
    json.dumps(c)                                   # persisted / emailed: primitives only
    # the BUY call itself is untouched (Q6: sizes only)
    assert out["brief"]["grow_today"]["new_picks"][0]["ticker"] == "CCC"


def test_cool_book_sizes_normally_and_carries_no_called_by():
    eff, out, trades, now = _world(**COOL)
    c = out["cache"]
    assert c["state"] == "ok" and c.get("called_by") is None
    s = out["brief"]["grow_today"]["new_picks"][0]["sizing"]
    assert s["shares"] == 24 and "budget_leverage_held" not in s


def test_a_net_zero_called_book_keeps_its_own_reason_and_no_leverage_tag():
    inp = dict(HOT, cash=-10500.0)                  # net -500 -> margin "called"
    eff, out, trades, now = _world(**inp)
    c = out["cache"]
    assert c["state"] == "called" and c.get("called_by") is None
    assert c["reason"] == dbud.CALLED_REASON
    s = out["brief"]["grow_today"]["new_picks"][0]["sizing"]
    assert "budget_leverage_held" not in s
    assert "net capital is at or below zero" in bv.card_note(s, "pick", called=True)


def test_late_buy_raises_leverage_across_the_line():
    # Cash record -5,300 at 16:15Z; the snapshot is AAA 20 / BBB 80 (10,000 gross).
    # Without the late BUY: 10,000 / 4,700 = 2.13x. A BUY of AAA 10 @ $100 filled at
    # 17:00Z (after the sync) is logged: the journal book is 11,000, the basis stays
    # 4,700 (the lag correction subtracts the BUY): 2.34x -> called.
    base = dict(cash=-5300.0, cash_at="2026-11-16T16:15:00Z",
                snap={"AAA": 20, "BBB": 80}, snap_at="2026-11-16T16:14:00Z",
                now_iso="2026-11-16T18:00:00Z")
    _e, before, _t, _n = _world(holdings=[("AAA", 20), ("BBB", 80)], rows=[], **base)
    assert before["cache"]["state"] == "ok"
    assert before["cache"]["leverage"] == pytest.approx(10000.0 / 4700.0)
    _e, after, _t, _n = _world(
        holdings=[("AAA", 30), ("BBB", 80)],
        rows=[("2026-11-16T17:00:00Z", "BUY", "AAA", 10, 100.0, "fill")], **base)
    c = after["cache"]
    assert c["state"] == "called" and c["called_by"] == "leverage"
    assert c["leverage"] == pytest.approx(11000.0 / 4700.0)
    assert c["basis"] == pytest.approx(4700.0)


def test_late_no_time_sell_is_overstated_never_understated_and_flags_lag_uncertain():
    # Book 9,000 after a SELL of BBB 10 logged with NO fill time on the sync day; cash
    # record -5,500; the pair snapshot is the pre-sell book (BBB 80). A sell logged
    # with a real fill time after the sync adds its proceeds (basis 4,500, 2.0x, clear);
    # the no-time sell may already be in the cash figure so its proceeds are NOT added
    # (basis 3,500, 2.57x, called): tightening-only, flagged by lag_uncertain.
    args = dict(holdings=[("AAA", 20), ("BBB", 70)], cash=-5500.0,
                cash_at="2026-11-16T16:15:00Z", snap={"AAA": 20, "BBB": 80},
                snap_at="2026-11-16T16:14:00Z", now_iso="2026-11-16T18:00:00Z")
    _e, certain, _t, _n = _world(
        rows=[("2026-11-16T17:00:00Z", "SELL", "BBB", 10, 100.0, "fill")], **args)
    assert certain["cache"]["state"] == "ok"
    assert certain["cache"]["leverage"] == pytest.approx(9000.0 / 4500.0)
    _e, unsure, _t, _n = _world(
        rows=[("2026-11-16T17:00:00Z", "SELL", "BBB", 10, 100.0, "recorded")], **args)
    c = unsure["cache"]
    assert c["state"] == "called" and c["called_by"] == "leverage"
    assert c["leverage"] == pytest.approx(9000.0 / 3500.0)
    assert c["leverage"] > 9000.0 / 4500.0                         # overstated, not under
    assert c["lag_uncertain"] == pytest.approx(1000.0) and c["lag_uncertain_tickers"] == ["BBB"]
    assert bv.lag_uncertain_text(c) is not None                    # said even when called


def test_broker_bound_basis_uses_the_brokers_gross_not_the_journals():
    # Journal AAA 20 / BBB 80 (10,000), cash -4,000; the broker holds BBB 70 (1,000
    # less): the broker basis 5,000 binds; leverage = (10,000 - 1,000) / 5,000 = 1.8.
    eff, out, _t, _n = _world(
        [("AAA", 20), ("BBB", 80)], -4000.0, "2026-11-16T16:15:00Z",
        {"AAA": 20, "BBB": 70}, "2026-11-16T16:14:00Z", [], "2026-11-16T18:00:00Z")
    c = out["cache"]
    assert c["basis_source"] == "broker" and c["state"] == "ok"
    assert c["leverage"] == pytest.approx(9000.0 / 5000.0)


@pytest.mark.parametrize("now_iso, today", [
    ("2026-11-14T15:00:00Z", datetime.date(2026, 11, 14)),   # Saturday visit
    ("2026-11-15T15:00:00Z", datetime.date(2026, 11, 15)),   # Sunday visit
    ("2026-11-16T14:45:00Z", datetime.date(2026, 11, 16)),   # Monday 09:45 ET
])
def test_weekend_and_monday_visits_call_the_same_book_identically(now_iso, today):
    # the cash pair is Friday 11-13 16:15 ET (21:15Z); the leverage is a property of
    # the book + the basis, not of the clock
    eff, out, _t, _n = _world(
        [("AAA", 20), ("BBB", 80)], -6900.0, "2026-11-13T21:15:00Z",
        {"AAA": 20, "BBB": 80}, "2026-11-13T21:14:00Z", [], now_iso, today=today)
    c = out["cache"]
    assert c["state"] == "called" and c["called_by"] == "leverage"
    assert c["leverage"] == pytest.approx(HOT_X)


@pytest.mark.parametrize("now_iso, today", [
    ("2026-11-01T12:00:00Z", datetime.date(2026, 11, 1)),    # DST fall-back Sunday
    ("2026-11-02T14:45:00Z", datetime.date(2026, 11, 2)),    # the Monday after
])
def test_dst_change_visits_and_a_day_late_logged_buy(now_iso, today):
    # a BUY filled Fri 10-30 15:00Z (before the 10-30 sync) and logged late: already in
    # the cash record, so it is not subtracted again; its shares are in the book.
    eff, out, _t, _n = _world(
        [("AAA", 20), ("BBB", 80)], -6900.0, "2026-10-30T21:15:00Z",
        {"AAA": 20, "BBB": 80}, "2026-10-30T21:14:00Z",
        [("2026-10-30T15:00:00Z", "BUY", "AAA", 5, 100.0, "fill")], now_iso, today=today)
    c = out["cache"]
    assert c["state"] == "called" and c["called_by"] == "leverage"
    assert c["leverage"] == pytest.approx(HOT_X)
    assert c["lag_adjustment"] == 0.0


def test_a_sell_logged_a_day_late_with_a_real_fill_time_before_the_sync_changes_nothing():
    # a SELL filled before the sync, logged the next Monday with a real fill time
    eff, out, _t, _n = _world(
        [("AAA", 20), ("BBB", 70)], -6100.0, "2026-11-13T21:15:00Z",
        {"AAA": 20, "BBB": 70}, "2026-11-13T21:14:00Z",
        [("2026-11-13T15:00:00Z", "SELL", "BBB", 10, 100.0, "fill")],
        "2026-11-16T14:45:00Z")
    c = out["cache"]
    assert c["state"] == "called" and c["leverage"] == pytest.approx(9000.0 / 2900.0)
    assert c["lag_adjustment"] == 0.0


# ======================================================== the plumbing end to end
def test_broker_fields_carry_the_leverage_keys():
    called = ls.apply(_ok(3100.0), 10000.0)
    f = ec.broker_fields(called)
    assert f["called_by"] == "leverage" and f["leverage_max"] == LIMIT
    assert f["leverage"] == pytest.approx(HOT_X) and f["leverage_room"] == 0.0
    plain = ec.broker_fields(_ok(3100.0))
    assert plain["called_by"] is None and plain["leverage"] is None
    assert plain["leverage_room"] is None
    json.dumps(f)


def test_allocate_copies_called_by_per_ticker_and_apply_to_sizing_flags_it():
    basis = ls.apply(_ok(3100.0), 10000.0)
    cands = [{"ticker": "AAA", "composite": 80, "momentum": 1, "is_etf": False,
              "price": 100.0, "sizing": _pick("AAA", 80)["sizing"]},
             {"ticker": "MRK", "composite": 70, "momentum": 1, "is_etf": False,
              "price": 100.0, "sizing": {"capital_infeasible": True}}]
    res = dbud.allocate(basis, {}, {}, cands)
    assert res["state"] == "called"
    assert res["per_ticker"]["AAA"]["called_by"] == "leverage"
    assert res["per_ticker"]["AAA"]["status"] == dbud.BUDGET_EXHAUSTED
    assert res["per_ticker"]["AAA"]["reason"] == basis["reason"]
    assert res["per_ticker"]["MRK"]["status"] == dbud.PASSTHROUGH
    out = dbud.apply_to_sizing(cands[0]["sizing"], res["per_ticker"]["AAA"])
    assert out["budget_exhausted"] is True and out["budget_leverage_held"] is True
    assert out["budget_reason"] == basis["reason"] and "shares" not in out
    # the net-zero called path is untouched
    plain = dbud.allocate({"state": "called", "basis": -5.0, "reason": dbud.CALLED_REASON},
                          {}, {}, cands[:1])
    assert plain["per_ticker"]["AAA"].get("called_by") is None
    o2 = dbud.apply_to_sizing(cands[0]["sizing"], plain["per_ticker"]["AAA"])
    assert o2["budget_exhausted"] is True and "budget_leverage_held" not in o2


def test_a_leverage_hold_applies_even_when_logged_or_allocations_are_unreadable():
    basis = ls.apply(_ok(3100.0), 10000.0)
    cand = [{"ticker": "AAA", "composite": 80, "momentum": 1, "is_etf": False,
             "price": 100.0, "sizing": _pick("AAA", 80)["sizing"]}]
    for logged, allocs in ((None, {}), ({}, None), (None, None)):
        res = dbud.allocate(basis, logged, allocs, cand)
        assert res["state"] == "called"
        assert res["per_ticker"]["AAA"]["called_by"] == "leverage"


# ------------------------------------------------------------------ wording sites
LEV_REASON = ls.apply(_ok(3100.0), 10000.0)["reason"]
NET_ZERO = "net capital is at or below zero"


def _lev_sz():
    entry = {"status": dbud.BUDGET_EXHAUSTED, "reason": LEV_REASON, "called_by": "leverage"}
    return dbud.apply_to_sizing(_pick("AAA", 80)["sizing"], entry)


def _says_leverage(text):
    assert text and "leverage" in text.lower()
    assert NET_ZERO not in text and "no new-position budget today" not in text
    assert "couldn't be checked" not in text
    assert "2.25×" in text


def test_hold_reasons_budget_note_leverage_text_and_code():
    assert hr.BUDGET_LEVERAGE_HELD == "budget_leverage_held"
    t = hr.budget_note(hr.BUDGET_EXHAUSTED, {"called": True, "called_by": "leverage",
                                             "why": LEV_REASON})
    _says_leverage(t)
    assert t.startswith("Not buying today: ") and f"{HOT_X:.2f}×" in t
    # no reason text -> a generic leverage sentence from the constant
    _says_leverage(hr.budget_note(hr.BUDGET_EXHAUSTED, {"called": True, "called_by": "leverage"}))
    _says_leverage(hr.budget_note(hr.BUDGET_LEVERAGE_HELD))
    # a called book without a tag keeps the old wording (control)
    assert NET_ZERO in hr.budget_note(hr.BUDGET_EXHAUSTED, {"called": True})
    # it does not say "not sized" ahead of the pacing codes' vocabulary
    assert "not one of today's picks" not in hr.budget_note(hr.BUDGET_LEVERAGE_HELD)


def test_leverage_banner_text_exact_and_free_of_dollars():
    t = hr.leverage_banner_text(HOT_X, "journal", LIMIT)
    assert t == (f"⛔ Not buying today: account leverage is {HOT_X:.2f}× "
                 f"({ls.basis_text('journal')}), at or above your 2.25× limit. New buys "
                 "are sized again when leverage is under 2.25×.")
    assert "$" not in t
    assert ls.basis_text("broker") != ls.basis_text("journal")
    assert "Robinhood" in ls.basis_text("broker")
    # a missing figure never invents one
    g = hr.leverage_banner_text(None, None, None)
    assert "2.25×" in g and "account leverage is at or above your 2.25× limit" in g
    assert "None" not in g and "nan" not in g.lower()


def test_budget_view_card_note_says_leverage_for_a_leverage_hold_only():
    sz = _lev_sz()
    for kind in ("pick", "add"):
        _says_leverage(bv.card_note(sz, kind, called=True))
    # the flag decides, not the cache bool: still leverage if the caller lost `called`
    _says_leverage(bv.card_note(sz, "pick"))
    assert "One of today's picks" not in bv.card_note(sz, "pick", called=True)


def test_rec_budget_state_maps_leverage_and_the_cron_mirror_agrees():
    import cron_runner as cr
    sz = _lev_sz()
    assert bv.rec_budget_state(sz) == hr.BUDGET_LEVERAGE_HELD == cr._rec_budget_state(sz)
    # plain exhausted keeps its code in both
    plain = {"budget_exhausted": True}
    assert bv.rec_budget_state(plain) == hr.BUDGET_EXHAUSTED == cr._rec_budget_state(plain)
    assert (bv.rec_budget_state({"budget_leverage_held": True})
            == cr._rec_budget_state({"budget_leverage_held": True}) == hr.BUDGET_LEVERAGE_HELD)


def test_risk_footer_and_unsized_reason_say_leverage():
    sz = _lev_sz()
    assert "leverage" in bv.unsized_reason(sz, True)
    assert "leverage" in bv.unsized_reason(sz, False)
    assert NET_ZERO not in bv.unsized_reason(sz, True)
    grow = {"new_picks": [{"ticker": "AAA", "sizing": sz}], "add_positions": []}
    rf = bv.risk_footer(grow, called=True)
    assert rf["state"] == "none_sized"
    assert "leverage" in rf["text"] and NET_ZERO not in rf["text"]
    # control: a margin-called book still says net capital
    rf2 = bv.risk_footer({"new_picks": [{"ticker": "AAA",
                                         "sizing": {"budget_exhausted": True}}],
                          "add_positions": []}, called=True)
    assert NET_ZERO in rf2["text"]


def test_entry_day_view_reason_and_scorecard_text_never_mislabel_a_leverage_hold():
    grow = {"tone": "bull", "new_picks": [{"ticker": "AAA", "sizing": _lev_sz()}],
            "add_positions": []}
    day = edv.day_state(grow, tone="bull", called=True)
    assert day["state"] == "buying_unsized"
    assert "leverage" in day["unsized_reason"] and NET_ZERO not in day["unsized_reason"]
    # the Analysis scorecard cell
    t = edv.scorecard_no_size_text(dbud.BUDGET_EXHAUSTED, True, called_by="leverage")
    assert "leverage" in t and "2.25×" in t and NET_ZERO not in t
    assert NET_ZERO in edv.scorecard_no_size_text(dbud.BUDGET_EXHAUSTED, True)
    assert "budget used" in edv.scorecard_no_size_text(dbud.BUDGET_EXHAUSTED, False)
    assert edv.scorecard_no_size_text(dbud.BUDGET_EXHAUSTED, False,
                                      called_by="leverage").count("budget used") == 1


def _plan(called_cache, asks, wl_cache=None, need_wl=False, mirror=False,
          world=HOT):
    eff, out, trades, now = _world(**world)
    plan = bv.plan_downstream(
        eff["budget_inputs"], trades, {}, out["cache"], MON, now, asks,
        mirror_gt=mirror, need_wl=need_wl, wl_cache=wl_cache, epoch=1)
    return plan, out


def test_watchlist_and_analysis_results_say_leverage_on_every_path():
    ask = {"ticker": "NEW", "composite": 70, "price": 100.0,
           "ps": _pick("NEW", 70)["sizing"]}
    plan, out = _plan(None, [ask])                       # not a Grow Today name: _from_entry
    assert plan["state"] == "called" and plan["summary"]["called_by"] == "leverage"
    r = plan["results"]["NEW"]
    assert r["ps"] is None and r["status"] == dbud.BUDGET_EXHAUSTED
    _says_leverage(r["note"])
    # _gt_result: a Grow Today name (CCC) read through Home's cache
    gt_ask = {"ticker": "CCC", "composite": 80, "price": 100.0,
              "ps": _pick("CCC", 80)["sizing"]}
    plan, out = _plan(None, [gt_ask], mirror=True)
    _says_leverage(plan["results"]["CCC"]["note"])
    # _wl_result: Analysis re-runs the Watchlist's asks
    wl = bv.wl_plan_cache([ask], MON, 1)
    plan, out = _plan(None, [ask], wl_cache=wl, need_wl=True)
    _says_leverage(plan["results"]["NEW"]["note"])


def test_buy_preview_leverage_branch_says_not_blocked_and_never_couldnt_be_checked():
    eff, out, trades, now = _world(**HOT)
    p = bv.buy_preview(eff["budget_inputs"], trades, 1000.0, MON, now)
    assert p["state"] == "leverage"
    t = p["text"]
    assert "leverage" in t.lower() and "2.25×" in t and f"{HOT_X:.2f}×" in t
    assert t.endswith("This entry is not blocked.")
    assert "couldn't be checked" not in t and NET_ZERO not in t
    # a cool book still shows the budget figure (control)
    eff2, _o, trades2, now2 = _world(**COOL)
    ok = bv.buy_preview(eff2["budget_inputs"], trades2, 1000.0, MON, now2)
    assert ok["state"] == "ok"
    # a net-zero called book keeps its own reason (control)
    eff3, _o, trades3, now3 = _world(**dict(HOT, cash=-10500.0))
    z = bv.buy_preview(eff3["budget_inputs"], trades3, 1000.0, MON, now3)
    assert z["state"] == "unknown" and "leverage" not in z["text"].lower()


def test_leverage_banner_in_budget_view():
    eff, out, trades, now = _world(**HOT)
    c = out["cache"]
    assert bv.leverage_banner(c) == hr.leverage_banner_text(
        c["leverage"], c["basis_source"], c["leverage_max"])
    assert bv.leverage_banner(c).startswith("⛔ Not buying today: account leverage is ")
    assert bv.leverage_banner(_plan(None, [])[0]["summary"]) is not None   # Watchlist / Analysis
    # nothing for a clear, a net-zero called, an unknown or no cache
    assert bv.leverage_banner(_world(**COOL)[1]["cache"]) is None
    assert bv.leverage_banner(_world(**dict(HOT, cash=-10500.0))[1]["cache"]) is None
    assert bv.leverage_banner(None) is None and bv.leverage_banner({}) is None
    assert bv.leverage_banner("x") is None
    # the status line stays silent on a called book (the banner and notes carry it)
    assert bv.status_line_text(c) is None


def test_notify_notes_and_banner_say_leverage():
    sz = _lev_sz()
    budget = {"state": "called", "reason": LEV_REASON, "called_by": "leverage",
              "leverage": HOT_X, "leverage_max": LIMIT, "basis_source": "journal"}
    html = notify._budget_notes(sz, budget, is_pick=True)
    assert "leverage" in html and (_html.escape("2.25×") in html or "2.25×" in html)
    assert NET_ZERO not in html
    banner = notify._budget_banner(budget, "this list")
    assert "leverage" in banner and NET_ZERO not in banner
    assert _html.escape(hr.leverage_banner_text(HOT_X, "journal", LIMIT)) in banner
    # controls: a net-zero called budget and a bare exhausted marker keep their wording
    plain_b = {"state": "called", "reason": dbud.CALLED_REASON}
    assert NET_ZERO in notify._budget_banner(plain_b, "this list")
    assert NET_ZERO in notify._budget_notes({"budget_exhausted": True}, plain_b)
    assert "leverage" not in notify._budget_notes({"budget_exhausted": True}, plain_b)


# ------------------------------------------------------ cron <-> app parity
def _run_cron(monkeypatch, eff, trades, now, saved):
    monkeypatch.setattr(hae.db, "load_trades_or_none", lambda: trades)
    monkeypatch.setattr(hae.db, "load_budget_allocations_or_none", lambda d: {})

    def _save(rows):
        saved.extend(rows)
        return {"attempted": len(rows), "saved": len(rows), "error": None,
                "dropped_invalid": 0, "skipped_non_trading": 0}
    monkeypatch.setattr(hae.db, "save_budget_allocations", _save)
    item = _pick("CCC", 80)
    out = hae.run_daily_budget(MON, now, eff["budget_inputs"], [("pick", item)], [])
    return out, item


@pytest.mark.parametrize("scenario, called", [(HOT, True), (COOL, False)])
def test_cron_and_app_agree_on_the_leverage_hold(monkeypatch, scenario, called):
    eff, app_out, trades, now = _world(**scenario)
    saved: list = []
    cron_out, cron_item = _run_cron(monkeypatch, eff, trades, now, saved)
    cache, b = app_out["cache"], cron_out["budget"]
    app_sz = app_out["brief"]["grow_today"]["new_picks"][0]["sizing"]
    assert cache["state"] == b["state"] == ("called" if called else "ok")
    for k in ("called_by", "leverage", "leverage_max"):
        assert cache.get(k) == b.get(k), k
    assert app_sz.get("shares") == cron_item["sizing"].get("shares")
    assert app_sz.get("budget_leverage_held") == cron_item["sizing"].get("budget_leverage_held")
    assert bv.rec_budget_state(app_sz) == bv.rec_budget_state(cron_item["sizing"])
    if called:
        assert b["called_by"] == "leverage" and b["reason"] == cache["reason"]
        assert not saved                              # a held size is never written
        # the email's wording is leverage, not "net capital is at or below zero"
        banner = notify._budget_banner(b, "this morning's emails")
        assert "leverage" in banner and NET_ZERO not in banner
        notes = notify._budget_notes(cron_item["sizing"], b)
        assert "leverage" in notes and NET_ZERO not in notes
    else:
        assert saved
    json.dumps(b)


def test_the_cron_budget_paths_all_go_through_reconciled_basis():
    # parity is by construction: the cron's only budget-basis call is reconciled_basis
    src = (ROOT / "stock_analyzer" / "headless_alert_engine.py").read_text(encoding="utf-8")
    assert "_effective_capital.reconciled_basis(" in src
    assert "budget_basis(" not in src.replace("reconciled_basis", "")
    # and the app's three sites are budget_view's, which call reconciled_basis too
    bsrc = (ROOT / "stock_analyzer" / "budget_view.py").read_text(encoding="utf-8")
    assert bsrc.count("effective_capital.reconciled_basis(") == 3


# ------------------------------------------------------- app wiring (structural)
def _app_src():
    return (ROOT / "app.py").read_text(encoding="utf-8")


def test_app_renders_the_leverage_banner_on_grow_today_watchlist_and_analysis():
    src = _app_src()
    assert src.count("_budget_view.leverage_banner(") >= 3
    # the retired constant is not read in app.py / cron_runner.py (the name is split so
    # this file never carries it)
    old = "NEW_BUY_LEVERAGE_" + "STOPGAP_X"
    assert old not in src
    assert old not in (ROOT / "cron_runner.py").read_text(encoding="utf-8")
    # the Analysis scorecard passes the cache's called_by
    assert "called_by=" in src


def test_shown_text_never_prints_a_held_figure_below_the_limit():
    assert ls.shown_text(2.24) == "2.24"
    assert ls.shown_text(2.5) == "2.50"
    assert ls.shown_text(2.25) == "2.25"
    # not held (under the limit): never rounded up to the limit
    assert ls.shown_text(2.2496, held=False) == "2.2496"
    assert ls.shown_text(2.2496, 2.25) == "2.2496"           # held None: decided by the figure
    # held: never printed under the limit
    assert float(ls.shown_text(2.2499999, 2.25, held=True)) >= 2.25
    banner = hr.leverage_banner_text(2.2504, "journal")
    assert "2.25×" in banner and "at or above" in banner

"""LeverageLimits B-core, tests FIRST (docs/plans/leverage-limits-b-core-spec.md section F):
the FLOW layer, through the real pipelines (`effective_capital.reconciled_basis`,
`budget_view.postpass` / `plan_downstream`, the cron's `headless_alert_engine.run_daily_budget`).

Covers section F items 3 (a BUY logged today counts once in each room), 4 (late logs, weekend,
DST), 6 (the cron's pass 2), 7 (the broker source), 10 (app vs cron parity), 11 (pins),
15 (Research / Analysis) and 17 (measurements unchanged; B adds no ledger writer).
The pure layer is in tests/test_leverage_limits_core.py.

Scenario world: tickers AAA / BBB priced $100; a Robinhood sync = a positions snapshot plus a
broker-note cash record (same helper shape as tests/test_effective_capital.py). Limit L = 2.25.
Rule 1 of this pass: the new module is never imported at module top.
"""
import copy
import datetime
import itertools
import json
import re
from pathlib import Path

import pandas as pd
import pytest

import cron_runner as cr
from stock_analyzer import broker_frame as bf
from stock_analyzer import budget_view as bv
from stock_analyzer import buy_size as bs
from stock_analyzer import daily_budget as dbud
from stock_analyzer import effective_capital as ec
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import hold_reasons as hr
from stock_analyzer import margin
from stock_analyzer.constants import ACCOUNT_CASH_STALE_DAYS, BUDGET_PARTIAL_MIN_FRACTION
from stock_analyzer.daily_briefing import SIZING_FORMULA_VERSION
from tests.test_buy_decision import TICKER, _decide, _held_book, _rv

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
PX = {"AAA": 100.0, "BBB": 100.0}
_TRADE_COLS = ["traded_at", "action", "ticker", "shares", "price", "traded_at_time_kind"]
MON = datetime.date(2026, 11, 16)           # a Monday; EST (UTC-5)
TUE = datetime.date(2026, 11, 17)


# ------------------------------------------------------------------ helpers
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
            "grow_today": {"tone": "bull", "new_picks": list(picks),
                           "add_positions": [], "overflow_picks": []}}


def _world(holdings, cash, cash_at, snap, snap_at, rows, now_iso, today=MON, px=None,
           allocs=None, brief=None):
    """-> (eff, postpass output, trades_df, now); the REAL resolve + postpass. Gross is the
    PRICED holdings only (an unpriced holding is not in the book's value)."""
    px = PX if px is None else px
    hold = pd.DataFrame(holdings, columns=["Ticker", "Shares"])
    gross = sum(sh * px[t] for t, sh in holdings if t in px)
    cash_rec = {"cash_balance": cash, "note": bf.BROKER_CASH_NOTE, "updated_at": cash_at}
    snapshot = {"positions": dict(snap), "captured_at": snap_at,
                "account_ids": ["x"], "all_accounts_ok": True, "kinds": {}}
    now = _utc(now_iso)
    jnet, jstate = margin.resolve_net_capital(gross, cash_rec, ACCOUNT_CASH_STALE_DAYS, now)
    trades = _trades(rows)
    eff = ec.resolve(gross, cash_rec, jnet, jstate, snapshot, hold, px, now, trades_df=trades)
    out = bv.postpass(brief if brief is not None else _brief(), eff["budget_inputs"], trades,
                      {} if allocs is None else allocs, today, now)
    return eff, out, trades, now


def _basis_of(holdings, cash, snap, rows, now_iso="2026-11-16T18:00:00Z", px=None):
    """The `reconciled_basis` result of a broker-synced world (cash record 16:15Z, snapshot
    16:14Z, a Monday)."""
    eff, _out, trades, now = _world(holdings, cash, "2026-11-16T16:15:00Z", snap,
                                    "2026-11-16T16:14:00Z", rows, now_iso, px=px)
    return ec.reconciled_basis(eff["budget_inputs"], trades, MON, now), eff, trades, now


# ============================ 3. a BUY logged today counts ONCE in each room (through gross
# for the leverage room, through used_logged for the day budget)
# Book AAA 20 / BBB 80 @ $100 = 10,000, cash -4,000 (record 16:15Z): net / basis 6,000.
# A BUY of AAA 10 @ $100 filled 17:00Z (after the record) and logged: gross 11,000, the lag
# correction subtracts it from the basis (still 6,000), the cash record is before it.
BUY_BEFORE = dict(holdings=[("AAA", 30), ("BBB", 80)], cash=-4000.0,
                  cash_at="2026-11-16T16:15:00Z", snap={"AAA": 20, "BBB": 80},
                  snap_at="2026-11-16T16:14:00Z",
                  rows=[("2026-11-16T17:00:00Z", "BUY", "AAA", 10, 100.0, "fill")],
                  now_iso="2026-11-16T18:00:00Z")
CONTROL = dict(BUY_BEFORE, holdings=[("AAA", 20), ("BBB", 80)], rows=[])
# basis 6,000: L x basis = 13,500 -> room 3,500 (control) / 2,500 (with the BUY);
# the day budget 40% = 2,400 -> left 2,400 (control) / 1,400 (with the BUY logged).


def test_a_buy_logged_today_counts_once_in_each_room():
    c0 = _world(**CONTROL)[1]["cache"]
    c1 = _world(**BUY_BEFORE)[1]["cache"]
    assert c1["basis"] == pytest.approx(6000.0) and c1["used_logged"] == pytest.approx(1000.0)
    assert c0.get("leverage_room") == pytest.approx(3500.0)      # 13,500 - 10,000
    assert c1.get("leverage_room") == pytest.approx(2500.0)      # 13,500 - 11,000
    assert c0["left"] == pytest.approx(2400.0) and c1["left"] == pytest.approx(1400.0)
    # each room fell by the BUY exactly once
    assert c0["leverage_room"] - c1["leverage_room"] == pytest.approx(1000.0)
    assert c0["left"] - c1["left"] == pytest.approx(1000.0)
    # no candidates: nothing is charged beyond the room itself
    assert c1.get("leverage_left") == pytest.approx(2500.0)


def test_an_emailed_allocation_then_logged_is_charged_once_in_each_room():
    alloc = {"AAA": {"shares": 10, "dollars": 1000.0}}
    # emailed, NOT yet logged (control book): both rooms are charged the $1,000 once
    pre = _world(allocs=alloc, **CONTROL)[1]["cache"]
    assert pre.get("leverage_left") == pytest.approx(2500.0)     # 3,500 - 1,000
    assert pre["left"] == pytest.approx(1400.0)                   # 2,400 - 1,000
    # then the owner logs the buy: the allocation is replaced by the logged buy, so the room
    # left is the same number, reached through gross / used_logged instead
    post = _world(allocs=alloc, **BUY_BEFORE)[1]["cache"]
    assert post["used_allocated"] == 0.0
    assert post.get("leverage_left") == pytest.approx(2500.0)    # 13,500 - 11,000 (gross)
    assert post["left"] == pytest.approx(1400.0)                  # 2,400 - 1,000 (used_logged)
    assert post["leverage_left"] == pytest.approx(pre["leverage_left"])
    assert post["left"] == pytest.approx(pre["left"])


def test_the_cache_and_the_broker_fields_carry_the_leverage_room():
    out = _world(**BUY_BEFORE)[1]
    cache = out["cache"]
    assert cache.get("leverage_room") == pytest.approx(2500.0)
    assert cache.get("leverage_left") == pytest.approx(2500.0)
    json.dumps(cache)                                            # primitives only
    eff, _o, trades, now = _world(**BUY_BEFORE)
    basis = ec.reconciled_basis(eff["budget_inputs"], trades, MON, now)
    assert ec.broker_fields(basis).get("leverage_room") == pytest.approx(2500.0)
    assert ec.broker_fields({"state": "ok"}).get("leverage_room") is None


def test_the_cron_budget_log_suffix_shows_the_leverage_figures():
    # the Railway live check: " leverage=2.00 limit=2.25 lev_left=1500"
    b = {"basis_source": "journal", "broker_gap": 0.0, "leverage": 2.0, "leverage_max": 2.25,
         "leverage_left": 1500.0}
    got = ec.budget_log_suffix(b)
    assert got.startswith(" · basis_source=journal broker_gap=0.00")
    assert got.endswith(" leverage=2.00 limit=2.25 lev_left=1500")
    bare = ec.budget_log_suffix({"basis_source": "journal", "broker_gap": 0.0})
    assert bare.endswith(" leverage=n/a limit=n/a lev_left=n/a")


# ============================ 4. late logs, weekend / Monday, DST
def _late_world(kind, record, today, now_iso):
    """A BUY or SELL traded Mon 11-16 17:00Z, with the cash record BEFORE the fill (16:15Z) or
    AFTER it (21:15Z); the visit is Mon evening (timely) or Tue 09:45 ET (logged a day late)."""
    if kind == "BUY":
        hold = [("AAA", 30), ("BBB", 80)]                     # the book after the BUY: 11,000
        before = dict(cash=-4000.0, snap={"AAA": 20, "BBB": 80})
        after = dict(cash=-5000.0, snap={"AAA": 30, "BBB": 80})
        row = ("2026-11-16T17:00:00Z", "BUY", "AAA", 10, 100.0, "fill")
    else:
        hold = [("AAA", 20), ("BBB", 70)]                     # the book after the SELL: 9,000
        before = dict(cash=-4000.0, snap={"AAA": 20, "BBB": 80})
        after = dict(cash=-3000.0, snap={"AAA": 20, "BBB": 70})
        row = ("2026-11-16T17:00:00Z", "SELL", "BBB", 10, 100.0, "fill")
    side = before if record == "before_fill" else after
    cash_at = "2026-11-16T16:15:00Z" if record == "before_fill" else "2026-11-16T21:15:00Z"
    snap_at = "2026-11-16T16:14:00Z" if record == "before_fill" else "2026-11-16T21:14:00Z"
    return _world(hold, side["cash"], cash_at, side["snap"], snap_at, [row], now_iso,
                  today=today)


@pytest.mark.parametrize("kind", ["BUY", "SELL"])
@pytest.mark.parametrize("record", ["before_fill", "after_fill"])
def test_a_trade_logged_a_day_late_reads_like_a_timely_one(kind, record):
    # basis 6,000 either way (the lag correction, or the record already holding the fill);
    # gross 11,000 (BUY) / 9,000 (SELL): room = 13,500 - gross = 2,500 / 4,500
    gross = 11000.0 if kind == "BUY" else 9000.0
    _e, mon, trades, _n = _late_world(kind, record, MON, "2026-11-16T22:00:00Z")
    _e, tue, trades_t, _n = _late_world(kind, record, TUE, "2026-11-17T14:45:00Z")
    for c in (mon["cache"], tue["cache"]):
        assert c["basis"] == pytest.approx(6000.0)
        assert c["leverage"] == pytest.approx(gross / 6000.0)
        assert c.get("leverage_room") == pytest.approx(13500.0 - gross)
    # the late visit's "today" is Tuesday: Monday's trade is not one of today's buys
    assert dbud.buys_on_et_day(trades_t, TUE) == {}
    assert dbud.buys_on_et_day(trades, MON) == ({"AAA": 1000.0} if kind == "BUY" else {})
    assert tue["cache"]["used_logged"] == 0.0
    assert tue["cache"]["left"] == pytest.approx(2400.0)        # a full day budget on Tuesday


# A 2.5x book (gross 10,000 / net 4,000) is CALLED under B (2.5 >= 2.25) and sized under the
# old 3.0x stopgap: the leverage is a property of the book + the basis, never of the clock.
HOT25 = dict(holdings=[("AAA", 20), ("BBB", 80)], cash=-6000.0)


@pytest.mark.parametrize("now_iso, today, cash_at, snap_at, rows", [
    ("2026-11-14T15:00:00Z", datetime.date(2026, 11, 14),          # Saturday visit
     "2026-11-13T21:15:00Z", "2026-11-13T21:14:00Z", []),
    ("2026-11-15T15:00:00Z", datetime.date(2026, 11, 15),          # Sunday visit
     "2026-11-13T21:15:00Z", "2026-11-13T21:14:00Z", []),
    ("2026-11-16T14:45:00Z", datetime.date(2026, 11, 16),          # Monday 09:45 ET
     "2026-11-13T21:15:00Z", "2026-11-13T21:14:00Z", []),
    ("2026-11-01T12:00:00Z", datetime.date(2026, 11, 1),           # DST fall-back Sunday, with
     "2026-10-30T21:15:00Z", "2026-10-30T21:14:00Z",               # a BUY logged late (filled
     [("2026-10-30T15:00:00Z", "BUY", "AAA", 5, 100.0, "fill")]),  # before the sync)
    ("2026-11-02T14:45:00Z", datetime.date(2026, 11, 2),           # the Monday after
     "2026-10-30T21:15:00Z", "2026-10-30T21:14:00Z",
     [("2026-10-30T15:00:00Z", "BUY", "AAA", 5, 100.0, "fill")]),
    ("2027-03-14T12:00:00Z", datetime.date(2027, 3, 14),           # DST spring-forward Sunday
     "2027-03-12T21:15:00Z", "2027-03-12T21:14:00Z", []),
    ("2027-03-15T13:45:00Z", datetime.date(2027, 3, 15),           # Mon 09:45 ET (EDT)
     "2027-03-12T21:15:00Z", "2027-03-12T21:14:00Z",
     [("2027-03-12T15:00:00Z", "BUY", "AAA", 5, 100.0, "fill")]),
])
def test_a_2_5x_book_is_called_on_every_visit_day(now_iso, today, cash_at, snap_at, rows):
    _e, out, _t, _n = _world(HOT25["holdings"], HOT25["cash"], cash_at,
                             {"AAA": 20, "BBB": 80}, snap_at, rows, now_iso, today=today)
    c = out["cache"]
    assert c["state"] == "called" and c["called_by"] == "leverage"
    assert c["leverage"] == pytest.approx(2.5) and c["leverage_max"] == 2.25
    assert "at or above your 2.25× limit" in c["reason"]
    assert c["lag_adjustment"] == 0.0


# ============================ 6. the cron's pass 2 (the trap): logged {X: $100}; emailed X
# sized $1,000; leverage room $1,500; other candidate Y at $1,000 x 1.
CRON_TODAY = datetime.date(2026, 10, 16)
CRON_NOW = datetime.datetime(2026, 10, 16, 13, 50, tzinfo=datetime.timezone.utc)   # 09:50 ET
_TRADE5 = ["traded_at", "action", "ticker", "shares", "price"]
_X_LOGGED = [["2026-10-16T13:30:00+00:00", "BUY", "X", 1, 100.0]]   # before the 13:45Z record


def _cron_inputs(gross, net=10000.0):
    """Basis 10,000 (journal): room = 22,500 - gross; the cash record (13:45Z) is after any
    trade logged today (13:30Z), so no lag correction."""
    return {"gross_book": gross, "net_capital": net, "basis_state": "levered",
            "cash_balance": net - gross, "cash_as_of": "2026-10-16T13:45:00+00:00"}


def _cron_pick(tk, comp, shares, price):
    p = _pick(tk, comp, shares, price)
    p["asset_type"] = "stock"
    return p


def _run_cron(monkeypatch, gross, emailed, others, logged_rows=()):
    trades = pd.DataFrame(list(logged_rows), columns=_TRADE5)
    saved = []
    monkeypatch.setattr(hae.db, "load_trades_or_none", lambda: trades)
    monkeypatch.setattr(hae.db, "load_budget_allocations_or_none", lambda d: {})

    def _save(rows):
        saved.extend(rows)
        return {"attempted": len(rows), "saved": len(rows), "error": None,
                "dropped_invalid": 0, "skipped_non_trading": 0}
    monkeypatch.setattr(hae.db, "save_budget_allocations", _save)
    out = hae.run_daily_budget(CRON_TODAY, CRON_NOW, _cron_inputs(gross), emailed, others)
    return out, saved


@pytest.mark.parametrize("x_logged", [True, False])
def test_pass_2_charges_pass_1s_size_to_the_leverage_room(monkeypatch, x_logged):
    # room 1,500 (gross 21,000). Pass 1 sizes X at $1,000 (room left 500). Pass 2 must see
    # that $1,000 as committed (the leverage room is a STOCK: pass 1's size is not in gross
    # yet) -> Y's $1,000 does not fit: exhausted_by leverage_room. (At HEAD Y is sized.)
    x, y = _cron_pick("X", 80, 10, 100.0), _cron_pick("Y", 70, 1, 1000.0)
    out, saved = _run_cron(monkeypatch, 21000.0, [("pick", x)], [("pick", y)],
                           _X_LOGGED if x_logged else ())
    per = out["per_ticker"]
    assert per["X"]["status"] == dbud.SIZED and per["X"]["shares"] == 10
    assert per["Y"]["status"] == dbud.BUDGET_EXHAUSTED
    assert per["Y"]["exhausted_by"] == "leverage_room"
    assert "shares" not in y["sizing"] and y["sizing"]["budget_leverage_held"] is True
    assert [r["ticker"] for r in saved] == ["X"]                # others are never written


@pytest.mark.parametrize("x_logged", [True, False])
def test_pass_2_counts_pass_1s_size_once_not_twice(monkeypatch, x_logged):
    # room 2,000 (gross 20,500): X's $1,000 leaves exactly $1,000 for Y's $1,000 -> sized. A
    # double count (logged side AND committed, or alloc2 AND committed) would exhaust Y.
    x, y = _cron_pick("X", 80, 10, 100.0), _cron_pick("Y", 70, 1, 1000.0)
    out, _saved = _run_cron(monkeypatch, 20500.0, [("pick", x)], [("pick", y)],
                            _X_LOGGED if x_logged else ())
    assert out["per_ticker"]["Y"]["status"] == dbud.SIZED
    assert out["per_ticker"]["Y"]["shares"] == 1
    assert out["budget"].get("leverage_left") == pytest.approx(1000.0)   # pass 1's own: 2,000 - 1,000


def test_the_budget_dict_carries_the_room_left(monkeypatch):
    x = _cron_pick("X", 80, 10, 100.0)
    out, _s = _run_cron(monkeypatch, 21000.0, [("pick", x)], [])
    b = out["budget"]
    assert b["state"] == "ok"
    assert b.get("leverage_room") == pytest.approx(1500.0)
    assert b.get("leverage_left") == pytest.approx(500.0)        # 1,500 - X's 1,000
    json.dumps(b)


def test_the_crash_dict_carries_leverage_left_none(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(hae, "_run_daily_budget", boom)
    out = hae.run_daily_budget(CRON_TODAY, CRON_NOW, {}, [], [])
    assert "leverage_left" in out["budget"] and out["budget"]["leverage_left"] is None


def test_a_leverage_cut_is_not_called_the_rooms_emailed_sizes(monkeypatch):
    # X wants 20 sh ($2,000), the leverage room is $1,500 -> 15 sh cut by leverage: the 9:50
    # "Today's used budget includes the email" line must not claim it (budget["limited"] False)
    x = _cron_pick("X", 80, 20, 100.0)
    out, _s = _run_cron(monkeypatch, 21000.0, [("pick", x)], [])
    assert out["per_ticker"]["X"]["shares"] == 15
    assert out["per_ticker"]["X"]["cut_by"] == "leverage"
    assert out["budget"]["limited"] is False
    # control: a DAY-budget cut (room huge, a $5,000 ask against 4,000) is still "limited"
    x2 = _cron_pick("X", 80, 50, 100.0)
    out2, _s2 = _run_cron(monkeypatch, 10000.0, [("pick", x2)], [])
    assert out2["per_ticker"]["X"]["shares"] == 40
    assert out2["budget"]["limited"] is True


# ============================ 7. the broker source (a frame-bound basis, through
# effective_capital.reconciled_basis). Base: journal AAA 20 / BBB 80, cash -4,000; Robinhood
# holds BBB 70 -> adjust +1,000, basis = min(6,000, 10,000 - 4,000 - 1,000) = 5,000 (broker).
BASE_H = [("AAA", 20), ("BBB", 80)]
BASE_SNAP = {"AAA": 20, "BBB": 70}


def _expect(res, gross, *, basis):
    assert res["state"] == "ok" and res["source"] == "broker", res
    assert res["basis"] == pytest.approx(basis)
    assert res.get("leverage_gross") == pytest.approx(gross)
    assert res.get("leverage") == pytest.approx(gross / basis)
    assert res.get("leverage_room") == pytest.approx(2.25 * basis - gross)


def test_broker_source_base_gross_is_the_brokers_positions():
    b, *_ = _basis_of(BASE_H, -4000.0, BASE_SNAP, [])
    _expect(b, 9000.0, basis=5000.0)                            # room 11,250 - 9,000 = 2,250


@pytest.mark.parametrize("kind", ["fill", "recorded"])
def test_a_post_sync_buy_certain_or_unknown_time_is_in_the_gross(kind):
    # AAA 10 @ $100 filled 17:00Z (a "recorded" row on the sync's own ET day is of UNKNOWN
    # time): journal AAA 30 / BBB 80 = 11,000, adjust = 1,000 (AAA) + 1,000 (BBB) = 2,000,
    # basis = min(7,000 - 1,000, 11,000 - 4,000 - 2,000) = 5,000 (broker); the gross adds the
    # BUY back: 11,000 - 2,000 + 1,000 = 10,000 (leverage 2.0, room 11,250 - 10,000 = 1,250)
    b, *_ = _basis_of([("AAA", 30), ("BBB", 80)], -4000.0, BASE_SNAP,
                      [("2026-11-16T17:00:00Z", "BUY", "AAA", 10, 100.0, kind)])
    _expect(b, 10000.0, basis=5000.0)


# Sold-BBB book: journal AAA 20 / BBB 70 = 9,000; Robinhood AAA 5 / BBB 80 -> adjust =
# +1,500 (AAA) - 1,000 (BBB) = 500; cash -4,000 -> frame basis 9,000 - 4,000 - 500 = 4,500.
SELL_H = [("AAA", 20), ("BBB", 70)]
SELL_SNAP = {"AAA": 5, "BBB": 80}


def test_a_post_sync_sell_of_unknown_time_is_not_subtracted():
    b, *_ = _basis_of(SELL_H, -4000.0, SELL_SNAP,
                      [("2026-11-16T17:00:00Z", "SELL", "BBB", 10, 100.0, "recorded")])
    _expect(b, 8500.0, basis=4500.0)                            # 9,000 - 500; the SELL stays in


def test_a_post_sync_sell_of_certain_time_is_subtracted():
    b, *_ = _basis_of(SELL_H, -4000.0, SELL_SNAP,
                      [("2026-11-16T17:00:00Z", "SELL", "BBB", 10, 100.0, "fill")])
    _expect(b, 7500.0, basis=4500.0)                            # 9,000 - 500 - 1,000


def test_a_split_excluded_tickers_rows_are_skipped():
    # AAA split after the sync (journal 40, Robinhood 20: excluded from the adjust). Its BUY
    # of 5 @ $100 is already in the journal's AAA: adding it again would double count.
    # gross 12,000 - adjust 1,000 (BBB) = 11,000; basis min(8,000 - 500, 12,000 - 4,000 - 1,000)
    rows = [("2026-11-16T17:00:00Z", "SPLIT", "AAA", 40, 0.0, "fill"),
            ("2026-11-16T17:30:00Z", "BUY", "AAA", 5, 100.0, "fill")]
    b, eff, *_ = _basis_of([("AAA", 40), ("BBB", 80)], -4000.0, {"AAA": 20, "BBB": 70}, rows)
    assert [e["ticker"] for e in eff["frame"]["excluded"]] == ["AAA"]
    _expect(b, 11000.0, basis=7000.0)


@pytest.mark.parametrize("act", ["BUY", "SELL"])
def test_an_unpriced_tickers_rows_are_skipped(act):
    # CCC has no price: left out of the adjust AND out of the gross, so neither its BUY nor
    # its SELL may be applied to a gross that never held it.
    px = dict(PX)                                               # no CCC price
    if act == "BUY":
        holdings, snap = BASE_H + [("CCC", 5)], dict(BASE_SNAP)
    else:
        holdings, snap = list(BASE_H), dict(BASE_SNAP, CCC=5)
    rows = [("2026-11-16T17:00:00Z", act, "CCC", 5, 100.0, "fill")]
    b, eff, *_ = _basis_of(holdings, -4000.0, snap, rows, px=px)
    assert eff["frame"]["unpriced"] == ["CCC"]
    _expect(b, 9000.0, basis=5000.0)


def test_an_unreadable_trade_log_is_unknown():
    _b, eff, _t, now = _basis_of(BASE_H, -4000.0, BASE_SNAP, [])
    none = ec.reconciled_basis(eff["budget_inputs"], None, MON, now)
    assert none["state"] == "unknown"
    junk = pd.DataFrame([["not-a-time", "BUY", "AAA", 1, 100.0, "fill"]],
                        columns=_TRADE_COLS)
    assert ec.reconciled_basis(eff["budget_inputs"], junk, MON, now)["state"] == "unknown"


def test_broker_post_sync_is_the_trades_after_the_frames_snapshot():
    # the broker still holds the SELL's BBB share (a -1 share row): the SELL is subtracted
    frame = {"state": "ok", "captured_at": pd.Timestamp("2026-11-16T16:14:00Z"),
             "unpriced": ["CCC"], "excluded": [{"ticker": "AAA"}],
             "rows": [{"ticker": "BBB", "diff": -1.0, "price": 100.0, "dollars": -100.0}]}
    rows = [("2026-11-16T17:00:00Z", "BUY", "AAA", 10, 100.0, "fill"),       # excluded
            ("2026-11-16T17:00:00Z", "BUY", "CCC", 5, 100.0, "fill"),        # unpriced
            ("2026-11-16T17:00:00Z", "BUY", "BBB", 2, 100.0, "fill"),
            ("2026-11-16T17:05:00Z", "SELL", "BBB", 1, 100.0, "fill"),
            ("2026-11-16T17:10:00Z", "BUY", "BBB", 1, 100.0, "recorded")]    # unknown time
    got = ec.broker_post_sync(_trades(rows), frame)
    assert got["buy"] == pytest.approx(200.0) and got["sell"] == pytest.approx(100.0)
    assert got["unknown_buy"] == pytest.approx(100.0) and got["unknown_sell"] == 0.0
    assert got["unknown_tickers"] == ["BBB"]
    assert got["sell_uncapped"] == pytest.approx(100.0)
    # the same log with NO BBB row in the frame (the books agree on BBB): nothing to subtract
    got0 = ec.broker_post_sync(_trades(rows), dict(frame, rows=[]))
    assert got0["sell"] == 0.0 and got0["sell_uncapped"] == pytest.approx(100.0)
    assert got0["buy"] == pytest.approx(200.0)                  # BUYs are untouched


@pytest.mark.parametrize("frame", [
    None, "x", {"state": "no_snapshot"},
    {"state": "ok", "captured_at": None, "unpriced": [], "excluded": []},
])
def test_broker_post_sync_is_none_without_a_usable_frame(frame):
    assert ec.broker_post_sync(_trades([]), frame) is None


def test_broker_post_sync_is_none_for_an_unreadable_log():
    frame = {"state": "ok", "captured_at": pd.Timestamp("2026-11-16T16:14:00Z"),
             "unpriced": [], "excluded": []}
    assert ec.broker_post_sync(None, frame) is None


# A SELL that really filled BEFORE the sync but carries a later fill time leaves no frame row
# (the books agree on it): the snapshot is already net of it, so subtracting it again would
# under-read the gross and fail open. A SELL is subtracted only as far as the frame shows the
# broker still holding those shares (that ticker's row has dollars < 0).
def test_a_sell_the_snapshot_already_reflects_is_not_subtracted_twice():
    # journal AAA 20 / BBB 70 = 9,000, Robinhood the same, cash -4,000 (basis 5,000); a $1,000
    # BBB SELL is timed after the sync. Gross must read 9,000 (not 8,000): room 11,250 - 9,000
    b, *_ = _basis_of([("AAA", 20), ("BBB", 70)], -4000.0, {"AAA": 20, "BBB": 70},
                      [("2026-11-16T17:00:00Z", "SELL", "BBB", 10, 100.0, "fill")])
    _expect(b, 9000.0, basis=5000.0)
    assert b["leverage_room"] == pytest.approx(2250.0)
    assert b["leverage"] == pytest.approx(1.8)


def test_a_sell_larger_than_the_shortfall_is_capped_at_the_shortfall():
    # Robinhood holds BBB 75 vs the journal's 70 (a 5-share, $500 shortfall); the SELL is 10
    # shares ($1,000): only the $500 the snapshot still holds comes off
    b, eff, *_ = _basis_of([("AAA", 20), ("BBB", 70)], -4000.0, {"AAA": 20, "BBB": 75},
                           [("2026-11-16T17:00:00Z", "SELL", "BBB", 10, 100.0, "fill")])
    assert b["state"] == "ok" and b["source"] == "broker", b
    assert b["leverage_gross"] == pytest.approx(9500.0 - 500.0)
    post = ec.broker_post_sync(_trades([("2026-11-16T17:00:00Z", "SELL", "BBB", 10, 100.0,
                                         "fill")]), eff["frame"])
    assert post["sell"] == pytest.approx(500.0) and post["sell_uncapped"] == pytest.approx(1000.0)


@pytest.mark.parametrize("row", [
    {"ticker": "BBB", "dollars": 500.0},         # the broker holds LESS than the journal
    {"ticker": "BBB", "dollars": 0.0},
    {"ticker": "BBB"},                           # no dollars
    {"ticker": "BBB", "dollars": "n/a"},         # not a number
    {"ticker": "BBB", "dollars": float("nan")},
    {"ticker": "AAA", "dollars": -1000.0},       # a row for another ticker
])
def test_a_sell_with_no_usable_shortfall_row_subtracts_nothing(row):
    frame = {"state": "ok", "captured_at": pd.Timestamp("2026-11-16T16:14:00Z"),
             "unpriced": [], "excluded": [], "rows": [row]}
    got = ec.broker_post_sync(
        _trades([("2026-11-16T17:00:00Z", "SELL", "BBB", 10, 100.0, "fill")]), frame)
    assert got["sell"] == 0.0 and got["sell_uncapped"] == pytest.approx(1000.0)


def test_trades_after_split_adds_sell_by_ticker_and_changes_nothing_else():
    cut = pd.Timestamp("2026-11-16T16:14:00Z")
    t = _trades([("2026-11-16T17:00:00Z", "SELL", "AAA", 3, 100.0, "fill"),
                 ("2026-11-16T17:05:00Z", "SELL", "AAA", 2, 100.0, "fill"),
                 ("2026-11-16T17:00:00Z", "SELL", "BBB", 1, 100.0, "fill"),
                 ("2026-11-16T17:10:00Z", "SELL", "BBB", 4, 100.0, "recorded"),  # unknown time
                 ("2026-11-16T17:00:00Z", "BUY", "BBB", 2, 100.0, "fill")])
    got = dbud.trades_after_split(t, None, cut)
    assert got["sell_by_ticker"] == {"AAA": pytest.approx(500.0), "BBB": pytest.approx(100.0)}
    assert got["sell"] == pytest.approx(600.0) and got["unknown_sell"] == pytest.approx(400.0)
    assert got["buy_shares_by_ticker"] == {"BBB": 2.0}          # C5-2b: the gap-buy cap's input
    assert {k: v for k, v in got.items()
            if k not in ("sell_by_ticker", "buy_shares_by_ticker")} == {
        "buy": 200.0, "sell": 600.0, "unknown_buy": 0.0, "unknown_sell": 400.0,
        "unknown_tickers": ["BBB"]}
    skipped = dbud.trades_after_split(t, None, cut, skip_tickers={"AAA"})
    assert skipped["sell_by_ticker"] == {"BBB": pytest.approx(100.0)}
    assert dbud.trades_after_split(_trades([]), None, cut)["sell_by_ticker"] == {}


def test_trades_after_split_skip_tickers_and_the_default_is_unchanged():
    cut = pd.Timestamp("2026-11-16T16:14:00Z")
    t = _trades([("2026-11-16T17:00:00Z", "BUY", "AAA", 10, 100.0, "fill"),
                 ("2026-11-16T17:00:00Z", "BUY", "BBB", 2, 100.0, "fill")])
    base = dbud.trades_after_split(t, None, cut)
    assert base["buy"] == pytest.approx(1200.0)
    assert dbud.trades_after_split(t, None, cut, skip_tickers=()) == base
    skipped = dbud.trades_after_split(t, None, cut, skip_tickers={"AAA"})
    assert skipped["buy"] == pytest.approx(200.0)


# ============================ 10. app vs cron parity (port of the stopgap suite's parity test)
# HOT 2.5x (called); AT-ROOM 2.20x (gross 11,000 / net 5,000: room 250, day budget 2,000);
# COOL 1.25x (gross 10,000 / net 8,000: room 8,000, day budget 3,200).
HOT = dict(holdings=[("AAA", 20), ("BBB", 80)], cash=-6000.0)
AT_ROOM = dict(holdings=[("AAA", 30), ("BBB", 80)], cash=-6000.0)
COOL = dict(holdings=[("AAA", 20), ("BBB", 80)], cash=-2000.0)


def _parity(monkeypatch, scenario):
    hold = scenario["holdings"]
    snap = {t: s for t, s in hold}
    picks = (_pick("CCC", 80, 24, 100.0), _pick("DDD", 70, 2, 100.0))
    eff, app_out, trades, now = _world(hold, scenario["cash"], "2026-11-16T16:15:00Z", snap,
                                       "2026-11-16T16:14:00Z", [], "2026-11-16T18:00:00Z",
                                       brief=_brief(*copy.deepcopy(picks)))
    cron_items = [("pick", copy.deepcopy(p)) for p in picks]
    saved = []
    monkeypatch.setattr(hae.db, "load_trades_or_none", lambda: trades)
    monkeypatch.setattr(hae.db, "load_budget_allocations_or_none", lambda d: {})
    monkeypatch.setattr(hae.db, "save_budget_allocations",
                        lambda rows: saved.extend(rows) or {
                            "attempted": len(rows), "saved": len(rows), "error": None,
                            "dropped_invalid": 0, "skipped_non_trading": 0})
    cron_out = hae.run_daily_budget(MON, now, eff["budget_inputs"], cron_items, [])
    return app_out, cron_out, cron_items, saved


_PARITY_FLAGS = ("shares", "budget_exhausted", "budget_leverage_held", "budget_leverage_by",
                 "budget_leverage_capped", "budget_floor_shares", "budget_full_shares",
                 "budget_capped", "budget_uncapped_shares", "budget_leverage_max")


def _assert_parity(app_out, cron_out, cron_items):
    cache, b = app_out["cache"], cron_out["budget"]
    assert cache["state"] == b["state"]
    for k in ("called_by", "leverage", "leverage_max", "leverage_room", "leverage_left",
              "left", "basis_source"):
        assert cache.get(k) == b.get(k), k
    assert cache["per_ticker"] == cron_out["per_ticker"]
    app_sz = {it["ticker"]: it["sizing"] for it in app_out["brief"]["grow_today"]["new_picks"]}
    for _k, it in cron_items:
        tk = it["ticker"]
        for f in _PARITY_FLAGS:
            assert app_sz[tk].get(f) == it["sizing"].get(f), (tk, f)
        assert bv.rec_budget_state(app_sz[tk]) == bv.rec_budget_state(it["sizing"])


def test_app_and_cron_agree_on_a_hot_book(monkeypatch):
    app_out, cron_out, items, saved = _parity(monkeypatch, HOT)
    assert app_out["cache"]["state"] == "called"                 # 2.5x >= 2.25x
    assert app_out["cache"]["called_by"] == "leverage"
    _assert_parity(app_out, cron_out, items)
    assert not saved                                             # a held size is never written


def test_app_and_cron_agree_at_room(monkeypatch):
    app_out, cron_out, items, saved = _parity(monkeypatch, AT_ROOM)
    c = app_out["cache"]
    assert c["state"] == "ok" and c.get("leverage_room") == pytest.approx(250.0)
    sz = {it["ticker"]: it["sizing"] for it in app_out["brief"]["grow_today"]["new_picks"]}
    # CCC wants 24 sh: the room buys 2 (< 25% of 24) -> held by the floor, spends nothing;
    # DDD's 2 sh ($200) then fits the $250
    assert "shares" not in sz["CCC"] and sz["CCC"]["budget_leverage_by"] == "floor"
    assert sz["CCC"]["budget_floor_shares"] == 2 and sz["CCC"]["budget_full_shares"] == 24
    assert sz["DDD"]["shares"] == 2
    assert c.get("leverage_left") == pytest.approx(50.0)         # 250 - 200
    _assert_parity(app_out, cron_out, items)


def test_app_and_cron_agree_on_a_cool_book(monkeypatch):
    app_out, cron_out, items, saved = _parity(monkeypatch, COOL)
    c = app_out["cache"]
    assert c["state"] == "ok" and c.get("leverage_room") == pytest.approx(8000.0)
    sz = {it["ticker"]: it["sizing"] for it in app_out["brief"]["grow_today"]["new_picks"]}
    assert sz["CCC"]["shares"] == 24 and sz["DDD"]["shares"] == 2
    assert c.get("leverage_left") == pytest.approx(5400.0)       # 8,000 - 2,400 - 200
    _assert_parity(app_out, cron_out, items)
    assert saved                                                 # sized names are written


# ============================ 11. pins
def test_the_sizing_versions_are_14():
    # 13 -> 14 with BuyWindowSplit Part 2 C3b-8b (2026-12-26)
    assert dbud.BUDGET_SIZING_VERSION == 14
    assert SIZING_FORMULA_VERSION == 14


def test_the_golden_fixture_carries_only_version_14():
    text = (ROOT / "tests" / "fixtures" / "grow_today_golden.json").read_text(encoding="utf-8")
    versions = set(re.findall(r'"sizing_version":\s*(\d+)', text))
    assert versions == {"14"}, versions   # 14 = C3b-8b (13 = C3b-8a, 12 = BuyWindowSplit Part 2 C3b-4, 11 = C5b rooms, 10 = LeverageLimits C4 drawdown tier, 9 = C5, 8 = B-core)


_REC_FLAGS = ("budget_unknown", "budget_leverage_held", "budget_exhausted",
              "budget_leverage_capped", "budget_capped", "budget_reserved")
_REC_CODES = ("budget_unknown", "budget_leverage_held", "budget_exhausted",
              "budget_leverage_capped", "budget_partial", "budget_reserved")


def test_rec_budget_state_agrees_between_app_and_cron_over_every_flag_combination():
    for n in range(len(_REC_FLAGS) + 1):
        for combo in itertools.combinations(_REC_FLAGS, n):
            sz = {f: True for f in combo}
            want = next((code for f, code in zip(_REC_FLAGS, _REC_CODES) if f in combo), None)
            assert bv.rec_budget_state(sz) == cr._rec_budget_state(sz) == want, combo
    both = {"budget_capped": True, "budget_leverage_capped": True}
    assert bv.rec_budget_state(both) == cr._rec_budget_state(both) == "budget_leverage_capped"
    assert bv.rec_budget_state({"budget_capped": True}) == "budget_partial"


def test_the_leverage_capped_code_is_a_known_budget_code():
    assert "budget_leverage_capped" in hr.BUDGET_CODES


# ============================ 15. Research / Analysis (buy_decision.research_view, buy_size)
RTODAY = datetime.date(2026, 12, 21)
LIM_TEXT = "the room left under your 2.25× leverage limit is under one share"


def _home(**kw):
    base = {"state": "ok", "reason": None, "called_by": None, "left": 1000.0,
            "leverage_left": 1000.0, "leverage_max": 2.25, "per_ticker": {},
            "day": RTODAY.isoformat()}
    base.update(kw)
    return base


def test_a_held_add_with_no_leverage_room_left_is_no_add_today():
    v = _rv(_decide(book=_held_book()), budget=_home(leverage_left=0.0), today=RTODAY)
    assert (v["badge"], v["tone"]) == ("No add today", "amber")
    assert v["title"] == f"No add today — {LIM_TEXT}"


def test_a_tie_of_zero_rooms_names_leverage():
    v = _rv(_decide(book=_held_book()), budget=_home(leverage_left=0.0, left=0.0),
            today=RTODAY)
    assert v["title"] == f"No add today — {LIM_TEXT}"


def test_a_spent_day_budget_with_leverage_room_still_says_the_day_budget():
    v = _rv(_decide(book=_held_book()), budget=_home(left=0.0), today=RTODAY)
    assert v["title"] == "No add today — today's new-position budget is used up"


def test_a_held_add_with_room_in_both_stands():
    assert _rv(_decide(book=_held_book()), budget=_home(), today=RTODAY)["badge"] == "Add today"


def test_a_held_add_called_by_the_limit_reads_the_limit():
    c = _home(state="called", called_by="leverage", left=0.0, leverage_left=0.0)
    v = _rv(_decide(book=_held_book()), budget=c, today=RTODAY)
    assert v["title"] == "No add today — account leverage is at or above your 2.25× limit"


def test_a_missing_cache_is_no_add_decision():
    v = _rv(_decide(book=_held_book()), budget=None, today=RTODAY)
    assert (v["badge"], v["tone"]) == ("No add decision", "grey")


def test_a_cache_from_yesterday_is_no_decision_not_built_yet():
    yesterday = (RTODAY - datetime.timedelta(days=1)).isoformat()
    v = _rv(_decide(book=_held_book()), budget=_home(day=yesterday), today=RTODAY)
    assert (v["badge"], v["tone"]) == ("No add decision", "grey")
    assert v["title"] == ("No decision — today's budget hasn't been built yet "
                          "(open 🏠 Home)")


def test_no_room_why_and_room_left():
    c = {"state": "ok", "left": 100.0, "leverage_left": 0.0, "leverage_max": 2.25,
         "day": RTODAY.isoformat()}
    assert bv.no_room_why(c) == LIM_TEXT
    assert bv.no_room_why(dict(c, leverage_left=500.0, left=0.0)) == (
        "today's new-position budget is used up")
    assert bv.no_room_why(dict(c, left=0.0)) == LIM_TEXT          # a tie names leverage
    assert bv.no_room_why(dict(c, leverage_left=500.0)) is None
    assert bv.no_room_why(dict(c, state="called")) is None
    assert bv.no_room_why(c, today=RTODAY) == LIM_TEXT
    assert bv.no_room_why(c, today=RTODAY + datetime.timedelta(days=1)) is None
    assert bv.no_room_why(None) is None
    assert bv.no_room_left(c) is True and bv.no_room_left(dict(c, leverage_left=5.0)) is False
    assert bv.room_left({"left": 100.0, "leverage_left": 50.0}) == pytest.approx(50.0)
    assert bv.room_left({"left": 30.0, "leverage_left": 50.0}) == pytest.approx(30.0)
    assert bv.room_left({"left": 30.0}) == pytest.approx(30.0)


# -- the not-held Buy: buy_size.research_gate over the plan's row
_PV, _NC = 14000.0, 10000.0
_EPOCH = 4
_R_TODAY = datetime.date(2026, 10, 16)
_R_NOW = datetime.datetime(2026, 10, 16, 15, 0, tzinfo=datetime.timezone.utc)   # 11:00 ET
_NO_TRADES = pd.DataFrame(columns=["traded_at", "action", "ticker", "shares", "price"])


def _ps(shares, price=100.0):
    return {"shares": shares, "risk_budget": 100.0, "actual_risk": shares * 4.0,
            "risk_per_share": 4.0, "total_cost": round(shares * price, 2),
            "portfolio_pct": round(shares * price / _PV * 100, 1),
            "risk_pct_actual": round(shares * 4.0 / _PV * 100, 2),
            "ceiling_pct": 15.0, "ceiling_capped": False, "uncapped_shares": shares,
            "uncapped_pct": 17.1, "capital_capped": False, "capital_pct": float(shares)}


def _ask_out(shares, price=100.0):
    ps = _ps(shares, price)
    return {"held": False, "ps": ps, "size_res": None, "no_size_reason": None,
            "ask": {"ticker": TICKER, "composite": 77.0, "price": price, "ps": ps}}


def _real_size(gross, shares):
    """`research_gate`'s `size` over the REAL Home cache and the REAL plan (net capital
    10,000 -> L x basis 22,500, day budget 4,000)."""
    inputs = {"gross_book": gross, "net_capital": _NC, "basis_state": "levered",
              "cash_balance": _NC - gross, "cash_as_of": "2026-10-16T13:45:00+00:00"}
    cache = bv.postpass(_brief(), inputs, _NO_TRADES, {}, _R_TODAY, _R_NOW)["cache"]
    ask = _ask_out(shares)
    plan = bv.plan_downstream(inputs, _NO_TRADES, {}, cache, _R_TODAY, _R_NOW, [ask["ask"]],
                              mirror_gt=True, independent=True, need_wl=True, wl_cache=None,
                              epoch=_EPOCH)
    return {"ask": ask, "plan": plan, "portfolio_value": _PV, "net_capital": _NC}


def test_a_not_held_buy_with_less_than_a_share_of_leverage_room_is_not_a_buy_today():
    # gross 22,450 -> room $50 < one $100 share
    size = _real_size(22450.0, 5)
    assert size["plan"]["results"][TICKER]["ps"] is None
    v = bs.research_gate(size, TICKER)
    assert v is not None and v["badge"] == "Not a buy today" and v["tone"] == "amber"
    assert v["title"] == f"Not a buy today — {LIM_TEXT}"


def test_a_not_held_buy_cut_by_the_leverage_room_stays_a_buy_today():
    # gross 21,000 -> room 1,500: 20 shares ($2,000) are cut to 15, still a size -> the gate
    # returns None and "Buy today" stands
    size = _real_size(21000.0, 20)
    row = size["plan"]["results"][TICKER]
    assert row["ps"]["shares"] == 15
    assert row["note"].startswith("Sized from the room left under your 2.25× leverage limit")
    assert bs.research_gate(size, TICKER) is None


def test_a_not_held_buy_with_room_in_both_is_left_alone():
    assert bs.research_gate(_real_size(14000.0, 5), TICKER) is None


def _hand_plan(row_extra):
    """A hand-built plan whose summary `left` (50) is under the ask's price (100): the old
    "today's room left is less than one share" branch would fire for it."""
    row = {"status": dbud.BUDGET_EXHAUSTED, "ps": None, "note": "", **row_extra}
    return {"ask": _ask_out(5),
            "plan": {"state": "ok", "reason": None, "summary": {"left": 50.0},
                     "results": {TICKER: row}},
            "portfolio_value": _PV, "net_capital": _NC}


def test_a_leverage_room_row_never_reads_todays_room_left_is_less_than_one_share():
    v = bs.research_gate(_hand_plan({"exhausted_by": "leverage_room",
                                     "leverage_max": 2.25}), TICKER)
    assert v["title"] == f"Not a buy today — {LIM_TEXT}"
    assert "less than one share" not in v["title"]


def test_a_leverage_floor_row_reads_the_floor():
    v = bs.research_gate(_hand_plan({"exhausted_by": "leverage_floor", "leverage_max": 2.25,
                                     "floor_shares": 1, "uncapped_shares": 5}), TICKER)
    pct = f"{BUDGET_PARTIAL_MIN_FRACTION * 100:g}"
    assert v["title"] == ("Not a buy today — the room left under your 2.25× leverage limit "
                          f"buys under {pct}% of its full size")


# ============================ 17. measurements unchanged; B adds no ledger writer
# The G-37 / G-37g "trend-held" ledger rows are written by gate_ledger / the cron lanes. B changes
# none of them: re-run tests/test_gate_ledger.py, tests/test_gate_ledger_composite_trust.py,
# tests/test_gate_ledger_readout.py, tests/test_gate_held_buys.py, tests/test_trend_hold_a1.py and
# tests/test_entry_holds_a1_wiring.py unchanged (the lead / test-runner does that).
def test_b_adds_no_gate_suppressions_writer():
    for name in ("leverage_limits.py", "daily_budget.py"):
        src = (ROOT / "stock_analyzer" / name).read_text(encoding="utf-8")
        assert "gate_suppressions" not in src, name
        assert "save_gate_suppressions" not in src, name


def test_allocate_writes_nothing(monkeypatch):
    from stock_analyzer import db

    def boom(*a, **k):
        raise AssertionError("allocate must not write")

    for fn in ("save_gate_suppressions", "save_budget_allocations", "save_recommendations"):
        monkeypatch.setattr(db, fn, boom, raising=False)
    cands = [{"ticker": "AAA", "composite": 80, "momentum": 1, "is_etf": False,
              "price": 100.0, "sizing": _pick("AAA", 80, 50, 100.0)["sizing"]},
             {"ticker": "BBB", "composite": 70, "momentum": 1, "is_etf": False,
              "price": 100.0, "sizing": _pick("BBB", 70, 5, 100.0)["sizing"]}]
    for room in (0.0, 300.0, 1e9):
        basis = {"state": "ok", "basis": 10000.0, "reason": None, "lag_adjustment": 0.0,
                 "leverage_room": room, "leverage_max": 2.25}
        res = dbud.allocate(basis, {}, {}, cands, committed=0.0)
        assert res["state"] == "ok"
    called = {"state": "called", "basis": 10.0, "called_by": "leverage", "reason": "x",
              "leverage_room": 0.0, "leverage_max": 2.25}
    assert dbud.allocate(called, {}, {}, cands, committed=0.0)["state"] == "called"


# ============================ the basis's own limit (C4's drawdown tier hand-built)
def test_after_buy_reads_the_basis_own_leverage_max():
    from stock_analyzer import leverage_limits as ll
    basis = {"state": "ok", "basis": 10000.0, "source": "journal", "leverage_gross": 17000.0,
             "leverage_max": 1.75}
    got = ll.after_buy(basis, 500.0)                       # 17,500 = 1.75 x 10,000 exactly
    assert got["limit"] == 1.75 and got["at_limit"] is True
    assert ll.after_buy(basis, 499.0)["at_limit"] is False
    # no / unreadable own limit -> the constant
    for bad in (None, "x", float("nan"), float("inf")):
        got = ll.after_buy(dict(basis, leverage_max=bad), 500.0)
        assert got["limit"] == 2.25 and got["at_limit"] is False


def test_a_called_entry_carries_the_basis_own_leverage_max():
    cands = [{"ticker": "AAA", "composite": 80, "momentum": 1, "is_etf": False,
              "price": 100.0, "sizing": _pick("AAA", 80, 5, 100.0)["sizing"]}]
    called = {"state": "called", "basis": 10.0, "called_by": "leverage", "reason": "x",
              "leverage_room": 0.0, "leverage_max": 1.75}
    res = dbud.allocate(called, {}, {}, cands, committed=0.0)
    assert res["per_ticker"]["AAA"]["leverage_max"] == 1.75
    assert res["per_ticker"]["AAA"]["called_by"] == "leverage"

"""LeverageReadoutStaleCashMix part (a), tests FIRST: `stock_analyzer.account_leverage`.

Every leverage / account-total / margin-call figure a page shows is the leverage LIMIT's own
figure (`effective_capital.reconciled_basis`), never journal MV + the raw synced cash. The raw mix
reads LOW after a post-sync margin BUY ((G+X)/(G+X+C), C not yet reduced by X): the unsafe
direction. Inputs here go through the REAL gate (`effective_capital.resolve` ->
`reconciled_basis`), shaped like app.py's `_effective_net_capital(...)["budget_inputs"]`.

Scenario world (Mon 2026-12-28, EST = UTC-5; tickers priced $100): cash record saved 16:15Z
(11:15 ET), Robinhood snapshot 16:14Z, "now" 18:00Z. Journal AAA 20 / BBB 80 = G 10,000 with cash
-4,000 -> equity (net capital) 6,000, leverage 1.667.
"""
import datetime
import inspect
import math

import pandas as pd
import pytest

from stock_analyzer import account_leverage as al
from stock_analyzer import broker_frame as bf
from stock_analyzer import cash_as_of as ca
from stock_analyzer import effective_capital as ec
from stock_analyzer import leverage_limits as ll
from stock_analyzer import margin, summary_view
from stock_analyzer.constants import (
    ACCOUNT_CASH_STALE_DAYS, FRAGILITY_PULLBACK_PCT, LEVERAGE_LIMIT_X,
    MARGIN_MAINTENANCE_RATE,
)

pytestmark = pytest.mark.fast

PX = {"AAA": 100.0, "BBB": 100.0, "CCC": 100.0, "DDD": 100.0}   # ZZZ is deliberately unpriced
_COLS = ["traded_at", "action", "ticker", "shares", "price", "traded_at_time_kind"]
MON = datetime.date(2026, 12, 28)
CA = "2026-12-28T16:15:00Z"          # the cash record's save (11:15 ET)
SA = "2026-12-28T16:14:00Z"          # the Robinhood snapshot
NOW = "2026-12-28T18:00:00Z"
STAMP = "2026-12-26T10:00:00Z"       # SnapTrade's own stamp, 54 h before the save: FLOORED
_UNSET = object()
MASK = lambda x: "•••"               # noqa: E731  (the page's privacy mask)


def _utc(s):
    return datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))


def _trades(rows):
    return pd.DataFrame([dict(zip(_COLS, r)) for r in rows], columns=_COLS)


def _world(holdings, cash, snap, rows, *, cash_at=CA, snap_at=SA, now_iso=NOW, px=None,
           as_of=_UNSET, trades_none=False):
    """The REAL gate over a scenario -> dict(basis, inputs, trades, now, mv, cash_rec).
    `snap` None = no Robinhood snapshot. `as_of` _UNSET = no `broker_as_of` key (LEGACY);
    a string = SnapTrade's stamp (FLOORED when 36 h+ before the save); None = unread."""
    prices = dict(PX, **(px or {}))
    hold = pd.DataFrame(holdings, columns=["Ticker", "Shares"])
    mv = sum(sh * prices[t] for t, sh in holdings if t in prices)
    rec = {"cash_balance": cash, "note": bf.BROKER_CASH_NOTE, "updated_at": cash_at}
    if as_of is not _UNSET:
        rec[ca.AS_OF_KEY] = as_of
    snapshot = (None if snap is None else
                {"positions": dict(snap), "captured_at": snap_at, "account_ids": ["x"],
                 "all_accounts_ok": True, "kinds": {}})
    now = _utc(now_iso)
    jnet, jstate = margin.resolve_net_capital(mv, rec, ACCOUNT_CASH_STALE_DAYS, now)
    tr = _trades(rows)
    eff = ec.resolve(mv, rec, jnet, jstate, snapshot, hold, prices, now, trades_df=tr,
                     cash_check=ca.decide(rec))
    bi = eff["budget_inputs"]
    basis = ec.reconciled_basis(bi, None if trades_none else tr, MON, now)
    return {"basis": basis, "inputs": bi, "trades": tr, "now": now, "mv": mv, "cash_rec": rec}


def _buy(when, tk, sh, kind="fill"):
    return (when, "BUY", tk, sh, 100.0, kind)


def _sell(when, tk, sh, kind="fill"):
    return (when, "SELL", tk, sh, 100.0, kind)


def _read(w):
    return al.read(w["basis"], w["inputs"].get("cash_balance"))


# ----------------------------------------------------------------- scenario tables
_SAME = {"AAA": 20, "BBB": 80}
_GAP = _buy("2026-12-28T14:00:00Z", "BBB", 10)       # between SnapTrade's stamp and the save
_AFTER = "2026-12-28T17:00:00Z"                      # after the 16:15Z save / 16:14Z snapshot

# kind -> (pre world kwargs, post world kwargs, X dollars, expected source)
_BUY_CASES = {
    "journal": (
        dict(holdings=[("AAA", 20), ("BBB", 80)], snap=_SAME, rows=[]),
        dict(holdings=[("AAA", 30), ("BBB", 80)], snap=_SAME,
             rows=[_buy(_AFTER, "AAA", 10)]),
        1000.0, "journal"),
    # DDD 10 in the journal, not at Robinhood: the broker figure binds (source "broker")
    "broker": (
        dict(holdings=[("AAA", 20), ("BBB", 80), ("DDD", 10)], snap=_SAME, rows=[]),
        dict(holdings=[("AAA", 20), ("BBB", 80), ("DDD", 10), ("CCC", 5)], snap=_SAME,
             rows=[_buy(_AFTER, "CCC", 5)]),
        500.0, "broker"),
    # SnapTrade's stamp 54 h before the save (FLOORED), no snapshot: a gap BUY comes off the
    # journal basis, then the post-sync BUY
    "floored": (
        dict(holdings=[("AAA", 20), ("BBB", 90)], snap=None, rows=[_GAP], as_of=STAMP),
        dict(holdings=[("AAA", 20), ("BBB", 90), ("CCC", 10)], snap=None,
             rows=[_GAP, _buy(_AFTER, "CCC", 10)], as_of=STAMP),
        1000.0, "journal"),
}
_SELL_CASES = {
    "journal": (
        dict(holdings=[("AAA", 20), ("BBB", 80)], snap=_SAME, rows=[]),
        dict(holdings=[("AAA", 10), ("BBB", 80)], snap=_SAME,
             rows=[_sell(_AFTER, "AAA", 10)]),
        1000.0, "journal"),
    "broker": (
        dict(holdings=[("AAA", 20), ("BBB", 80), ("DDD", 10)], snap=_SAME, rows=[]),
        dict(holdings=[("AAA", 15), ("BBB", 80), ("DDD", 10)], snap=_SAME,
             rows=[_sell(_AFTER, "AAA", 5)]),
        500.0, "broker"),
    "floored": (
        dict(holdings=[("AAA", 20), ("BBB", 90)], snap=None, rows=[_GAP], as_of=STAMP),
        dict(holdings=[("AAA", 10), ("BBB", 90)], snap=None,
             rows=[_GAP, _sell(_AFTER, "AAA", 10)], as_of=STAMP),
        1000.0, "journal"),
}
_CASH = -4000.0


def _pair(case):
    pre_kw, post_kw, x, source = case
    return (_world(cash=_CASH, **pre_kw), _world(cash=_CASH, **post_kw), x, source)


# =========================================================== read: the gate's own figures
@pytest.mark.parametrize("name", sorted(_BUY_CASES))
def test_read_returns_the_gate_figures_not_a_recomputation(name):
    w = _world(cash=_CASH, **_BUY_CASES[name][1])
    b, fig = w["basis"], _read(w)
    assert b["state"] == "ok" and fig["state"] == al.MEASURED
    assert fig["gross"] == b["leverage_gross"] and fig["equity"] == b["basis"]
    assert fig["leverage"] == b["leverage"]                 # pass-through, never recomputed
    assert fig["leverage_max"] == b["leverage_max"]
    assert fig["source"] == b["source"] and fig["held"] is False
    assert fig["cash"] + fig["gross"] == pytest.approx(fig["equity"])
    assert fig["debit"] == pytest.approx(max(0.0, fig["gross"] - fig["equity"]))
    assert fig["synced_cash"] == _CASH
    assert fig["cash_change"] == pytest.approx(fig["cash"] - _CASH)
    assert fig["lag_uncertain_tickers"] == []


def test_read_passes_the_gate_leverage_through_even_when_it_disagrees_with_gross_over_basis():
    # the figure is the gate's: a basis whose `leverage` is not gross/basis is passed on as is
    b = {"state": "ok", "basis": 6000.0, "leverage_gross": 12000.0, "leverage": 1.234,
         "leverage_max": 2.25, "source": "journal"}
    fig = al.read(b, -4000.0)
    assert fig["leverage"] == 1.234 and fig["cash"] == pytest.approx(-6000.0)


@pytest.mark.parametrize("name", sorted(_BUY_CASES))
def test_post_sync_margin_buy_raises_leverage_and_is_never_the_naive_mix(name):
    pre, post, x, source = _pair(_BUY_CASES[name])
    f0, f1 = _read(pre), _read(post)
    assert f0["state"] == f1["state"] == al.MEASURED and f1["source"] == source
    assert f1["equity"] == pytest.approx(f0["equity"])             # equity unchanged
    assert f1["gross"] == pytest.approx(f0["gross"] + x)            # gross +X
    assert f1["cash"] == pytest.approx(f0["cash"] - x)              # cash -X
    assert f1["leverage"] > f0["leverage"]                          # leverage UP
    # the raw mix: journal MV (X already in it) over MV + the synced cash (X not yet out of it)
    naive = post["mv"] / (post["mv"] + _CASH)
    assert f1["leverage"] != pytest.approx(naive) and naive < f1["leverage"]
    assert f1["cash_change"] == pytest.approx(f1["cash"] - _CASH)


@pytest.mark.parametrize("name", sorted(_SELL_CASES))
def test_post_sync_margin_sell_lowers_leverage_mirror(name):
    pre, post, x, source = _pair(_SELL_CASES[name])
    f0, f1 = _read(pre), _read(post)
    assert f0["state"] == f1["state"] == al.MEASURED and f1["source"] == source
    assert f1["equity"] == pytest.approx(f0["equity"])
    assert f1["gross"] == pytest.approx(f0["gross"] - x)
    assert f1["cash"] == pytest.approx(f0["cash"] + x)
    assert f1["leverage"] < f0["leverage"]
    if name != "floored":
        # (floored: the gap BUY the gate took off the basis and the SELL it added back cancel, so
        # the raw mix happens to land on the same figure; the identities above are the test)
        naive = post["mv"] / (post["mv"] + _CASH)
        assert f1["leverage"] != pytest.approx(naive)


def test_1228_untimed_import_buy_same_et_day_is_counted_spent_and_named():
    # CCC 5 @ $100 imported (anchored 16:00 ET = 21:00Z) on the same ET day as the 11:15 ET save:
    # the app can't place it against the cash record, so the gate counts it as already spent
    w = _world([("AAA", 20), ("BBB", 80), ("CCC", 5)], _CASH, _SAME,
               [_buy("2026-12-28T21:00:00Z", "CCC", 5, kind="placeholder")])
    fig = _read(w)
    assert fig["state"] == al.MEASURED and fig["source"] == "journal"
    assert fig["equity"] == pytest.approx(6000.0)       # 6,500 - the untimed 500 BUY
    assert fig["gross"] == pytest.approx(10500.0)
    assert fig["cash"] == pytest.approx(-4500.0)
    assert fig["lag_uncertain_tickers"] == ["CCC"]
    rows = al.counted_rows(w["inputs"], w["trades"], w["basis"])
    assert rows["untimed_buy"] == {"tickers": ["CCC"], "usd": pytest.approx(500.0)}
    assert rows["untimed_sell"] == {"tickers": [], "usd": 0.0}
    assert rows["since_tickers"] == ["CCC"]
    s = al.untimed_sentence(rows)
    assert s == ("ℹ️ CCC has no fill time the app can place against the cash record (left blank, "
                 "or an import): for leverage and new-position sizes the app counts CCC's buy "
                 "(about $500) as already spent.")


# ============================================================ UNMEASURED / CALLED
def _unmeasured_worlds(monkeypatch):
    out = {}
    out["stale cash"] = _world([("AAA", 20), ("BBB", 80)], _CASH, None, [],
                               cash_at="2026-12-10T16:15:00Z")
    out["trades None"] = _world([("AAA", 20), ("BBB", 80)], _CASH, None, [], trades_none=True)
    out["unread stamp"] = _world([("AAA", 20), ("BBB", 80)], _CASH, None, [], as_of=None)
    w = _world([("AAA", 20), ("BBB", 80), ("DDD", 10)], _CASH, _SAME, [])
    assert w["basis"]["source"] == "broker"
    monkeypatch.setattr(ec, "broker_post_sync", lambda *a, **k: None)
    out["broker post_sync None"] = _world([("AAA", 20), ("BBB", 80), ("DDD", 10)], _CASH,
                                          _SAME, [])
    return out


def test_every_gate_unknown_reads_unmeasured_with_the_gates_reason(monkeypatch):
    worlds = _unmeasured_worlds(monkeypatch)
    assert len(worlds) == 4
    for label, w in worlds.items():
        b = w["basis"]
        assert b["state"] == "unknown", label
        fig = _read(w)
        assert fig["state"] == al.UNMEASURED, label
        assert fig["why"] == b["reason"] and fig["why"], label
        for k in ("gross", "equity", "cash", "debit", "leverage", "leverage_max",
                  "source", "synced_cash", "cash_change"):
            assert fig[k] is None, (label, k)
        assert fig["held"] is False and fig["lag_uncertain_tickers"] == []
        assert al.leverage_cache(fig) is None, label
    # the four are four different reasons, the broker one being the circular wording
    assert worlds["broker post_sync None"]["basis"]["reason"] == ll.UNMEASURED_REASON
    assert len({w["basis"]["reason"] for w in worlds.values()}) == 4


def test_unmeasured_never_falls_back_to_mv_plus_synced_cash():
    w = _world([("AAA", 20), ("BBB", 80)], _CASH, None, [], cash_at="2026-12-10T16:15:00Z")
    fig = _read(w)
    assert fig["state"] == al.UNMEASURED
    assert w["mv"] + _CASH == 6000.0                 # the raw mix WOULD have read a figure
    assert fig["equity"] is None and fig["leverage"] is None and fig["gross"] is None


def test_unmeasured_why_falls_back_to_the_circular_reason_without_a_gate_reason():
    for b in ({"state": "unknown"}, {"state": "unknown", "reason": ""},
              {"state": "unknown", "reason": "   "}, {"state": "unknown", "reason": 7},
              {"state": "ok", "basis": 6000.0}, {"state": "ok", "basis": 6000.0,
                                                 "leverage_gross": float("nan"),
                                                 "leverage": 1.5}):
        fig = al.read(b, -4000.0)
        assert fig["state"] == al.UNMEASURED and fig["why"] == ll.UNMEASURED_REASON, b


def test_ok_basis_with_non_positive_gross_or_basis_is_unmeasured():
    base = {"state": "ok", "leverage_max": 2.25, "source": "journal", "leverage": 1.5}
    assert al.read(dict(base, basis=6000.0, leverage_gross=0.0), 0.0)["state"] == al.UNMEASURED
    assert al.read(dict(base, basis=0.0, leverage_gross=9000.0), 0.0)["state"] == al.UNMEASURED
    assert al.read(dict(base, basis=-5.0, leverage_gross=9000.0), 0.0)["state"] == al.UNMEASURED
    assert al.read(dict(base, basis=6000.0, leverage_gross=9000.0, leverage=None),
                   0.0)["state"] == al.UNMEASURED


def test_called_net_capital_at_or_below_zero_journal_path():
    w = _world([("AAA", 50)], -7000.0, None, [])
    b = w["basis"]
    assert b["state"] == "called" and b.get("called_by") is None
    fig = _read(w)
    assert fig["state"] == al.CALLED and fig["why"] == b["reason"]
    for k in ("gross", "equity", "cash", "debit", "leverage", "leverage_max", "cash_change"):
        assert fig[k] is None, k
    assert al.leverage_cache(fig) == {"called": True, "why": b["reason"]}


def test_called_net_capital_at_or_below_zero_broker_path():
    # journal net 15,000 - 6,000 = 9,000 but Robinhood holds only AAA 50: 5,000 - 6,000 < 0
    w = _world([("AAA", 50), ("DDD", 100)], -6000.0, {"AAA": 50}, [])
    b = w["basis"]
    assert b["state"] == "called" and b.get("called_by") != ll.CALLED_BY
    assert b["source"] == "broker"
    fig = _read(w)
    assert fig["state"] == al.CALLED and fig["why"] == b["reason"] and fig["why"]
    assert fig["leverage"] is None and fig["equity"] is None
    assert al.leverage_cache(fig) == {"called": True, "why": b["reason"]}


def test_called_with_no_reason_uses_the_fixed_net_capital_sentence():
    fig = al.read({"state": "called", "basis": -10.0}, 0.0)
    assert fig["state"] == al.CALLED and fig["why"] == "net capital is at or below zero"


# ============================================================ called by the leverage limit itself
def _at_limit_world(lev):
    """Equity 6,000 and gross = lev x 6,000: the limit's own boundary."""
    gross = lev * 6000.0
    return _world([("AAA", gross / 100.0)], 6000.0 - gross, None, [])


def test_called_by_leverage_is_measured_and_held_with_the_limit_printing_at_the_boundary():
    w = _at_limit_world(LEVERAGE_LIMIT_X)
    b = w["basis"]
    assert b["state"] == "called" and b["called_by"] == ll.CALLED_BY
    fig = _read(w)
    assert fig["state"] == al.MEASURED and fig["held"] is True
    assert fig["leverage"] == b["leverage"] and fig["gross"] == b["leverage_gross"]
    assert ll.shown_text(fig["leverage"], fig["leverage_max"]) == f"{LEVERAGE_LIMIT_X:.2f}"
    c = al.leverage_cache(fig)
    assert c["held"] is True and c["called"] is False and c["levered"] is True


def test_just_under_the_limit_is_not_held_and_prints_below_it():
    w = _at_limit_world(LEVERAGE_LIMIT_X - 0.0004)
    assert w["basis"]["state"] == "ok"
    fig = _read(w)
    assert fig["state"] == al.MEASURED and fig["held"] is False
    shown = ll.shown_text(fig["leverage"], fig["leverage_max"])
    assert shown == f"{fig['leverage']:.4f}" and float(shown) < LEVERAGE_LIMIT_X


# ============================================================ leverage_cache mapping
def test_leverage_cache_levered_maps_the_legacy_keys_from_the_gate_figures():
    w = _world(cash=_CASH, **_BUY_CASES["journal"][1])
    fig = _read(w)
    c = al.leverage_cache(fig)
    assert c == {"levered": True, "margin_debit": pytest.approx(fig["debit"]),
                 "net_capital": fig["equity"], "equity": fig["gross"],   # legacy: "equity" = stock value
                 "ratio": fig["leverage"], "stale": False, "cash_seen": True,
                 "leverage_max": fig["leverage_max"], "source": fig["source"],
                 "held": False, "called": False}
    assert fig["debit"] == pytest.approx(5000.0)        # gross 11,000 - equity 6,000


def test_leverage_cache_unlevered_measured_is_not_levered_and_cash_is_seen():
    w = _world([("AAA", 40)], 2000.0, None, [])
    fig = _read(w)
    assert fig["state"] == al.MEASURED and fig["debit"] == 0.0 and fig["cash"] > 0
    c = al.leverage_cache(fig)
    assert c["levered"] is False and c["margin_debit"] == 0.0 and c["cash_seen"] is True
    assert c["net_capital"] == pytest.approx(6000.0) and c["equity"] == pytest.approx(4000.0)


def test_leverage_cache_none_and_junk_inputs():
    for junk in (None, "", 1, {}, [], {"state": al.UNMEASURED}, {"state": "nonsense"},
                 {"state": al.MEASURED}, {"state": al.MEASURED, "equity": float("nan"),
                                          "gross": 1.0, "leverage": 1.0, "debit": 0.0}):
        assert al.leverage_cache(junk) is None, junk


def test_every_key_the_readers_use_is_in_the_levered_cache():
    # readers: Home caption (levered/stale/margin_debit/net_capital/ratio), Risk Analysis banner
    # (levered/ratio/equity/net_capital/margin_debit), summary_view.book_safety (stale/ratio/
    # margin_debit/cash_seen/equity/net_capital)
    c = al.leverage_cache(_read(_world(cash=_CASH, **_BUY_CASES["journal"][1])))
    for k in ("levered", "stale", "ratio", "margin_debit", "net_capital", "equity", "cash_seen"):
        assert k in c, k


def test_book_safety_reads_the_gate_figures_and_never_green_for_called_or_none():
    kw = dict(maintenance_rate=MARGIN_MAINTENANCE_RATE,
              fragility_pullback_pct=FRAGILITY_PULLBACK_PCT)
    fig = _read(_world(cash=_CASH, **_BUY_CASES["journal"][1]))
    bs = summary_view.book_safety(al.leverage_cache(fig), None, **kw)
    assert bs["leverage_x"] == pytest.approx(fig["leverage"]) and bs["level"] != "unknown"
    unlevered = al.leverage_cache(_read(_world([("AAA", 40)], 2000.0, None, [])))
    assert summary_view.book_safety(unlevered, None, **kw)["level"] == "green"
    called = al.leverage_cache(al.read({"state": "called", "reason": "x"}, 0.0))
    assert summary_view.book_safety(called, None, **kw)["level"] != "green"
    assert summary_view.book_safety(None, None, **kw)["level"] == "unknown"


# ============================================================ counted_rows
def test_counted_rows_journal_path_names_certain_after_rows_and_untimed_buys_only():
    w = _world([("AAA", 25), ("BBB", 75), ("CCC", 5)], _CASH, _SAME,
               [_buy(_AFTER, "CCC", 5),
                _sell(_AFTER, "BBB", 5),
                _sell("2026-12-28T21:00:00Z", "AAA", 3, kind="placeholder"),   # untimed SELL
                _buy("2026-12-28T21:00:00Z", "AAA", 8, kind="placeholder")])   # untimed BUY
    rows = al.counted_rows(w["inputs"], w["trades"], w["basis"])
    assert rows["untimed_buy"] == {"tickers": ["AAA"], "usd": pytest.approx(800.0)}
    assert rows["untimed_sell"] == {"tickers": ["AAA"], "usd": pytest.approx(300.0)}
    # certain-after BUY CCC + certain-after SELL BBB + the untimed BUY (AAA); never an untimed SELL
    assert rows["since_tickers"] == ["AAA", "BBB", "CCC"]
    w2 = _world([("AAA", 25), ("BBB", 75)], _CASH, _SAME,
                [_sell("2026-12-28T21:00:00Z", "AAA", 3, kind="placeholder")])
    r2 = al.counted_rows(w2["inputs"], w2["trades"], w2["basis"])
    assert r2["untimed_sell"]["tickers"] == ["AAA"] and r2["untimed_buy"]["tickers"] == []
    assert r2["since_tickers"] == []                    # an untimed sale moves no figure


def test_counted_rows_journal_path_includes_the_floored_gap_buys_the_gate_took_off():
    pre = _world(cash=_CASH, **_BUY_CASES["floored"][0])
    assert pre["basis"]["gap_buy_tickers"] == ["BBB"]
    rows = al.counted_rows(pre["inputs"], pre["trades"], pre["basis"])
    assert rows["since_tickers"] == ["BBB"]


def test_counted_rows_broker_path_skips_an_unpriced_ticker():
    # ZZZ has no price: Robinhood's gross neither subtracts nor adds it (broker_post_sync skips it)
    w = _world([("AAA", 20), ("BBB", 80), ("DDD", 10), ("ZZZ", 5)], _CASH, _SAME,
               [_buy("2026-12-28T21:00:00Z", "ZZZ", 5, kind="placeholder"),   # untimed
                _buy(_AFTER, "ZZZ", 2),                                       # certain after
                _buy("2026-12-28T21:00:00Z", "DDD", 1, kind="placeholder")])
    assert w["basis"]["source"] == "broker"
    assert w["inputs"]["broker_frame"]["unpriced"] == ["ZZZ"]
    rows = al.counted_rows(w["inputs"], w["trades"], w["basis"])
    assert rows["untimed_buy"]["tickers"] == ["DDD"]
    assert rows["untimed_buy"]["usd"] == pytest.approx(100.0)
    assert "ZZZ" not in rows["since_tickers"] and rows["since_tickers"] == ["DDD"]
    assert "ZZZ" not in (al.untimed_sentence(rows) or "")
    assert "ZZZ" not in (al.since_sync_sentence(_read(w), rows) or "")


def test_counted_rows_broker_path_skips_a_split_excluded_ticker():
    # a SPLIT of CCC logged after the sync: broker_frame leaves CCC out of its adjust, and
    # broker_post_sync skips its rows
    w = _world([("AAA", 20), ("BBB", 80), ("DDD", 10), ("CCC", 5)], _CASH, _SAME,
               [("2026-12-28T17:30:00Z", "SPLIT", "CCC", 10, 0.0, "fill"),
                _buy("2026-12-28T21:00:00Z", "CCC", 5, kind="placeholder")])
    assert w["basis"]["source"] == "broker"
    assert [e["ticker"] for e in w["inputs"]["broker_frame"]["excluded"]] == ["CCC"]
    rows = al.counted_rows(w["inputs"], w["trades"], w["basis"])
    assert rows["untimed_buy"]["tickers"] == [] and rows["since_tickers"] == []


def test_counted_rows_broker_sell_capped_to_zero_is_not_in_since_tickers():
    # Robinhood already shows AAA 10 (the sale filled before its sync) but the journal's SELL
    # carries a fill time after it: the gate caps that SELL at 0, so AAA moved nothing
    w = _world([("AAA", 10), ("BBB", 80), ("DDD", 10)], _CASH, {"AAA": 10, "BBB": 80},
               [_sell(_AFTER, "AAA", 10)])
    assert w["basis"]["source"] == "broker"
    rows = al.counted_rows(w["inputs"], w["trades"], w["basis"])
    assert "AAA" not in rows["since_tickers"] and rows["since_tickers"] == []
    # and a SELL the snapshot still holds is capped to what it holds, > 0: named
    w2 = _world([("AAA", 15), ("BBB", 80), ("DDD", 10)], _CASH, _SAME,
                [_sell(_AFTER, "AAA", 5)])
    assert w2["basis"]["source"] == "broker"
    r2 = al.counted_rows(w2["inputs"], w2["trades"], w2["basis"])
    assert r2["since_tickers"] == ["AAA"]


def test_counted_rows_broker_path_adds_the_floored_leverage_gap_tickers():
    stamp = "2026-12-26T10:00:00Z"
    w = _world([("AAA", 20), ("BBB", 90), ("DDD", 10)], _CASH, _SAME, [_GAP], as_of=stamp)
    b = w["basis"]
    assert b["source"] == "broker" and b["leverage_gap_tickers"] == ["BBB"]
    rows = al.counted_rows(w["inputs"], w["trades"], b)
    assert rows["since_tickers"] == ["BBB"]             # the gap BUY the gate added to the gross


def test_counted_rows_none_when_anything_is_unreadable():
    w = _world(cash=_CASH, **_BUY_CASES["journal"][1])
    bi, tr, b = w["inputs"], w["trades"], w["basis"]
    assert al.counted_rows(bi, None, b) is None
    assert al.counted_rows(dict(bi, cash_as_of=None), tr, b) is None
    assert al.counted_rows(dict(bi, cash_as_of="not a date"), tr, b) is None
    assert al.counted_rows(None, tr, b) is None and al.counted_rows(bi, tr, None) is None
    bad = tr.copy()
    bad.loc[0, "traded_at"] = None                      # a BUY whose date is unknowable
    assert al.counted_rows(bi, bad, b) is None
    wb = _world(cash=_CASH, **_BUY_CASES["broker"][1])
    assert wb["basis"]["source"] == "broker"
    assert al.counted_rows(dict(wb["inputs"], broker_frame=None), wb["trades"], wb["basis"]) is None
    assert al.counted_rows(dict(wb["inputs"], broker_frame={"state": "unpaired"}),
                           wb["trades"], wb["basis"]) is None
    assert al.counted_rows(wb["inputs"], None, wb["basis"]) is None


def test_counted_rows_empty_log_names_nothing():
    w = _world(cash=_CASH, **_BUY_CASES["journal"][0])
    rows = al.counted_rows(w["inputs"], w["trades"], w["basis"])
    assert rows == {"untimed_buy": {"tickers": [], "usd": 0.0},
                    "untimed_sell": {"tickers": [], "usd": 0.0}, "since_tickers": []}


def test_counted_rows_friday_sync_after_hours_fill_counts_pre_sync_fill_does_not():
    # sync Fri 2026-12-18 16:15 ET (21:15Z); a 15:00 ET fill is already in it, a 17:00 ET
    # extended-hours fill is not; the Monday visit sees only the second
    w = _world([("AAA", 20), ("BBB", 80), ("CCC", 5), ("DDD", 5)], _CASH, None,
               [_buy("2026-12-18T20:00:00Z", "CCC", 5), _buy("2026-12-18T22:00:00Z", "DDD", 5)],
               cash_at="2026-12-18T21:15:00Z", now_iso="2026-12-21T15:00:00Z")
    rows = al.counted_rows(w["inputs"], w["trades"], w["basis"])
    assert rows["since_tickers"] == ["DDD"] and rows["untimed_buy"]["tickers"] == []


def test_counted_rows_dst_import_dated_the_next_et_day_is_certain_not_untimed():
    # sync Sun 2026-11-01 23:30 ET = 04:30Z 11-02 (EST after the fall-back); a placeholder
    # import dated 11-02 (anchored 16:00 ET = 21:00Z) is a LATER ET date -> certain after.
    # A UTC-date reading would call both 11-02 and make it untimed.
    w = _world([("AAA", 20), ("BBB", 80), ("CCC", 5)], _CASH, None,
               [_buy("2026-11-02T21:00:00Z", "CCC", 5, kind="placeholder")],
               cash_at="2026-11-02T04:30:00Z", now_iso="2026-11-02T18:00:00Z")
    rows = al.counted_rows(w["inputs"], w["trades"], w["basis"])
    assert rows["untimed_buy"]["tickers"] == [] and rows["since_tickers"] == ["CCC"]


def test_counted_rows_trade_logged_a_day_late_with_a_pre_sync_fill_is_in_the_cash():
    # logged Tue, filled Mon 10:00 ET, sync Mon 11:15 ET: before the sync -> counted nowhere
    w = _world([("AAA", 20), ("BBB", 80), ("CCC", 5)], _CASH, None,
               [_buy("2026-12-28T15:00:00Z", "CCC", 5)], now_iso="2026-12-29T15:00:00Z")
    rows = al.counted_rows(w["inputs"], w["trades"], w["basis"])
    assert rows["since_tickers"] == [] and rows["untimed_buy"]["tickers"] == []


# ============================================================ sentence builders
def test_since_sync_sentence_names_the_tickers_and_the_direction():
    w = _world(cash=_CASH, **_BUY_CASES["journal"][1])
    fig, rows = _read(w), al.counted_rows(w["inputs"], w["trades"], w["basis"])
    assert fig["cash_change"] == pytest.approx(-1000.0)
    assert al.since_sync_sentence(fig, rows) == (
        "ℹ️ Net Cash above is -$4,000 from the cash record minus $1,000 for the trades logged "
        "since it (AAA): the same figures the leverage limit sizes from.")
    # many tickers; a sale (cash up) reads "plus"
    fig2 = dict(fig, cash_change=250.0)
    s = al.since_sync_sentence(fig2, {"since_tickers": ["AAA", "BBB", "CCC"]})
    assert "plus $250 for the trades logged since it (AAA, BBB and CCC)" in s
    # no tickers named: the same sentence without the parenthesis
    for r in (None, {}, {"since_tickers": []}):
        s = al.since_sync_sentence(fig, r)
        assert s.startswith("ℹ️ Net Cash above is -$4,000 from the cash record minus $1,000 for "
                            "the trades logged since it:") and "(" not in s


def test_since_sync_sentence_names_the_tile_the_page_shows():
    # the cash tile is "Net Cash" with a margin debit and "Cash" without one (fix round 1)
    w = _world(cash=_CASH, **_BUY_CASES["journal"][1])
    fig = _read(w)
    assert fig["debit"] > 0
    assert al.since_sync_sentence(fig, None).startswith("ℹ️ Net Cash above is ")
    flat = dict(fig, debit=0.0, cash=500.0, synced_cash=1500.0, cash_change=-1000.0)
    s = al.since_sync_sentence(flat, None)
    assert s.startswith("ℹ️ Cash above is $1,500 from the cash record minus $1,000") and "Net Cash" not in s


def test_since_sync_sentence_is_none_when_there_is_nothing_to_say():
    w = _world(cash=_CASH, **_BUY_CASES["journal"][0])
    fig = _read(w)
    assert fig["cash_change"] == pytest.approx(0.0)
    assert al.since_sync_sentence(fig, {"since_tickers": ["AAA"]}) is None
    assert al.since_sync_sentence(dict(fig, cash_change=0.4), None) is None   # rounds to 0
    assert al.since_sync_sentence(dict(fig, cash_change=-0.4), None) is None
    assert al.since_sync_sentence(dict(fig, cash_change=None), None) is None
    assert al.since_sync_sentence(al.read({"state": "unknown"}, 0.0), None) is None
    assert al.since_sync_sentence(al.read({"state": "called"}, 0.0), None) is None
    assert al.since_sync_sentence(dict(fig, cash_change=0.6), None) is not None


def test_untimed_sentence_both_sides_have_and_have_and_mask():
    rows = {"untimed_buy": {"tickers": ["A", "B"], "usd": 1200.0},
            "untimed_sell": {"tickers": ["C"], "usd": 300.0}, "since_tickers": []}
    s = al.untimed_sentence(rows)
    assert s == ("ℹ️ A, B and C have no fill time the app can place against the cash record "
                 "(left blank, or an import): for leverage and new-position sizes the app "
                 "counts the buys of A and B (about $1,200) as already spent and C's sale "
                 "(about $300) as not yet received.")
    only_sell = {"untimed_buy": {"tickers": [], "usd": 0.0},
                 "untimed_sell": {"tickers": ["X", "Y"], "usd": 50.0}, "since_tickers": []}
    assert al.untimed_sentence(only_sell).endswith(
        "the app counts the sales of X and Y (about $50) as not yet received.")
    assert al.untimed_sentence(only_sell).startswith("ℹ️ X and Y have no fill time")
    masked = al.untimed_sentence(rows, MASK)
    assert "•••" in masked and "$" not in masked and not any(c.isdigit() for c in masked)


def test_untimed_sentence_drops_the_about_clause_for_a_side_that_rounds_to_zero():
    rows = {"untimed_buy": {"tickers": ["A"], "usd": 0.3},
            "untimed_sell": {"tickers": ["B"], "usd": 80.0}, "since_tickers": []}
    s = al.untimed_sentence(rows)
    assert "A's buy as already spent" in s and "B's sale (about $80) as not yet received" in s
    assert "about $0" not in s and "about $1" not in s
    assert al.untimed_sentence({"untimed_buy": {"tickers": ["A"], "usd": 0.0},
                                "untimed_sell": {"tickers": [], "usd": 0.0}}) is not None


def test_untimed_sentence_is_none_when_nothing_is_untimed():
    empty = {"untimed_buy": {"tickers": [], "usd": 0.0},
             "untimed_sell": {"tickers": [], "usd": 0.0}, "since_tickers": ["A"]}
    assert al.untimed_sentence(empty) is None
    assert al.untimed_sentence(None) is None and al.untimed_sentence({}) is None


def test_broker_source_sentence_less_more_and_none_cases():
    w = _world(cash=_CASH, **_BUY_CASES["broker"][0])      # Robinhood gross 10,000, journal 11,000
    fig = _read(w)
    assert fig["source"] == "broker" and fig["gross"] == pytest.approx(10000.0)
    s = al.broker_source_sentence(fig, w["mv"])
    assert s == ("ℹ️ Invested Equity is Robinhood's positions plus the trades logged since its "
                 "sync, $1,000 less than your journal's holdings: the leverage limit sizes from "
                 "it (see the 🧪 net capital check). Concentration limits still measure your "
                 "journal's holdings.")
    assert "$1,000 more than your journal's holdings" in al.broker_source_sentence(fig, 9000.0)
    masked = al.broker_source_sentence(fig, w["mv"], MASK)
    assert "•••" in masked and "$" not in masked
    assert al.broker_source_sentence(fig, 10000.2) is None           # rounds to 0
    assert al.broker_source_sentence(fig, None) is None
    jw = _world(cash=_CASH, **_BUY_CASES["journal"][0])
    assert al.broker_source_sentence(_read(jw), 1.0) is None         # journal source
    assert al.broker_source_sentence(al.read({"state": "unknown"}, 0.0), 1.0) is None


def test_unmeasured_line_and_circular_wording_and_called_is_none():
    w = _world([("AAA", 20), ("BBB", 80)], _CASH, None, [], cash_at="2026-12-10T16:15:00Z")
    fig = _read(w)
    assert al.unmeasured_line(fig) == ("📐 No leverage, account-total or margin-call figure on "
                                       "this page: the cash record is out of date.")
    circ = al.read({"state": "unknown", "reason": ll.UNMEASURED_REASON}, 0.0)
    assert al.unmeasured_line(circ) == (
        "📐 No leverage, account-total or margin-call figure on this page: the leverage limit "
        "couldn't measure the account (see the 📐 line on 🏠 Home for its reason).")
    assert al.unmeasured_line(al.read({"state": "called", "reason": "x"}, 0.0)) is None
    assert al.unmeasured_line(_read(_world(cash=_CASH, **_BUY_CASES["journal"][1]))) is None
    assert al.unmeasured_line(None) is None


def test_no_dollar_survives_the_mask_in_any_sentence():
    w = _world(cash=_CASH, **_BUY_CASES["broker"][1])
    fig, rows = _read(w), al.counted_rows(w["inputs"], w["trades"], w["basis"])
    for s in (al.since_sync_sentence(fig, rows, MASK), al.untimed_sentence(rows, MASK),
              al.broker_source_sentence(fig, w["mv"], MASK)):
        assert s is None or ("$" not in s)
    s = al.since_sync_sentence(fig, rows, MASK)
    assert s is not None and not any(c.isdigit() for c in s)


def test_banned_hedges_are_absent_from_the_module():
    src = inspect.getsource(al).lower()
    for phrase in ("may already include", "catch up automatically", "roughly",
                   "awareness only"):
        assert phrase not in src, phrase


def test_the_module_does_not_import_margin_or_streamlit_or_db():
    src = inspect.getsource(al)
    for bad in ("import margin", "from stock_analyzer import margin", "streamlit", "import db",
                "stock_analyzer.db", "_privacy"):
        assert bad not in src, bad


def test_the_module_has_no_decision_fields_and_no_threshold_literals():
    assert not hasattr(al, "decision_fields")
    src = inspect.getsource(al)
    assert "2.25" not in src and "LEVERAGE_LIMIT_X" not in src


# ============================================================ never raises on junk
_JUNK = (None, "", 1, 1.5, {}, [], (), "abc", float("nan"), object(),
         {"state": "ok"}, {"state": "called", "called_by": ll.CALLED_BY},
         {"state": "ok", "basis": "x", "leverage_gross": [], "leverage": {}},
         {"state": "ok", "basis": float("nan"), "leverage_gross": 1.0, "leverage": 1.0},
         {"state": "ok", "basis": float("inf"), "leverage_gross": 1.0, "leverage": 1.0},
         {"state": ["ok"], "reason": {}}, pd.DataFrame())


def test_read_never_raises_on_junk_and_always_returns_the_full_key_set():
    keys = {"state", "why", "gross", "equity", "cash", "debit", "leverage", "leverage_max",
            "held", "source", "synced_cash", "cash_change", "lag_uncertain_tickers"}
    for b in _JUNK:
        for sc in _JUNK:
            fig = al.read(b, sc)
            assert set(fig) == keys, (b, sc)
            assert fig["state"] in (al.MEASURED, al.CALLED, al.UNMEASURED)
            if fig["state"] != al.MEASURED:
                assert fig["why"] and fig["leverage"] is None, (b, sc)


def test_synced_cash_junk_leaves_a_measured_figure_without_a_cash_change():
    b = {"state": "ok", "basis": 6000.0, "leverage_gross": 9000.0, "leverage": 1.5,
         "leverage_max": 2.25, "source": "journal"}
    for sc in (None, "", "abc", float("nan"), float("inf"), [], {}):
        fig = al.read(b, sc)
        assert fig["state"] == al.MEASURED and fig["synced_cash"] is None
        assert fig["cash_change"] is None
    assert al.read(b)["cash_change"] is None                      # default synced_cash
    assert al.read(b, "-4000")["synced_cash"] == -4000.0


def test_leverage_cache_counted_rows_and_sentences_never_raise_on_junk():
    w = _world(cash=_CASH, **_BUY_CASES["journal"][1])
    for a in _JUNK:
        assert al.leverage_cache(a) is None
        assert al.untimed_sentence(a) is None
        assert al.unmeasured_line(a) is None or isinstance(al.unmeasured_line(a), str)
        assert al.since_sync_sentence(a, a) is None
        assert al.broker_source_sentence(a, a) is None
        al.since_sync_sentence(_read(w), a)
        for b in _JUNK:
            assert al.counted_rows(a, b, w["basis"]) is None
            if not isinstance(b, pd.DataFrame):          # an empty frame is a readable empty log
                assert al.counted_rows(w["inputs"], b, a) is None
            al.broker_source_sentence(_read(w), b)
            al.untimed_sentence({"untimed_buy": a, "untimed_sell": b})
    # a bad fmt_usd must not raise either
    fig = _read(w)
    assert al.since_sync_sentence(fig, None, fmt_usd=lambda x: 1 / 0) is None
    assert al.untimed_sentence({"untimed_buy": {"tickers": ["A"], "usd": 5.0},
                                "untimed_sell": {"tickers": [], "usd": 0.0}},
                               fmt_usd="not callable") is None


def test_measured_figures_are_finite_numbers():
    for name in sorted(_BUY_CASES):
        fig = _read(_world(cash=_CASH, **_BUY_CASES[name][1]))
        for k in ("gross", "equity", "cash", "debit", "leverage", "cash_change"):
            assert isinstance(fig[k], float) and math.isfinite(fig[k]), (name, k)

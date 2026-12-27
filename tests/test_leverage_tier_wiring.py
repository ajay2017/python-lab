"""LeverageLimits C4b: the drawdown tier's WIRING (docs/plans/leverage-limits-c4-spec.md section 4,
the 2026-12-24 amendments). C4a built the engine dormant (tests/test_equity_drawdown_read.py,
test_leverage_tier_limits.py, test_leverage_tier_wording.py); C4b passes `leverage_ctx` into every
`effective_capital.resolve` call, so the tier sizes real buys.

Pinned here: app vs cron parity in the tier (plan test 14), the version / golden / constant pins
(plan test 15), the AST pins on both ends of the wiring, the cron helper's strict reads, and the
fences. No test imports app.py: its end is pinned on the parsed tree."""
import ast
import copy
import re
from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import budget_view as bv
from stock_analyzer import constants as C
from stock_analyzer import daily_budget as dbud
from stock_analyzer import effective_capital as ec
from stock_analyzer import equity_drawdown as ED
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import leverage_limits as LL
from stock_analyzer import margin
from stock_analyzer.daily_briefing import SIZING_FORMULA_VERSION
from stock_analyzer.market_time import ET
from tests._ast_cache import shared_tree
from tests._drawdown_rows import pad_before, usable_row
from tests.test_leverage_limits_flow import (
    MON, PX, _assert_parity, _brief, _pick, _trades, _utc,
)

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
SA = ROOT / "stock_analyzer"
NOW = datetime(2026, 12, 24, 9, 45, tzinfo=ET)

# A drawdown-tier input as the read returns it: 12.3% under the 21-session high.
TIER = {"drawdown": {"state": "measured", "drawdown_pct": -12.3, "peak_date": "2026-12-03",
                     "as_of": "2026-12-23", "as_of_fell_back_from": None, "fell_back_why": None,
                     "why": None, "lookback": C.LEVERAGE_GIVEBACK_LOOKBACK_DAYS,
                     "peak_sessions_ago": 13, "rows_used": 15}}

# Tier limit 1.75x. HOT 2.50x (called); AT-ROOM 1.70x (gross 8,500 / net 5,000: room 250, day
# budget 2,000); COOL 1.20x (gross 9,600 / net 8,000: room 4,400, day budget 3,200).
HOT = dict(holdings=[("AAA", 20), ("BBB", 80)], cash=-6000.0)
AT_ROOM = dict(holdings=[("AAA", 5), ("BBB", 80)], cash=-3500.0)
COOL = dict(holdings=[("AAA", 16), ("BBB", 80)], cash=-1600.0)


# ============================ plan test 14: app vs cron parity in the tier
def _world(scenario, leverage_ctx):
    hold, cash = scenario["holdings"], scenario["cash"]
    from stock_analyzer import broker_frame as bf
    h = pd.DataFrame(hold, columns=["Ticker", "Shares"])
    gross = sum(sh * PX[t] for t, sh in hold)
    cash_rec = {"cash_balance": cash, "note": bf.BROKER_CASH_NOTE, "updated_at": "2026-11-16T16:15:00Z"}
    snapshot = {"positions": {t: s for t, s in hold}, "captured_at": "2026-11-16T16:14:00Z",
                "account_ids": ["x"], "all_accounts_ok": True, "kinds": {}}
    now = _utc("2026-11-16T18:00:00Z")
    jnet, jstate = margin.resolve_net_capital(gross, cash_rec, C.ACCOUNT_CASH_STALE_DAYS, now)
    trades = _trades([])
    eff = ec.resolve(gross, cash_rec, jnet, jstate, snapshot, h, PX, now, trades_df=trades,
                     leverage_ctx=leverage_ctx)
    picks = (_pick("CCC", 80, 24, 100.0), _pick("DDD", 70, 2, 100.0))
    app_out = bv.postpass(_brief(*copy.deepcopy(picks)), eff["budget_inputs"], trades, {}, MON, now)
    return eff, app_out, trades, now, picks


def _parity(monkeypatch, scenario):
    eff, app_out, trades, now, picks = _world(scenario, TIER)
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


def _assert_tier_fields(app_out, cron_out):
    cache, b = app_out["cache"], cron_out["budget"]
    for k in ("limit_tier", "limit_normal", "tier_unread", "tier_why", "tier_drawdown_pct",
              "tier_peak_date", "tier_as_of", "tier_lookback", "leverage_max"):
        assert cache.get(k) == b.get(k), k
    assert b["limit_tier"] == "drawdown" and b["leverage_max"] == C.LEVERAGE_LIMIT_DRAWDOWN_X
    assert b["limit_normal"] == C.LEVERAGE_LIMIT_X and b["tier_unread"] is False
    assert b["tier_drawdown_pct"] == -12.3
    assert "limit=1.75 tier=drawdown" in ec.budget_log_suffix(b)


def test_app_and_cron_agree_on_a_hot_book_in_the_tier(monkeypatch):
    app_out, cron_out, items, saved = _parity(monkeypatch, HOT)
    assert app_out["cache"]["state"] == "called" and app_out["cache"]["called_by"] == "leverage"
    _assert_parity(app_out, cron_out, items)
    _assert_tier_fields(app_out, cron_out)
    assert not saved


def test_app_and_cron_agree_at_room_in_the_tier(monkeypatch):
    app_out, cron_out, items, saved = _parity(monkeypatch, AT_ROOM)
    c = app_out["cache"]
    assert c["state"] == "ok" and c.get("leverage_room") == pytest.approx(250.0)   # 1.75 x 5,000 - 8,500
    assert c["leverage_max"] == C.LEVERAGE_LIMIT_DRAWDOWN_X
    sz = {it["ticker"]: it["sizing"] for it in app_out["brief"]["grow_today"]["new_picks"]}
    assert "shares" not in sz["CCC"] and sz["DDD"]["shares"] == 2
    _assert_parity(app_out, cron_out, items)
    _assert_tier_fields(app_out, cron_out)


def test_app_and_cron_agree_on_a_cool_book_in_the_tier(monkeypatch):
    app_out, cron_out, items, saved = _parity(monkeypatch, COOL)
    c = app_out["cache"]
    assert c["state"] == "ok" and c.get("leverage_room") == pytest.approx(4400.0)   # 1.75 x 8,000 - 9,600
    sz = {it["ticker"]: it["sizing"] for it in app_out["brief"]["grow_today"]["new_picks"]}
    assert sz["CCC"]["shares"] == 24 and sz["DDD"]["shares"] == 2
    _assert_parity(app_out, cron_out, items)
    _assert_tier_fields(app_out, cron_out)
    assert saved


def test_the_same_at_room_book_is_not_held_in_the_normal_tier():
    """The control: without the tier the 1.70x book has 2.25x room, so the tier is what binds."""
    _eff, normal, _t, _n, _p = _world(AT_ROOM, None)
    assert normal["cache"]["leverage_max"] == C.LEVERAGE_LIMIT_X
    assert normal["cache"]["leverage_room"] == pytest.approx(C.LEVERAGE_LIMIT_X * 5000.0 - 8500.0)
    assert normal["cache"]["limit_tier"] == "normal"


# ============================ plan test 15: pins
def test_both_sizing_versions_are_14():
    # 13 -> 14 with BuyWindowSplit Part 2 C3b-8b (2026-12-26)
    assert dbud.BUDGET_SIZING_VERSION == 14 and SIZING_FORMULA_VERSION == 14


def test_the_golden_fixture_differs_only_by_the_version():
    text = (ROOT / "tests" / "fixtures" / "grow_today_golden.json").read_text(encoding="utf-8")
    assert set(re.findall(r'"sizing_version":\s*(\d+)', text)) == {"14"}   # 14 = C3b-8b (13 = C3b-8a, 12 = BuyWindowSplit Part 2 C3b-4, 11 = ClusterWeightUncapped C5b)


def test_the_drawdown_limit_is_below_the_normal_limit_and_never_raises_it(monkeypatch):
    assert C.LEVERAGE_LIMIT_DRAWDOWN_X < C.LEVERAGE_LIMIT_X
    monkeypatch.setattr(LL, "LEVERAGE_LIMIT_DRAWDOWN_X", 3.0)
    assert LL.limit_for(TIER)["limit_x"] == C.LEVERAGE_LIMIT_X       # min(normal, drawdown)


def test_the_two_retired_constant_names_are_gone_from_production_code():
    names = ("LEVERAGE_GIVEBACK_MIN_HISTORY_DAYS", "LEVERAGE_GIVEBACK_CONFIRM_DAYS")
    files = list(SA.glob("*.py")) + [ROOT / "app.py", ROOT / "cron_runner.py"]
    for f in files:
        src = f.read_text(encoding="utf-8")
        for n in names:
            assert n not in src, (f.name, n)


# ============================ AST pins: both ends of the wiring
def _calls(tree, owner, attr):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute) and n.func.attr == attr
            and isinstance(n.func.value, ast.Name) and n.func.value.id == owner]


def _kw(call, name):
    return next((k.value for k in call.keywords if k.arg == name), None)


def test_a_every_resolve_call_passes_a_real_leverage_ctx():
    app = _calls(shared_tree(ROOT / "app.py"), "_effective_capital", "resolve")
    cron = _calls(shared_tree(SA / "headless_alert_engine.py"), "_effective_capital", "resolve")
    assert len(app) == 1 and len(cron) == 2
    for c in app + cron:
        v = _kw(c, "leverage_ctx")
        assert v is not None, ast.unparse(c)[:80]
        assert not (isinstance(v, ast.Constant) and v.value is None)
    assert ast.unparse(_kw(app[0], "leverage_ctx")) == "_leverage_tier_ctx()"
    for c in cron:
        assert ast.unparse(_kw(c, "leverage_ctx")).startswith("_leverage_tier_ctx(")


def _fn(tree, name):
    return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)


def test_b_resolve_forwards_the_ctx_to_budget_inputs_and_c_reconciled_basis_passes_it_to_apply():
    tree = ast.parse((SA / "effective_capital.py").read_text(encoding="utf-8"))
    bi = [n for n in ast.walk(_fn(tree, "resolve")) if isinstance(n, ast.Call)
          and isinstance(n.func, ast.Name) and n.func.id == "budget_inputs"]
    assert bi and any(ast.unparse(_kw(c, "leverage_ctx") or ast.Constant(None)) == "leverage_ctx"
                      for c in bi)
    ap = _calls(_fn(tree, "reconciled_basis"), "leverage_limits", "apply")
    assert len(ap) == 1 and _kw(ap[0], "tier_ctx") is not None


def test_d_no_production_module_but_effective_capital_calls_leverage_limits_apply():
    pat = re.compile(r"\bleverage_limits\.apply\(|from stock_analyzer\.leverage_limits import[^\n]*\bapply\b")
    users = []
    for f in list(SA.glob("*.py")) + [ROOT / "app.py", ROOT / "cron_runner.py"]:
        if pat.search(f.read_text(encoding="utf-8")):
            users.append(f.name)
    assert users == ["effective_capital.py"], users


class _Boom:
    def copy(self):
        raise RuntimeError("boom")


@pytest.mark.parametrize("acct", [None, "garbage", 7, _Boom()])
def test_e_tier_ctx_returns_a_drawdown_dict_for_none_garbage_and_raising_inputs(acct):
    out = ED.tier_ctx(acct, None, None, now_et=NOW)
    assert isinstance(out, dict) and isinstance(out["drawdown"], dict)
    assert out["drawdown"]["state"] == "unread"


# ============================ the cron helper: strict reads, one memo
def _fake_db(monkeypatch, snaps, flows=()):
    calls = {"snaps": 0, "flows": 0}

    def _s():
        calls["snaps"] += 1
        if isinstance(snaps, Exception):
            raise snaps
        return snaps

    def _f():
        calls["flows"] += 1
        return None if flows is None else list(flows)

    monkeypatch.setattr(hae.db, "load_account_daily_snapshots", _s)
    monkeypatch.setattr(hae.db, "load_account_flows_for_dedup_check", _f)
    return calls


def _frame():
    return pd.DataFrame(pad_before([usable_row("2026-12-10", 1000.0),
                                    usable_row("2026-12-23", 900.0)]))


def test_the_cron_helper_reads_once_and_memoises_on_the_ctx(monkeypatch):
    calls = _fake_db(monkeypatch, _frame())
    ctx = {"trades_df": pd.DataFrame(columns=["id", "traded_at"]), "trades_read": True}
    first = hae._leverage_tier_ctx(ctx, NOW)
    assert first["drawdown"]["state"] == "measured" and first["drawdown"]["drawdown_pct"] == -10.0
    assert hae._leverage_tier_ctx(ctx, NOW) is first and ctx["leverage_ctx"] is first
    assert calls == {"snaps": 1, "flows": 1}


def test_an_unread_journal_leaves_the_lower_tier_not_the_lenient_stand_in(monkeypatch):
    """`trades_read` False means ctx["trades_df"] is only the empty stand-in: a record with
    provenance is then unchecked, never passed."""
    df = _frame()
    df.loc[df["snapshot_date"] == "2026-12-23", "journal_max_trade_id"] = 5
    df["book_positions"] = [{} for _ in range(len(df))]
    _fake_db(monkeypatch, df)
    ctx = {"trades_df": pd.DataFrame(columns=["id", "traded_at"]), "trades_read": False}
    out = hae._leverage_tier_ctx(ctx, NOW)["drawdown"]
    assert out["state"] == "unread" and out["why"] == ED.WHY_CHECK
    assert LL.limit_for({"drawdown": out})["limit_x"] == C.LEVERAGE_LIMIT_DRAWDOWN_X


@pytest.mark.parametrize("snaps,flows,why", [
    (RuntimeError("db down"), [], ED.WHY_LOAD),
    (None, [], ED.WHY_LOAD),
])
def test_a_failed_account_read_is_the_lower_tier(monkeypatch, snaps, flows, why):
    _fake_db(monkeypatch, snaps, flows)
    out = hae._leverage_tier_ctx({"trades_df": None, "trades_read": True}, NOW)["drawdown"]
    assert out["state"] == "unread" and out["why"] == why


def test_a_failed_flows_read_is_unread_not_unadjusted(monkeypatch):
    _fake_db(monkeypatch, _frame(), flows=None)
    ctx = {"trades_df": pd.DataFrame(columns=["id", "traded_at"]), "trades_read": True}
    out = hae._leverage_tier_ctx(ctx, NOW)["drawdown"]
    assert out["state"] == "unread" and out["why"] == ED.WHY_FLOWS


def test_a_late_buy_through_the_cron_helper_falls_back_then_repairs(monkeypatch):
    """Traded Mon 12-21 14:00 ET, logged Tue (the cron reads Tue morning): the Mon record doesn't
    match the journal, so the read uses Fri 12-18 and says so; after the repair it is Monday's."""
    tue = datetime(2026, 12, 22, 9, 45, tzinfo=ET)
    trades = pd.DataFrame([{"id": 6, "ticker": "AAA", "action": "BUY", "shares": 10.0,
                            "price": 10.0, "traded_at": "2026-12-21T19:00:00Z"}])
    ctx = {"trades_df": trades, "trades_read": True}

    def frame(book, max_id):
        return pd.DataFrame(pad_before([
            usable_row("2026-12-18", 1000.0),
            usable_row("2026-12-21", 900.0, journal_max_trade_id=max_id, book_positions=book)]))

    _fake_db(monkeypatch, frame({}, 5))
    out = hae._leverage_tier_ctx(ctx, tue)["drawdown"]
    assert out["state"] == "measured" and out["as_of"] == "2026-12-18"
    assert out["as_of_fell_back_from"] == "2026-12-21"
    _fake_db(monkeypatch, frame({"AAA": {"shares": 10.0, "close": 10.0}}, 6))
    fixed = hae._leverage_tier_ctx({"trades_df": trades, "trades_read": True}, tue)["drawdown"]
    assert fixed["state"] == "measured" and fixed["as_of"] == "2026-12-21"
    assert fixed["as_of_fell_back_from"] is None


def test_the_cron_helper_takes_a_missing_ctx_without_raising(monkeypatch):
    _fake_db(monkeypatch, _frame())
    out = hae._leverage_tier_ctx(None, NOW)
    assert isinstance(out["drawdown"], dict)            # no journal frame: read, never memoised


def test_the_cron_helper_is_strict_about_the_journal_frame():
    """ctx["trades_df"] is the STRICT frame whenever ctx["trades_read"] is set: _build_context
    assigns it from `trades_strict` and sets `trades_read = trades_strict is not None`."""
    src = (SA / "headless_alert_engine.py").read_text(encoding="utf-8")
    assert re.search(r"trades_df = \(trades_strict if trades_strict is not None\s+else pd\.DataFrame",
                     src)
    assert '"trades_read": trades_strict is not None' in src


# ============================ fences
def _imports_of(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            base = n.module or ""
            out.add(base)
            out |= {f"{base}.{a.name}" for a in n.names}
    return out


def test_equity_drawdown_and_leverage_limits_keep_their_import_fences():
    ed = _imports_of(SA / "equity_drawdown.py")
    for banned in ("stock_analyzer.margin", "streamlit", "stock_analyzer.leverage_limits",
                   "stock_analyzer.daily_budget"):
        assert banned not in ed, banned
    ll = _imports_of(SA / "leverage_limits.py")
    assert {m.split(".")[1] for m in ll if m.startswith("stock_analyzer.")} <= {"constants"}, ll
    assert {m.split(".")[0] for m in ll if m and not m.startswith("stock_analyzer")} <= {
        "__future__", "math"}, ll


def test_no_sell_stop_or_trim_module_imports_equity_drawdown():
    sellish = re.compile(r"sell|stop|trim|exit|breach|risk_off|conditional")
    for f in SA.glob("*.py"):
        if sellish.search(f.stem):
            assert not any(m.endswith("equity_drawdown") for m in _imports_of(f)), f.name

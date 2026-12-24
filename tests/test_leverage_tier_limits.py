"""LeverageLimits C4a: the drawdown tier's decision (`leverage_limits.limit_for` / `apply` /
`tier_clause`) and its carriers in `effective_capital` (docs/plans/leverage-limits-b.md; the
2026-12-24 amendments). The tier is DORMANT in production until C4b wires `leverage_ctx`:
`tier_ctx=None` is the normal limit and leaves every size byte-identical."""
import ast
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import constants as C
from stock_analyzer import effective_capital as ec
from stock_analyzer import equity_drawdown as ED
from stock_analyzer import leverage_limits as LL
from stock_analyzer.market_time import ET
from tests._drawdown_rows import flat_run, pad_before

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 24, 9, 45, tzinfo=ET)
BASIS = {"state": "ok", "basis": 10000.0, "source": "journal"}
NORMAL, DRAWDOWN = C.LEVERAGE_LIMIT_X, C.LEVERAGE_LIMIT_DRAWDOWN_X


def measured(dd=-12.3, **kw):
    d = {"state": "measured", "drawdown_pct": dd, "peak_date": "2026-12-03",
         "as_of": "2026-12-23", "as_of_fell_back_from": None, "fell_back_why": None,
         "why": None, "lookback": C.LEVERAGE_GIVEBACK_LOOKBACK_DAYS,
         "peak_sessions_ago": 13, "rows_used": 15}
    d.update(kw)
    return {"drawdown": d}


def _row(d, eq, cash=None, **kw):
    r = {"snapshot_date": d, "net_equity": eq, "leverage": 2.0,
         "cash_as_of": f"{d}T21:00:30Z" if cash is None else cash, "journal_max_trade_id": None}
    r.update(kw)
    return r


# ── the values ───────────────────────────────────────────────────────────────

def test_owner_values_and_their_order():
    assert C.LEVERAGE_LIMIT_X == 2.25 and C.LEVERAGE_LIMIT_DRAWDOWN_X == 1.75
    assert C.LEVERAGE_GIVEBACK_DRAWDOWN_PCT == -10.0
    assert C.LEVERAGE_GIVEBACK_LOOKBACK_DAYS == 21          # owner 2026-12-24 Q1 = B (was 63)
    assert C.LEVERAGE_TIER_ASOF_FALLBACK_SESSIONS == 1      # owner 2026-12-24 Q2
    assert C.LEVERAGE_TIER_MIN_USABLE_ROWS == 10            # owner 2026-12-24 (review item 1)
    assert C.LEVERAGE_LIMIT_DRAWDOWN_X < C.LEVERAGE_LIMIT_X


def test_the_retired_constants_are_gone():
    assert not hasattr(C, "LEVERAGE_GIVEBACK_MIN_HISTORY_DAYS")
    assert not hasattr(C, "LEVERAGE_GIVEBACK_CONFIRM_DAYS")


# ── limit_for ────────────────────────────────────────────────────────────────

def test_limit_for_none_is_the_normal_limit_not_unread():
    t = LL.limit_for(None)
    assert t["limit_x"] == NORMAL and t["tier"] == "normal"
    assert t["reasons"] == [] and t["unread"] is False


@pytest.mark.parametrize("ctx", [{}, {"drawdown": None}, {"drawdown": {}}, "garbage", 7, [],
                                 {"drawdown": {"state": "unread", "why": "boom"}},
                                 {"drawdown": {"state": "measured", "drawdown_pct": None}},
                                 {"drawdown": {"state": "measured", "drawdown_pct": float("nan")}},
                                 {"drawdown": {"state": "measured", "drawdown_pct": "x"}}])
def test_limit_for_anything_unreadable_is_the_lower_tier_and_unread(ctx):
    t = LL.limit_for(ctx)
    assert t["limit_x"] == DRAWDOWN and t["tier"] == "drawdown" and t["unread"] is True
    assert len(t["reasons"]) == 1 and t["reasons"][0]


def test_limit_for_carries_the_unread_reason_text():
    t = LL.limit_for(ED.unread_ctx(ED.WHY_FLOWS))
    assert t["reasons"] == [ED.WHY_FLOWS]


def test_limit_for_boundary_is_inclusive():
    at = LL.limit_for(measured(C.LEVERAGE_GIVEBACK_DRAWDOWN_PCT))
    assert at["tier"] == "drawdown" and at["unread"] is False and at["limit_x"] == DRAWDOWN
    just = LL.limit_for(measured(C.LEVERAGE_GIVEBACK_DRAWDOWN_PCT + 0.01))
    assert just["tier"] == "normal" and just["limit_x"] == NORMAL


def test_limit_for_copies_the_read_fields():
    t = LL.limit_for(measured(-12.3, as_of_fell_back_from="2026-12-24", fell_back_why="x"))
    assert (t["as_of"], t["drawdown_pct"], t["peak_date"]) == ("2026-12-23", -12.3, "2026-12-03")
    assert t["lookback"] == C.LEVERAGE_GIVEBACK_LOOKBACK_DAYS
    assert t["as_of_fell_back_from"] == "2026-12-24"


def test_the_tiers_limit_can_never_exceed_the_normal_limit(monkeypatch):
    monkeypatch.setattr(LL, "LEVERAGE_LIMIT_DRAWDOWN_X", 3.0)
    assert LL.limit_for(measured(-30.0))["limit_x"] == NORMAL
    assert LL.limit_for({})["limit_x"] == NORMAL


def test_the_line_comes_from_the_constant(monkeypatch):
    monkeypatch.setattr(LL, "LEVERAGE_GIVEBACK_DRAWDOWN_PCT", -12.0)
    assert LL.limit_for(measured(-11.0))["tier"] == "normal"
    assert LL.limit_for(measured(-12.0))["tier"] == "drawdown"


# ── Plan test 10: boundaries through the real read ───────────────────────────

def _tier_for(rows):
    return LL.limit_for({"drawdown": ED.read(rows, [], now_et=NOW)})


def test_exactly_at_the_line_is_in_the_tier_and_a_cent_above_is_not():
    at = _tier_for(pad_before([_row("2026-12-10", 1000.0), _row("2026-12-23", 900.0)]))
    assert at["tier"] == "drawdown" and at["limit_x"] == DRAWDOWN and not at["unread"]
    above = _tier_for(pad_before([_row("2026-12-10", 1000.0), _row("2026-12-23", 900.01)]))
    assert above["tier"] == "normal" and above["limit_x"] == NORMAL


def test_a_missing_previous_session_row_is_the_lower_tier_with_unread_set():
    t = _tier_for(pad_before([_row("2026-12-10", 1000.0)]))
    assert t["tier"] == "drawdown" and t["unread"] is True
    assert t["reasons"] == ["there is no account record for the Wed Dec 23 close"]


# ── Plan test 9: every unread input gives the lower tier, never the normal one ─

def _frame(**kw):
    return pd.DataFrame(pad_before([_row("2026-12-10", 1000.0), _row("2026-12-23", 1000.0, **kw)]))


class _Boom:
    def copy(self):
        raise RuntimeError("boom")


def _prov(d, eq, **kw):
    return _row(d, eq, journal_max_trade_id=5, book_positions={}, **kw)


def _cases():
    clean = pd.DataFrame(pad_before([_row("2026-12-10", 1000.0), _row("2026-12-23", 1000.0)]))
    # The as-of row is the only thing wrong in each "only" case: the window is padded with flat
    # usable records that end on 12-21, so the prior session (12-22) has none and no fallback
    # rescues the bad as-of row, and coverage is never what makes the read unread.
    only = lambda r: pd.DataFrame(flat_run(date(2026, 12, 21), 10, 1000.0) + [r])   # noqa: E731
    empty_trades = pd.DataFrame(columns=["id", "traded_at"])
    late = pd.DataFrame([{"id": 6, "ticker": "AAA", "action": "BUY", "shares": 10.0,
                          "price": 10.0, "traded_at": "2026-12-23T19:00:00Z"}])
    return {
        "acct None": (None, [], empty_trades, NOW),
        "trades None": (pd.DataFrame(pad_before([_prov("2026-12-23", 1000.0)])), [], None, NOW),
        "flows None": (clean, None, empty_trades, NOW),
        "missing as-of row": (pd.DataFrame(pad_before([_row("2026-12-10", 1000.0)])), [], empty_trades, NOW),
        "masked as-of row": (only(_prov("2026-12-23", 1000.0)), [], late, NOW),
        "NaN equity": (only(_row("2026-12-23", float("nan"))), [], empty_trades, NOW),
        "cash read 15:59 ET": (only(_row("2026-12-23", 1000.0, cash="2026-12-23T20:59:00Z")),
                               [], empty_trades, NOW),
        "now_et None": (clean, [], empty_trades, None),
        "non-positive window": (only(_row("2026-12-23", 0.0)), [], empty_trades, NOW),
        "raising frame": (_Boom(), [], empty_trades, NOW),
    }


@pytest.mark.parametrize("case", list(_cases()))
def test_every_unread_input_is_the_lower_tier_never_the_normal_one(case):
    acct, flows, trades, now = _cases()[case]
    ctx = ED.tier_ctx(acct, flows, trades, now_et=now)
    assert ctx["drawdown"]["state"] == "unread", ctx
    out = LL.apply(BASIS, 20000.0, tier_ctx=ctx)           # 2.0x: ok at 2.25, called at 1.75
    assert out["state"] == "called" and out["called_by"] == "leverage", out
    assert out["leverage_max"] == DRAWDOWN and out["tier_unread"] is True
    assert out["limit_tier"] == "drawdown" and out["tier_why"]


# ── apply in the tier ────────────────────────────────────────────────────────

def test_dormant_apply_without_a_tier_ctx_is_the_normal_limit():
    out = LL.apply(BASIS, 17500.0)
    assert out["state"] == "ok" and out["leverage_max"] == NORMAL
    assert out["leverage_room"] == pytest.approx(NORMAL * 10000.0 - 17500.0) == 5000.0
    assert out["limit_tier"] == "normal" and out["limit_normal"] == NORMAL
    assert out["tier_unread"] is False and out["tier_why"] is None


def test_in_the_tier_the_limit_is_inclusive_at_the_lower_figure():
    ctx = measured(-12.3)
    called = LL.apply(BASIS, 17500.0, tier_ctx=ctx)
    assert called["state"] == "called" and called["called_by"] == "leverage"
    assert "at or above your 1.75× limit" in called["reason"]
    ok = LL.apply(BASIS, 17499.99, tier_ctx=ctx)
    assert ok["state"] == "ok" and ok["leverage_room"] == pytest.approx(0.01, abs=1e-6)
    assert ok["leverage_max"] == DRAWDOWN
    assert ok["tier_drawdown_pct"] == -12.3 and ok["tier_peak_date"] == "2026-12-03"
    assert ok["tier_as_of"] == "2026-12-23" and ok["tier_unread"] is False


def test_after_buy_reads_the_tiers_limit():
    ok = LL.apply(BASIS, 15000.0, tier_ctx=measured(-12.3))
    ab = LL.after_buy(ok, 2500.0)
    assert ab["limit"] == DRAWDOWN and ab["at_limit"] is True
    assert LL.after_buy(ok, 2499.0)["at_limit"] is False


def test_a_normal_measured_tier_changes_nothing_but_the_fields():
    plain = LL.apply(BASIS, 17500.0)
    tiered = LL.apply(BASIS, 17500.0, tier_ctx=measured(-3.0))
    for k in ("state", "leverage", "leverage_max", "leverage_room", "leverage_gross"):
        assert plain[k] == tiered[k]
    assert tiered["limit_tier"] == "normal" and tiered["tier_drawdown_pct"] == -3.0


def test_a_non_ok_basis_passes_through_untouched():
    unknown = {"state": "unknown", "reason": "x"}
    assert LL.apply(unknown, 1.0, tier_ctx=measured(-30.0)) == unknown


# ── tier_clause ──────────────────────────────────────────────────────────────

def _cache(tier=True, **kw):
    out = LL.apply(BASIS, 15000.0, tier_ctx=measured(-27.7, peak_date="2026-10-09") if tier else None)
    out.update(kw)
    return ec.broker_fields(out)


def test_clause_is_none_in_the_normal_tier_and_for_garbage():
    assert LL.tier_clause(_cache(tier=False)) is None
    for bad in (None, {}, "x", 5, [], {"limit_tier": "normal"}):
        assert LL.tier_clause(bad) is None


def test_measured_clause_text():
    assert LL.tier_clause(_cache()) == (
        "Your limit today is 1.75×, not 2.25×: the account is 27.7% below its 21-session high "
        "(Fri Oct 9 close) as of the Wed Dec 23 close. It returns to 2.25× after a close less "
        "than 10% below its 21-session high.")


def test_fallback_clause_names_the_date_used_and_why():
    c = _cache(tier_as_of_fell_back_from="2026-12-24", tier_fell_back_why="a trade logged after it")
    assert LL.tier_clause(c).endswith(
        " The Thu Dec 24 close record can't be used yet (a trade logged after it), "
        "so the Wed Dec 23 close is used.")


def test_unread_clause_text():
    ctx = ED.unread_ctx(ED.WHY_FLOWS)
    c = ec.broker_fields(LL.apply(BASIS, 15000.0, tier_ctx=ctx))
    assert LL.tier_clause(c) == (
        "Your limit today is 1.75×, not 2.25×: the account's drawdown couldn't be read "
        "(deposits and withdrawals couldn't be read). It returns to 2.25× once the drawdown "
        "can be read and is less than 10% below its 21-session high.")


def test_clause_numbers_follow_the_constants(monkeypatch):
    monkeypatch.setattr(LL, "LEVERAGE_GIVEBACK_DRAWDOWN_PCT", -12.0)
    monkeypatch.setattr(LL, "LEVERAGE_GIVEBACK_LOOKBACK_DAYS", 30)
    monkeypatch.setattr(LL, "LEVERAGE_LIMIT_DRAWDOWN_X", 1.5)
    c = ec.broker_fields(LL.apply(BASIS, 10000.0, tier_ctx=measured(-13.0, lookback=None)))
    text = LL.tier_clause(c)
    assert "1.5×" in text and "less than 12% below" in text and "30-session" in text


def test_clause_never_has_a_dollar_markdown_or_disclaimer_words():
    for c in (_cache(), _cache(tier_as_of_fell_back_from="2026-12-24",
                               tier_fell_back_why="no record"),
              ec.broker_fields(LL.apply(BASIS, 15000.0, tier_ctx=ED.unread_ctx("a $5 why")))):
        t = LL.tier_clause(c)
        low = t.lower()
        assert t.startswith("Your limit today is")
        assert "returns to" in t
        for banned in ("$", "**", "awareness", "informational", "only for", "sell"):
            assert banned not in low, (banned, t)


def test_clause_does_not_raise_on_a_broken_cache():
    broken = {"limit_tier": "drawdown", "leverage_max": object(), "tier_drawdown_pct": object(),
              "tier_peak_date": object(), "tier_as_of": 5, "tier_lookback": object()}
    assert LL.tier_clause(broken) is None or isinstance(LL.tier_clause(broken), str)


def test_session_text_matches_market_trend():
    from stock_analyzer import market_trend
    from datetime import date, timedelta
    d = date(2026, 1, 1)
    for i in range(800):
        x = d + timedelta(days=i)
        assert LL._fmt_session(x.isoformat()) == market_trend.fmt_session(x)
    assert LL._fmt_session("nonsense") is None


# ── effective_capital carriers ───────────────────────────────────────────────

def test_budget_inputs_carries_leverage_ctx_only_when_passed():
    base = ec.budget_inputs(10000.0, 5000.0, "levered", {"cash_balance": 1.0, "updated_at": "x"})
    assert "leverage_ctx" not in base
    ctx = measured(-12.3)
    assert ec.budget_inputs(1.0, 1.0, "levered", None, leverage_ctx=ctx)["leverage_ctx"] is ctx
    assert ec.budget_inputs(1.0, 1.0, "levered", None, leverage_ctx=None)["leverage_ctx"] is None


def test_reconciled_basis_hands_the_tier_ctx_to_apply():
    now = datetime(2026, 12, 24, 15, 0, tzinfo=ET)
    day = now.date()
    acct = {"cash_balance": -6000.0, "updated_at": "2026-12-24T19:00:00Z"}
    trades = pd.DataFrame(columns=["traded_at", "action", "ticker", "shares", "price",
                                   "traded_at_time_kind"])
    plain = ec.budget_inputs(12000.0, 6000.0, "levered", acct)
    tiered = ec.budget_inputs(12000.0, 6000.0, "levered", acct, leverage_ctx=measured(-12.3))
    a = ec.reconciled_basis(plain, trades, day, now)
    b = ec.reconciled_basis(tiered, trades, day, now)
    assert a["leverage_max"] == NORMAL and a["limit_tier"] == "normal"
    assert b["leverage_max"] == DRAWDOWN and b["limit_tier"] == "drawdown"
    assert b["state"] == "called" and a["state"] == "ok"          # 2.0x: over 1.75, under 2.25


def test_broker_fields_and_log_suffix_carry_the_tier():
    f = ec.broker_fields(LL.apply(BASIS, 15000.0, tier_ctx=measured(-12.34)))
    assert f["limit_tier"] == "drawdown" and f["limit_normal"] == NORMAL
    assert f["tier_drawdown_pct"] == -12.34 and f["tier_unread"] is False
    assert f["tier_as_of"] == "2026-12-23" and f["tier_lookback"] == 21
    suffix = ec.budget_log_suffix({**f, "leverage_left": 1000.0})
    assert "limit=1.75 tier=drawdown dd=-12.3" in suffix and "tier_unread" not in suffix
    unread = ec.broker_fields(LL.apply(BASIS, 15000.0, tier_ctx=ED.unread_ctx("why")))
    assert " tier=drawdown dd=n/a tier_unread=1 lev_left=" in ec.budget_log_suffix(unread)
    plain = ec.broker_fields(LL.apply(BASIS, 15000.0))
    assert " limit=2.25 tier=normal dd=n/a lev_left=" in ec.budget_log_suffix(plain)
    # a dict without the tier fields logs exactly as before C4
    assert "tier" not in ec.budget_log_suffix(None)
    assert "tier" not in ec.budget_log_suffix({"basis_source": "journal"})


# ── fences ───────────────────────────────────────────────────────────────────

def _imports(name):
    tree = ast.parse((ROOT / "stock_analyzer" / name).read_text(encoding="utf-8-sig"))
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods.update(a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            mods.add(n.module or "")
    return mods


def test_leverage_limits_still_imports_only_math_and_the_constants():
    mods = _imports("leverage_limits.py")
    assert {m.split(".")[0] for m in mods} <= {"__future__", "math", "stock_analyzer"}
    assert all(m.startswith("stock_analyzer.constants") for m in mods
               if m.startswith("stock_analyzer"))


def test_no_sell_stop_or_trim_module_imports_equity_drawdown():
    sell_like = ("exit_advisor", "risk_advisor", "stop", "trim", "sell", "conditional_exit")
    for path in (ROOT / "stock_analyzer").glob("*.py"):
        if path.name == "equity_drawdown.py":
            continue
        low = path.name.lower()
        if any(w in low for w in sell_like):
            assert not any(m.endswith("equity_drawdown") for m in _imports(path.name)), path.name

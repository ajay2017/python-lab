"""LeverageLimits C4a: the drawdown tier's one voice (`leverage_limits.tier_clause`) on every
surface that states the limit: Home's decision text, the Risk Analysis banner, the budget status
line, the Trade Journal BUY preview and the pick emails. Golden rule: each text states the
decision (today's lower limit and what returns it), never a disclaimer; no `$`, no markdown."""
import html as _html
from datetime import date, datetime

import pandas as pd
import pytest

from stock_analyzer import budget_view as bv
from stock_analyzer import effective_capital as ec
from stock_analyzer import equity_drawdown as ED
from stock_analyzer import leverage_decision_text as ldt
from stock_analyzer import leverage_limits as LL
from stock_analyzer import notify

pytestmark = pytest.mark.fast

TODAY = "2026-12-23"
BASIS = {"state": "ok", "basis": 10000.0, "source": "journal"}
CLAUSE_HEAD = "Your limit today is 1.75×, not 2.25×: "


def _measured(dd=-27.7):
    return {"drawdown": {"state": "measured", "drawdown_pct": dd, "peak_date": "2026-10-09",
                         "as_of": "2026-12-23", "as_of_fell_back_from": None,
                         "fell_back_why": None, "why": None, "lookback": 21,
                         "peak_sessions_ago": 54, "rows_used": 21}}


def _cache(ctx, gross=15000.0, **kw):
    res = LL.apply(BASIS, gross, tier_ctx=ctx)
    c = {"state": res["state"], "called_by": res.get("called_by"), "reason": res.get("reason"),
         "basis_source": "journal", "day": TODAY, "leverage_left": res.get("leverage_room"),
         "pct_used": 5.0, "used_logged": 0.0, "used_allocated": 0.0, "used_list": 0.0,
         "left": 4000.0, "broker_rec": None, **ec.broker_fields(res)}
    c.update(kw)
    return c


def _no_banned(text):
    low = text.lower()
    for banned in ("awareness", "informational", "only for", "sell", "**"):
        assert banned not in low, (banned, text)


# ── decision_text (Home) ─────────────────────────────────────────────────────

def test_decision_text_in_the_tier_states_the_clause_before_the_no_trim_tail():
    text = ldt.decision_text(_cache(_measured()), TODAY)
    clause = LL.tier_clause(_cache(_measured()))
    assert "New buys aren't held for leverage today" in text
    assert text.endswith(" " + clause + " No trim for leverage today.")
    assert CLAUSE_HEAD in text and "27.7% below its 21-session high" in text


def test_decision_text_called_in_the_tier_reads_the_lower_limit_and_the_clause():
    text = ldt.decision_text(_cache(_measured(), gross=17500.0), TODAY)
    assert "at or above your 1.75× limit" in text
    assert CLAUSE_HEAD in text and text.endswith("No trim for leverage today.")


def test_decision_text_unread_tier_says_why():
    text = ldt.decision_text(_cache(ED.unread_ctx(ED.WHY_LOAD)), TODAY)
    assert "the account's drawdown couldn't be read (the account history couldn't be loaded)" in text


def test_decision_text_is_unchanged_in_the_normal_tier_and_for_a_stale_day():
    normal = _cache(None)
    assert LL.tier_clause(normal) is None
    assert CLAUSE_HEAD not in ldt.decision_text(normal, TODAY)
    stale = ldt.decision_text(_cache(_measured(), day="2026-12-22"), TODAY)
    assert CLAUSE_HEAD not in stale and "hasn't been built yet" in stale


def test_decision_text_mask_hides_dollars_and_keeps_the_clause():
    c = _cache(_measured())
    masked = ldt.decision_text(c, TODAY, mask=True)
    assert "$" not in masked and "••••••" in masked
    assert LL.tier_clause(c) in masked


# ── the banner, the status line, the preview ─────────────────────────────────

def test_leverage_banner_appends_the_clause_when_called_in_the_tier():
    c = _cache(_measured(), gross=17500.0)
    banner = bv.leverage_banner(c)
    assert banner.startswith("⛔ Not buying today: account leverage is")
    assert banner.endswith(" " + LL.tier_clause(c))
    _no_banned(LL.tier_clause(c))
    assert bv.leverage_banner(_cache(None, gross=25000.0)).count("Your limit today") == 0


def test_status_line_appends_the_clause_after_the_leverage_suffix():
    c = _cache(_measured())
    line = bv.status_line_text(c)
    assert " · leverage " in line and line.index(" · leverage ") < line.index(CLAUSE_HEAD)
    assert " · " + LL.tier_clause(c) in line
    assert CLAUSE_HEAD not in bv.status_line_text(_cache(None))


def test_status_line_mask_keeps_the_clause():
    c = _cache(_measured())
    masked = bv.status_line_text(c, mask=True)
    assert "$" not in masked and LL.tier_clause(c) in masked


MON = date(2026, 11, 16)
NOW_MON = datetime(2026, 11, 16, 18, 0, tzinfo=__import__("datetime").timezone.utc)
_COLS = ["traded_at", "action", "ticker", "shares", "price", "traded_at_time_kind"]


def _inputs(gross, net, ctx):
    return ec.budget_inputs(
        gross, net, "levered",
        {"cash_balance": net - gross, "updated_at": "2026-11-16T16:15:00Z"}, leverage_ctx=ctx)


def _preview(gross, net, pending, ctx):
    return bv.buy_preview(_inputs(gross, net, ctx), pd.DataFrame(columns=_COLS), pending, MON,
                          NOW_MON)


def test_buy_preview_at_the_tiers_limit_appends_the_clause_and_never_blocks():
    p = _preview(10000.0, 5000.0, 1000.0, _measured())          # 2.0x, over 1.75x
    assert p["state"] == "leverage"
    assert "at or above your 1.75× limit" in p["text"] and CLAUSE_HEAD in p["text"]
    assert p["text"].count("This entry is not blocked.") == 1


def test_buy_preview_under_the_tiers_limit_appends_the_clause_after_the_after_buy_text():
    p = _preview(10000.0, 7000.0, 500.0, _measured())           # 1.43x -> 1.5x after
    assert p["state"] == "ok"
    assert "under your 1.75× limit." in p["text"]
    assert p["text"].index("Account leverage after this buy") < p["text"].index(CLAUSE_HEAD)
    assert p["text"].endswith("below its 21-session high.")


def test_buy_preview_normal_tier_is_unchanged():
    p = _preview(10000.0, 7000.0, 500.0, None)
    assert CLAUSE_HEAD not in p["text"] and "under your 2.25× limit." in p["text"]
    q = _preview(10000.0, 7000.0, 500.0, _measured(-3.0))
    assert q["text"] == p["text"]


# ── the pick emails ──────────────────────────────────────────────────────────

def _email_cache(ctx, gross):
    c = _cache(ctx, gross=gross)
    c.update({"pct_used": 10.0, "used_logged": 0.0, "used_allocated": 0.0, "used_list": 0.0,
              "left": 3500.0, "leverage": c.get("leverage"), "broker_rec": None})
    return c


def test_email_banner_ok_branch_carries_the_escaped_clause():
    c = _email_cache(_measured(), 15000.0)
    banner = notify._budget_banner(c, "this list")
    assert _html.escape(LL.tier_clause(c)) in banner
    assert "**" not in banner and "$5" not in banner.split(CLAUSE_HEAD)[-1]


def test_email_banner_called_branch_carries_the_clause():
    c = _email_cache(_measured(), 17500.0)
    assert c["state"] == "called"
    banner = notify._budget_banner(c, "this list")
    assert _html.escape(LL.tier_clause(c)) in banner
    assert "at or above your 1.75× limit" in banner


def test_email_banner_is_unchanged_in_the_normal_tier():
    banner = notify._budget_banner(_email_cache(None, 15000.0), "this list")
    assert "Your limit today" not in banner


def test_email_clause_escapes_a_hostile_reason():
    ctx = ED.unread_ctx("<script>x</script>")
    c = _email_cache(ctx, 15000.0)
    banner = notify._budget_banner(c, "this list")
    assert "<script>" not in banner and "&lt;script&gt;" in banner


# ── golden rule: every state of the clause decides ───────────────────────────

@pytest.mark.parametrize("ctx", [
    _measured(), ED.unread_ctx(ED.WHY_FLOWS), ED.unread_ctx(ED.WHY_CHECK),
    {"drawdown": {**_measured()["drawdown"], "as_of_fell_back_from": "2026-12-24",
                  "fell_back_why": "a trade logged after it"}}])
def test_every_state_of_the_clause_states_the_limit_and_the_way_back(ctx):
    t = LL.tier_clause(_cache(ctx))
    assert t.startswith("Your limit today is 1.75×, not 2.25×: ")
    assert "returns to 2.25×" in t
    assert "$" not in t
    _no_banned(t)

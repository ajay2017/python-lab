"""A8 ResearchReportPack C1-b1: the pure decision core of the 📄 Full report (not wired to any page).

`research_report.build_core` relays the Research box's decision (`rl`, app.py `_relay_buy_view`'s
dict) and decides nothing. Pinned here: the decision banner equals the view field by field for every
`by`; an unknown `by` fails closed; the check-row registry is total over `DEFAULT_CHECKS` and never shows
a pass without evidence the check ran; the group row's states and its unread form behind a hold the group step
didn't run for (never a pass); the change / risk / book / next-step sections; the AST rule (it never calls a decision
function); the golden-rule phrase list; never raises. No network, no DB, no app.py.
"""
from __future__ import annotations

import ast
import copy
import datetime
import logging
import pathlib
import sys
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from stock_analyzer import buy_decision as bd
from stock_analyzer import entry_eligibility as ee
from stock_analyzer import entry_rr_hold as erh
from stock_analyzer import entry_stretch as es
from stock_analyzer import group_cap, price_dispute_hold
from stock_analyzer import group_cap_surfaces as gcs
from stock_analyzer import research_report as rr
from stock_analyzer import verdict_distance as vdist
from stock_analyzer.constants import CORR_HIGH_PAIRS_THRESHOLD, GROUP_CEILING, RR_ENTRY_MIN
from tests import test_buy_decision as TB
from tests.test_group_cap_c2a import _firm_read, _free_df
from tests.test_group_cap_c2b import _UNREAD, _linked_df

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_MODULE = _ROOT / "stock_analyzer" / "research_report.py"
ET = ZoneInfo("America/New_York")
T = TB.TICKER
FORBIDDEN_CALLS = frozenset({
    "decide", "research_view", "_research_view", "_budget_gate", "research_gate", "row_view",
    "session_hold", "entry_check", "analysis_entry_decision", "apply", "apply_group", "decide_for",
    "plan", "plan_downstream", "ask_for", "compose"})
BANNED = ("consider", "your call", "your judgment", "may want", "awareness only", "informational",
          "not a verdict", "facts only", "monitor closely", "for reference only")
SECTIONS = ("header", "decision", "checks", "change", "risk", "book", "next_step")
HOME_ROW = {"Shares": 10.0, "Price": 100.0, "Stop": 90.0, "Gap to Stop (%)": 10.0, "Score": 70.0,
            "Signal": "Buy"}
HOME_AT = datetime.datetime(2026, 12, 21, 10, 42, tzinfo=ET)
BUDGET = {"state": "ok", "day": "2026-12-21", "left": 1234.5, "leverage": 1.8, "leverage_max": 2.25,
          "computed_at": "2026-12-21T10:42:00-05:00", "per_ticker": {}, "called_by": None,
          "reason": None}
RELOAD = "No step until the check can run: reload the page."


# ───────────────────────────── fixtures ─────────────────────────────
def _df():
    return pd.DataFrame({"Close": [1.0, 2.0]}, index=pd.to_datetime(["2026-12-17", "2026-12-18"]))


def _kw(**over):
    k = dict(ticker=T, bundle=TB._bundle(total=70.0, df=_df()), now_et=TB.NOW, today=TB.TODAY)
    k.update(over)
    return k


def _rl(d, v, *, book=None, run=None, vi=None):
    return {"decision": d, "inputs": {}, "size": None,
            "vi": {"refresh": False, "held_row": None, "stop_breached": False, "sells": None,
                   **(vi or {})},
            "view": v, "book": TB._book() if book is None else book,
            "run": TB._run() if run is None else run}


def _stub_gate(monkeypatch, badge, tone="grey", title="T"):
    gate = {"badge": badge, "tone": tone, "title": title, "body": "", "source": None,
            "caption": None}
    monkeypatch.setattr(bd.buy_size, "research_gate", lambda size, t, _g=gate: _g)


def _by_cases(monkeypatch):
    """[(by, rl)] for every branch of `research_view`, built with the real `decide`."""
    out = []

    def add(by, d, v, **kw):
        out.append((by, _rl(d, v, **kw)))

    hb = TB._held_book()
    held = TB._decide(book=hb)
    add("crash", TB._crashed_decision(), TB._rv(None))
    add("act_sell", held, TB._rv(held, sells={T}), book=hb)
    wd = TB._decide(bundle={})
    add("withheld", wd, TB._rv(wd))
    ub = TB._book(holdings_state="unknown")
    hu = TB._decide(book=ub)
    add("holdings_unknown", hu, TB._rv(hu), book=ub)
    upb = TB._book(unpriced={T})
    up = TB._decide(book=upb)
    add("unpriced", up, TB._rv(up), book=upb)
    add("reduce", held, TB._rv(held, reduce=True), book=hb)
    add("stop_breached", held, TB._rv(held, stop_breached=True), book=hb,
        vi={"stop_breached": True})
    tr = TB._decide(book=hb, run=TB._run(trend=TB.HOLD_S))
    add("trend", tr, TB._rv(tr, trend_state=TB.HOLD_S), book=hb, run=TB._run(trend=TB.HOLD_S))
    add("stale", held, TB._rv(held, withheld_line=f"No decision on {T}: its sale couldn't be read."),
        book=hb, vi={"refresh": True})
    add("session", held, TB._rv(held, now_et=TB._CLOSED), book=hb)
    add("budget", held, TB._rv(held, budget=TB.CALLED), book=hb)
    add("add_call", held, TB._rv(held), book=hb)
    nb = TB._decide(bundle=TB._bundle("Hold"))
    add("not_a_buy", nb, TB._rv(nb))
    d = TB._decide()
    _stub_gate(monkeypatch, "Not a buy today", "amber", "Not a buy today — room is under one share")
    add("size", d, TB._rv(d))
    monkeypatch.undo()
    add("buy", d, TB._rv(d))
    bear = TB._decide(run=TB._run(tone=TB.BEAR))
    add("entry_hold", bear, TB._rv(bear, tone_state=TB.BEAR), run=TB._run(tone=TB.BEAR))
    crun = TB._run()
    crun["run_ctx"] = None
    cd = TB._decide(run=crun)
    add("entry_crashed", cd, TB._rv(cd), run=crun)
    nd = {"basis": "equity", "label": "Buy", "held": False, "unpriced": False, "offer_size": False,
          "entry_checked": False, "reason_if_no_size": "no reading today"}
    add("no_decision", nd, TB._rv(nd))
    _stub_gate(monkeypatch, "Before the open", "grey", "Before the open — no buy is sized yet")
    add("session", d, TB._rv(d))
    monkeypatch.undo()
    return out


def _build(rl, **over):
    return rr.build_core(rl, **_kw(**over))


def _rows(out):
    return {r["key"]: r for r in out["checks"]["rows"]}


def _book_row(out, key):
    return next(r for r in out["book"]["rows"] if r["key"] == key)


def _walk_strings(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from _walk_strings(v)
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from _walk_strings(v)


def _buy_rl(**over):
    d = TB._decide(**over)
    return _rl(d, TB._rv(d))


def _with_decision(rl, **patch):
    """A copy of `rl` whose decision carries `patch` (to reach a state a real decide doesn't make)."""
    out = dict(rl)
    out["decision"] = {**rl["decision"], **patch}
    return out


def _hold_rl(tone=None, trend=None):
    run = TB._run(tone=tone or TB.FLAT, trend=trend or TB.CLEAR_S)
    d = TB._decide(run=run)
    v = TB._rv(d, tone_state=tone or TB.FLAT, trend_state=trend or TB.CLEAR_S)
    return _rl(d, v, run=run)


def _held_rl(**vi):
    held = TB._decide(book=TB._held_book())
    return _rl(held, TB._rv(held), book=TB._held_book(), vi=vi or None)


# ═══════════════ §2 the banner is the view, field by field ═══════════════════════════════
def test_every_by_is_covered_by_the_fixtures(monkeypatch):
    assert {by for by, _ in _by_cases(monkeypatch)} == set(bd.VIEW_BY)


def test_the_module_by_groups_are_real_view_by_values():
    assert (rr._NO_DECISION_BYS | rr._HELD_ADD_BYS | rr._ENTRY_RAN_BYS) <= bd.VIEW_BY


def test_the_banner_equals_the_view_field_by_field_for_every_by(monkeypatch):
    for by, rl in _by_cases(monkeypatch):
        dec = _build(rl)["decision"]
        assert dec["state"] == "ok" and dec["why"] is None
        for k in ("badge", "tone", "title", "body", "source", "caption", "by"):
            assert dec[k] == rl["view"][k], (by, k)
        assert dec["by"] == by


def test_every_section_carries_a_state_and_a_why_for_every_by(monkeypatch):
    for by, rl in _by_cases(monkeypatch):
        out = _build(rl)
        assert set(out) == {"ticker", *SECTIONS}
        for s in SECTIONS:
            assert out[s]["state"] in rr.SECTION_STATES and "why" in out[s], (by, s)


def test_the_builder_never_mutates_the_relay(monkeypatch):
    for by, rl in _by_cases(monkeypatch):
        before = copy.deepcopy(rl)
        _build(rl, home_row=dict(HOME_ROW))
        assert rl == before, by


# ═══════════════ an unknown or missing `by` fails closed ═════════════════════════════════
@pytest.mark.parametrize("bad", ["mystery", None, "", 3, ["buy"]])
def test_an_unknown_by_fails_every_section_closed_and_logs(caplog, bad):
    rl = _buy_rl()
    rl["view"] = {**rl["view"], "by": bad}
    with caplog.at_level(logging.WARNING, logger="stock_analyzer.research_report"):
        out = _build(rl)
    assert any("view `by`" in r.getMessage() for r in caplog.records)
    assert out["decision"]["title"] == rl["view"]["title"]           # relayed as is
    for row in out["checks"]["rows"]:
        assert row["state"] == "not_run" and row["reading"] == "not run: no decision"
    assert out["change"]["state"] == "not_applicable"
    assert out["risk"]["state"] == "not_applicable"
    assert out["next_step"]["text"] == RELOAD and out["next_step"]["button"] is None


def test_a_missing_view_fails_the_decision_section_and_the_rest_closed():
    rl = _buy_rl()
    rl["view"] = None
    out = _build(rl)
    assert out["decision"]["state"] == "unavailable"
    assert all(r["state"] == "not_run" for r in out["checks"]["rows"])
    assert out["next_step"]["button"] is None


# ═══════════════ §1 header ═════════════════════════════════════════════════════════════
def test_header_equity_score_and_price():
    h = _build(_buy_rl())["header"]
    assert h["state"] == "ok" and h["ticker"] == T and h["score"] == 70.0
    assert h["score_basis"] == "equity" and h["price"] == 100.0


def test_header_fund_reads_etf_total_never_total():
    d = TB._decide(bundle=TB._etf_bundle("Buy"))
    bundle = {**TB._etf_bundle("Buy"), "total": 12.0, "etf_total": 70.0}
    h = rr.build_core(_rl(d, TB._rv(d)), **_kw(bundle=bundle))["header"]
    assert h["score"] == 70.0 and h["score_basis"] == "etf"


def test_header_withheld_and_unreadable_scores_are_none():
    wd = TB._decide(bundle={})
    h = rr.build_core(_rl(wd, TB._rv(wd)), **_kw(bundle={"total": 70.0}))["header"]
    assert h["score"] is None
    for bad in (None, float("nan"), float("inf"), True, "x"):
        out = rr.build_core(_buy_rl(), **_kw(bundle=TB._bundle(total=bad)))
        assert out["header"]["score"] is None


# ═══════════════ §3 the check-row registry ═════════════════════════════════════════════
def _check_names():
    return [fn.__name__[len("check_"):] for fn in ee.DEFAULT_CHECKS]


def test_every_default_check_maps_to_exactly_one_row_reader():
    names = _check_names()
    assert len(names) == len(set(names))
    assert set(names) == set(rr._ENTRY_ROWS)
    assert set(rr._ENTRY_ROWS).isdisjoint(rr._LATER_KEYS)


def test_rows_follow_default_checks_then_the_later_steps_each_exactly_once():
    out = _build(_buy_rl())
    keys = [r["key"] for r in out["checks"]["rows"]]
    assert keys == _check_names() + list(rr._LATER_KEYS)
    assert len(keys) == len(set(keys))
    assert list(rr._LATER_KEYS) == ["holdings", "sold", "fit", "rr", "group", "budget", "leverage",
                                    "size"]
    for r in out["checks"]["rows"]:
        assert set(r) == {"key", "label", "state", "reading", "clears_when"}
        assert r["state"] in rr.ROW_STATES and r["label"] and isinstance(r["reading"], str)


def test_a_new_default_check_without_a_reader_is_a_visible_not_wired_row(monkeypatch):
    def check_future(ctx):
        return None
    monkeypatch.setattr(ee, "DEFAULT_CHECKS", (*ee.DEFAULT_CHECKS, check_future))
    assert _rows(_build(_buy_rl()))["future"]["state"] == "not_wired"


def test_no_pass_without_evidence_on_a_no_decision_state(monkeypatch):
    for by, rl in _by_cases(monkeypatch):
        if by in rr._NO_DECISION_BYS or by == "not_a_buy" or rl["decision"].get("held"):
            assert all(r["state"] != "pass" for r in _build(rl)["checks"]["rows"]), by


_WHY = {
    "crash": "the buy check couldn't run", "entry_crashed": "the entry check couldn't run",
    "withheld": "the verdict is withheld", "holdings_unknown": "your holdings couldn't be read",
    "unpriced": f"your {T} holding couldn't be priced",
    "no_decision": "the buy check gave no reading", "not_a_buy": "the verdict is Hold",
}


def test_each_no_decision_state_reads_not_run_with_its_own_why(monkeypatch):
    seen = set()
    for by, rl in _by_cases(monkeypatch):
        if by in _WHY:
            seen.add(by)
            for r in _build(rl)["checks"]["rows"]:
                assert r["state"] == "not_run" and r["reading"] == f"not run: {_WHY[by]}", (by, r)
    assert seen == set(_WHY)


def test_a_held_name_reads_not_run_held_on_every_entry_row_and_the_add_call_on_size(monkeypatch):
    for by, rl in _by_cases(monkeypatch):
        if not rl["decision"].get("held") or by in _WHY or by == "stale":
            continue
        # under a sell banner the add isn't the story: "is held" only
        held_text = (f"not run: {T} is held" if by in ("act_sell", "reduce", "stop_breached")
                     else f"not run: {T} is held; its add is Grow Today's call")
        rows = _build(rl)["checks"]["rows"]
        for r in rows[:-1]:
            assert r["state"] == "not_run" and r["reading"] == held_text, (by, r["key"])
        size = rows[-1]
        if by in rr._HELD_ADD_BYS:
            assert size["state"] == "lane" and size["reading"] == rl["view"]["title"], by
        else:
            assert size["state"] == "not_run" and size["reading"] == held_text, by


def test_budget_and_leverage_pass_only_on_a_buy_today(monkeypatch):
    for by, rl in _by_cases(monkeypatch):
        rows = _rows(_build(rl))
        for k in ("budget", "leverage"):
            assert (rows[k]["state"] == "pass") == (by == "buy"), (by, k)


def test_budget_and_leverage_behind_a_hold_are_dated_facts_never_a_pass():
    rl = _hold_rl(tone=TB.BEAR)
    rl["book"] = TB._book(budget=BUDGET)
    rows = _rows(_build(rl))
    assert rows["budget"]["state"] == "not_reached"
    # The budget's dollar figure is the owner's money: stated only in the book's masked budget row.
    assert rows["budget"]["reading"] == "An earlier check holds the name."
    assert rows["budget"].get("money") is not True
    assert rows["leverage"]["state"] == "not_reached"
    assert rows["leverage"]["reading"] == (
        "An earlier check holds the name. For reference: 1.80× (🏠 Home, built 10:42 AM ET)")
    assert rows["size"]["state"] == "not_reached"


def test_unreadable_home_figures_show_no_figure():
    rl = _hold_rl(tone=TB.BEAR)
    for bad in (None, "x", {"state": "ok"}, {"left": float("nan"), "leverage": None}):
        rl["book"] = TB._book(budget=bad)
        rows = _rows(_build(rl))
        assert rows["budget"]["reading"] == "An earlier check holds the name."
        assert rows["leverage"]["reading"] == "An earlier check holds the name."


def test_a_buy_today_passes_only_the_checks_it_has_evidence_for():
    rl = _buy_rl()
    rl["book"] = TB._book(budget=BUDGET)
    rows = _rows(_build(rl))
    for k in ("stale", "tone", "macro", "news", "journal", "trend", "holdings", "sold", "fit",
              "budget", "leverage", "size"):
        assert rows[k]["state"] == "pass", k
    assert rows["earnings"]["state"] == "unread"
    for k in ("stretch", "price_dispute", "group"):
        assert rows[k]["state"] == "not_wired", k
    # the budget row states the pass; its dollar figure is in the book's masked budget row only
    assert rows["budget"]["reading"] == "Today's new-position budget leaves room."
    assert rows["leverage"]["reading"].endswith("(🏠 Home, built 10:42 AM ET)")


# ── per-row evidence ──
def test_stale_hold_unchecked_and_pass():
    rl = _buy_rl()
    assert _rows(_build(rl))["stale"]["state"] == "pass"
    held = _with_decision(rl, holds=[{"check": "stale", "reason": "score uses cached data",
                                      "clears_when": "a refresh brings fresh data"}])
    r = _rows(_build(held))["stale"]
    assert r["state"] == "hold" and r["reading"] == "score uses cached data"
    assert r["clears_when"] == "a refresh brings fresh data"
    unc = _with_decision(rl, unchecked=[{"check": "stale", "why": "no data bundle"}])
    r = _rows(_build(unc))["stale"]
    assert r["state"] == "unread" and r["reading"] == "no data bundle"


def test_tone_holds_and_unread_are_holds_not_passes():
    assert _rows(_build(_hold_rl(tone=TB.BEAR)))["tone"]["state"] == "hold"
    for chk in ("tone", "tone_unread"):
        rl = _with_decision(_buy_rl(), holds=[{"check": chk, "reason": "why", "clears_when": "c"}])
        assert _rows(_build(rl))["tone"]["state"] == "hold"


def test_macro_and_news_rows():
    base = _buy_rl()
    for chk in ("macro", "macro_unknown_sector", "macro_unread"):
        rl = _with_decision(base, holds=[{"check": chk, "reason": "r", "clears_when": "c"}])
        assert _rows(_build(rl))["macro"]["state"] == "hold"
    rl = _with_decision(base, holds=[{"check": "news", "reason": "r", "clears_when": "c"}])
    assert _rows(_build(rl))["news"]["state"] == "hold"


def test_earnings_never_passes_without_a_passed_note():
    rl = _buy_rl()
    r = _rows(_build(rl))["earnings"]
    assert r["state"] == "unread" and r["reading"].startswith("No earnings decision")
    noted = _with_decision(rl, passed=[*rl["decision"]["passed"],
                                       {"check": "earnings", "detail": "next report is in 40 days"}])
    r = _rows(_build(noted))["earnings"]
    assert r["state"] == "pass" and r["reading"] == "next report is in 40 days"


def test_earnings_row_for_a_fund_is_not_run_never_a_pass():
    d = TB._decide(bundle=TB._etf_bundle("Buy"))
    r = _rows(rr.build_core(_rl(d, TB._rv(d)), **_kw(bundle=TB._etf_bundle("Buy"))))["earnings"]
    assert r["state"] == "not_run" and "fund" in r["reading"]


def test_journal_row_states():
    assert _rows(_build(_buy_rl()))["journal"]["state"] == "pass"
    run = TB._run()
    run["run_ctx"] = {k: v for k, v in run["run_ctx"].items() if k != "trades_read"}
    d = TB._decide(run=run)
    r = _rows(_build(_rl(d, TB._rv(d), run=run)))["journal"]
    assert r["state"] != "pass"


def test_trend_row_states():
    assert _rows(_build(_buy_rl()))["trend"]["state"] == "pass"
    h = _rows(_build(_hold_rl(trend=TB.HOLD_S)))["trend"]
    assert h["state"] == "hold" and h["clears_when"]
    run = TB._run(trend=None)
    d = TB._decide(run=run)
    r = _rows(_build(_rl(d, TB._rv(d, trend_state=None), run=run)))["trend"]
    assert r["state"] != "pass"


def test_stretch_row_states():
    rl = _buy_rl()
    note = {"check": es.CHECK_STRETCH, "stretch": 1.2,
            "detail": "1.2 ATRs above its 20-day average, inside the entry limit"}
    r = _rows(_build(_with_decision(rl, passed=[note])))["stretch"]
    assert r["state"] == "pass" and r["reading"] == note["detail"]
    lane = {"check": es.CHECK_STRETCH, "lane": True, "detail": "🏠 Grow Today decides this entry"}
    assert _rows(_build(_with_decision(rl, passed=[lane])))["stretch"]["state"] == "lane"
    h = {"check": es.CHECK_STRETCH, "reason": "stretched", "clears_when": "lower"}
    assert _rows(_build(_with_decision(rl, holds=[h])))["stretch"]["state"] == "hold"
    assert _rows(_build(rl))["stretch"]["state"] == "not_wired"


def _pc(state):
    return {"state": state, "leg": None, "gap_pct": None, "tol_pct": None, "measured_at": None,
            "row": None}


def test_price_cross_check_row_states():
    rl = _buy_rl()
    r = _rows(rr.build_core(rl, **_kw(price_check=_pc(price_dispute_hold.AGREE))))["price_dispute"]
    assert r["state"] == "pass"
    assert _rows(_build(rl))["price_dispute"]["state"] == "not_wired"
    lane = _with_decision(rl, grow_lane=True)
    r = _rows(rr.build_core(lane, **_kw(price_check=_pc(price_dispute_hold.AGREE))))["price_dispute"]
    assert r["state"] == "lane"
    for bad in ("x", None, 3):
        r = _rows(rr.build_core(rl, **_kw(price_check={"state": bad})))["price_dispute"]
        assert r["state"] != "pass"


def test_holdings_row_is_a_pass_only_on_a_read_book():
    assert _rows(_build(_buy_rl()))["holdings"]["state"] == "pass"
    rl = _buy_rl()
    rl["book"] = TB._book(holdings_state="unknown")
    assert _rows(_build(rl))["holdings"]["state"] != "pass"


def test_sold_today_row_states():
    rl = _buy_rl()
    assert _rows(_build(rl))["sold"]["state"] == "pass"
    run = TB._run()
    run["sold"] = None
    assert _rows(_build(_rl(rl["decision"], rl["view"], run=run)))["sold"]["state"] != "pass"
    sold_run = TB._run(sold={T})
    d = TB._decide(run=sold_run)
    r = _rows(_build(_rl(d, TB._rv(d), run=sold_run)))["sold"]
    assert r["state"] == "hold"
    # the name in the sold set but no hold on the decision: never read as a pass
    sneaky = _rl(rl["decision"], rl["view"], run=TB._run(sold={T}))
    assert _rows(_build(sneaky))["sold"]["state"] != "pass"


def test_portfolio_fit_row_states():
    assert _rows(_build(_buy_rl()))["fit"]["state"] == "pass"
    d = TB._decide(sctx=TB._sctx(weight=99.0))
    r = _rows(_build(_rl(d, TB._rv(d))))["fit"]
    assert r["state"] == "hold" and r["clears_when"]


def test_a_group_step_that_raised_does_not_blame_the_fit_row():
    hold = {"check": "fit_check_failed", "reason": "the portfolio-fit check couldn't run",
            "clears_when": "the page reloads"}
    rl = _with_decision(_buy_rl(), holds=[hold], hold=hold, offer_size=False, group_decision=None)
    rows = _rows(_build(rl))
    assert rows["fit"]["state"] == "pass"
    assert rows["group"]["state"] == "unread"
    assert rows["group"]["reading"] == "the group check didn't complete"


def test_entry_rr_row_states():
    rl = _buy_rl()
    r = _rows(_build(rl))["rr"]
    assert r["state"] == "pass" and f"{RR_ENTRY_MIN:g}:1" in r["reading"]
    assert _rows(_build(_with_decision(rl, rr_in_lane=True)))["rr"]["state"] == "lane"
    assert _rows(_build(_with_decision(rl, rr_in_lane=False)))["rr"]["state"] == "pass"
    nokey = {k: v for k, v in rl["decision"].items() if k != "rr_in_lane"}
    assert _rows(_build({**rl, "decision": nokey}))["rr"]["state"] == "not_run"
    for chk in (erh.CHECK_RR, erh.CHECK_RR_UNREAD, erh.CHECK_RR_FAILED):
        h = {"check": chk, "reason": "x", "clears_when": "y"}
        assert _rows(_build(_with_decision(rl, holds=[h])))["rr"]["state"] == "hold"


# ── the group row ──
def _gd_clear():
    r, _ = _firm_read()
    d = gcs.decide_for(r, "XYZ", {"df": _free_df()})
    assert d["decision"] == group_cap.CLEAR
    return d


def _gd_hold():
    r, _ = _firm_read()
    d = gcs.decide_for(r, "XYZ", {"df": _linked_df()})
    assert d["decision"] != group_cap.CLEAR
    return d


def _gd_unread():
    d = gcs.decide_for(_UNREAD, "XYZ", {"df": None})
    assert d["decision"] != group_cap.CLEAR
    return d


def _with_group(g):
    return _with_decision(_buy_rl(), group_decision=g)


def test_group_row_present_clear_is_a_pass():
    row = _rows(_build(_with_group(_gd_clear())))["group"]
    assert row["state"] == "pass"


def test_group_row_clear_with_linked_holdings_states_pairs_and_weight():
    g = {"decision": group_cap.CLEAR, "ticker": T, "group": ["AAA", "BBB", T], "lo": 20.0, "hi": 20.0,
         "room": 15.0, "linked_to": [("AAA", 0.81), ("BBB", 0.7)], "unmeasured": [], "reason": None,
         "clears_when": None}
    row = _rows(_build(_with_group(g)))["group"]
    assert row["state"] == "pass" and "AAA (0.81)" in row["reading"]
    assert f"{GROUP_CEILING:g}%" in row["reading"]


def test_group_row_clear_with_unmeasured_holdings_never_says_no_holding_moves():
    g = {"decision": group_cap.CLEAR, "ticker": T, "group": [], "lo": None, "hi": 30.0, "room": 5.0,
         "linked_to": [], "unmeasured": ["ZZZ"], "reason": None, "clears_when": None}
    text = _rows(_build(_with_group(g)))["group"]["reading"]
    assert "ZZZ" in text and not text.startswith("No holding moves")


def test_group_row_present_hold_reads_the_clause_and_holds():
    g = _gd_hold()
    row = _rows(_build(_with_group(g)))["group"]
    assert row["state"] == "hold" and row["reading"] == gcs.clause(g)
    assert _rows(_build(_with_group(_gd_unread())))["group"]["state"] == "hold"


def test_group_row_present_none_is_unread():
    row = _rows(_build(_with_group(None)))["group"]
    assert row["state"] == "unread" and row["reading"] == "the group check didn't complete"


def test_group_row_absent_with_an_earlier_hold_is_unread_never_a_pass_or_a_hold():
    # GroupCapUnnamedBehindHold: `note_group` stamps `group_decision` behind a hold on every page that
    # wires the read, so an absent key means the step did not run for this decision
    rl = _hold_rl(tone=TB.BEAR)
    assert "group_decision" not in rl["decision"]
    out = _build(rl)
    row = _rows(out)["group"]
    assert row["state"] == "unread"
    assert row["reading"] == "the group check didn't run behind today's hold"
    assert row["clears_when"] is None
    assert [r["key"] for r in out["checks"]["rows"] if r["state"] == "hold"] == ["tone"]


def test_the_group_would_be_argument_is_retired():
    import inspect
    assert "group_would_be" not in inspect.signature(rr.build_core).parameters
    assert not hasattr(rr, "NOT_COMPUTED")


def test_group_row_for_a_held_name_is_not_run(monkeypatch):
    rl = next(rl for by, rl in _by_cases(monkeypatch) if by == "add_call")
    row = _rows(_build(rl))["group"]
    assert row["state"] == "not_run"
    assert row["reading"] == f"not run: {T} is held; its add is Grow Today's call"


def test_the_checks_group_text_and_the_book_group_text_are_equal(monkeypatch):
    cases = [_with_group(g) for g in (_gd_clear(), _gd_hold(), None)]
    cases.append(_buy_rl())
    hold_rl = _hold_rl(tone=TB.BEAR)
    cases += [hold_rl] + [_with_decision(hold_rl, group_decision=g)
                          for g in (_gd_clear(), _gd_hold(), None)]
    cases += [rl for _by, rl in _by_cases(monkeypatch)]
    for rl in cases:
        out = _build(rl)
        assert _book_row(out, "group")["text"] == _rows(out)["group"]["reading"]


def test_size_row_states(monkeypatch):
    rows = {by: _rows(_build(rl))["size"] for by, rl in _by_cases(monkeypatch)
            if not rl["decision"].get("held")}
    assert rows["buy"]["state"] == "pass"
    assert rows["size"]["state"] == "hold"                  # amber "Not a buy today"
    assert rows["entry_hold"]["state"] == "not_reached"
    assert rows["not_a_buy"]["state"] == "not_run"


# ═══════════════ §4 what would change the call ═══════════════════════════════════════════
def test_change_not_held_text_is_the_buy_line_for_every_not_held_verdict():
    for label in ("Strong Buy", "Buy", "Hold", "Sell", "Strong Sell"):
        d = TB._decide(bundle=TB._bundle(label))
        out = rr.build_core(_rl(d, TB._rv(d)), **_kw(bundle=TB._bundle(label, total=58.0)))
        want = vdist.buy_line(vdist.buy_boundary({"total": 58.0}, "equity"), T)
        assert out["change"]["state"] == "ok" and out["change"]["lines"] == [want], label


def test_change_has_no_strong_buy_line_pillar_line_or_same_call_sentence():
    d = TB._decide(bundle=TB._bundle("Strong Buy"))
    out = rr.build_core(_rl(d, TB._rv(d)), **_kw(bundle=TB._bundle("Strong Buy", total=80.0)))
    text = " ".join(_walk_strings(out["change"]))
    assert "Strong Buy" not in text and "Technical" not in text and "same call" not in text
    assert len(out["change"]["lines"]) == 1


def test_change_fund_reads_etf_total():
    d = TB._decide(bundle=TB._etf_bundle("Hold"))
    bundle = {**TB._etf_bundle("Hold"), "total": 99.0, "etf_total": 40.0}
    out = rr.build_core(_rl(d, TB._rv(d)), **_kw(bundle=bundle))
    assert out["change"]["lines"] == [vdist.buy_line(vdist.buy_boundary(bundle, "etf"), T)]


def test_change_not_applicable_states_carry_the_reason(monkeypatch):
    want = {"withheld": "the verdict is withheld", "crash": "the buy check couldn't run",
            "holdings_unknown": "your holdings couldn't be read",
            "unpriced": f"your {T} holding couldn't be priced"}
    seen = set()
    for by, rl in _by_cases(monkeypatch):
        if by in want:
            seen.add(by)
            ch = _build(rl)["change"]
            assert ch["state"] == "not_applicable" and ch["why"] == want[by], by
    assert seen == set(want)


def test_change_clears_when_only_when_the_banner_lacks_it():
    rl = _hold_rl(tone=TB.BEAR)
    banner = f"{rl['view']['title']} {rl['view']['body']}"
    assert ("Clears when" in banner) == (_build(rl)["change"]["clears_when"] is None)
    bare_view = {**rl["view"], "title": "Held.", "body": "No size is offered today."}
    got = _build({**rl, "view": bare_view})["change"]["clears_when"]
    assert got == rl["decision"]["hold"]["clears_when"] and got
    assert _build(_buy_rl())["change"]["clears_when"] is None


@pytest.mark.parametrize("by,why", [("entry_crashed", "the entry check couldn't run"),
                                    ("no_decision", "the buy check gave no reading")])
def test_change_is_not_applicable_when_the_check_gave_no_decision(monkeypatch, by, why):
    rl = next(rl for b, rl in _by_cases(monkeypatch) if b == by)
    ch = _build(rl)["change"]
    assert ch["state"] == "not_applicable" and ch["why"] == why


def test_a_budget_from_another_day_never_prints_left_today(monkeypatch):
    from stock_analyzer import buy_decision
    yesterday = {**BUDGET, "day": "2026-12-18"}
    absent = {k: v for k, v in BUDGET.items() if k != "day"}
    for cache in (yesterday, absent):
        for rl in (_hold_rl(tone=TB.BEAR), _buy_rl()):
            rl["book"] = TB._book(budget=cache)
            out = _build(rl)
            assert "left today" not in " ".join(_walk_strings(out))
            assert _book_row(out, "budget")["state"] == "unread"
            assert _book_row(out, "budget")["text"] == buy_decision._BUDGET_NOT_BUILT
            assert _rows(out)["budget"]["reading"] in (
                "An earlier check holds the name.", "Today's new-position budget leaves room.")
        # leverage keeps its dated figure
        rl = _hold_rl(tone=TB.BEAR)
        rl["book"] = TB._book(budget=cache)
        assert "1.80×" in _book_row(_build(rl), "leverage")["text"]
    rl = _hold_rl(tone=TB.BEAR)
    rl["book"] = TB._book(budget={**BUDGET})
    out = _build(rl)
    assert "$1,234 left today" in _book_row(out, "budget")["text"]
    assert _book_row(out, "budget")["money"] is True
    # no dollar figure in any check row, in any decision: the book row is its one place
    for by, rl2 in _by_cases(monkeypatch):
        rl2["book"] = TB._book(budget={**BUDGET})
        assert not any("$" in (r["reading"] or "") for r in _build(rl2)["checks"]["rows"]
                       if r["key"] == "budget"), by


def test_change_held_lines_and_source_from_the_home_row():
    rl = _held_rl()
    for window in (True, False, None):
        ch = _build(rl, home_row=dict(HOME_ROW), home_built_at=HOME_AT,
                    in_earnings_window=window)["change"]
        want = vdist.held_lines(vdist.held_boundaries(70.0, in_earnings_window=window), T)
        assert ch["state"] == "ok" and ch["lines"] == want and ch["clears_when"] is None
        assert ch["source"] == "Score 70.0 from 🏠 Home (built 10:42 AM ET)"


def test_change_held_exit_line_only_when_the_window_is_true():
    # in_earnings_window is passed straight through: True is Act Today's own full-exit condition
    # (in the window and not the MAYBE report state); False / None give no exit line, and there is
    # no conditional "if the report falls in the window" sentence either.
    rl = _held_rl()
    for window, n in ((True, 3), (False, 2), (None, 2)):
        ch = _build(rl, home_row=dict(HOME_ROW), in_earnings_window=window)["change"]
        assert len(ch["lines"]) == n, window
        text = " ".join(ch["lines"])
        assert ("full exit" in text or "full-exit" in text) == (window is True), window
        assert "If " not in text and "falls in the earnings window" not in text, window
    # a non-bool is never a True
    for bad in ("yes", 1, [True]):
        ch = _build(rl, home_row=dict(HOME_ROW), in_earnings_window=bad)["change"]
        assert len(ch["lines"]) == 2, bad


def test_change_held_without_a_readable_home_score_is_unavailable():
    rl = _held_rl()
    why = f"🏠 Home's score for {T} couldn't be read, so no distance is shown"
    for hr in (None, {}, {"Score": None}, {"Score": float("nan")}, {"Score": "x"}, "x"):
        ch = _build(rl, home_row=hr)["change"]
        assert ch["state"] == "unavailable" and ch["why"] == why, hr


def test_change_held_never_uses_a_buy_line_for_a_held_name():
    ch = _build(_held_rl(), home_row=dict(HOME_ROW), in_earnings_window=True)["change"]
    assert "Buy line" not in " ".join(ch["lines"])


# ═══════════════ §5 risk ═══════════════════════════════════════════════════════════════
def test_risk_buy_today_is_the_stop_line_only_with_no_size_figure():
    risk = _build(_buy_rl())["risk"]
    assert risk["state"] == "ok"
    assert risk["line"] == "The stop the app would use: $95.00, 5.0% below the price."
    assert risk["stop"] == 95.0 and risk["pct_below"] == pytest.approx(5.0)
    assert risk["next"] == f"▶ Analyze {T} for the share count and the dollar loss at the stop."
    assert risk["line"].count("$") == 1
    for bad in ("share", "% of", "loss", "×"):
        assert bad not in risk["line"]
    assert "shares" not in risk and "loss" not in risk


@pytest.mark.parametrize("stop", [None, float("nan"), 0, -1.0, 100.0, 105.0, "x"])
def test_risk_buy_with_an_unreadable_stop_is_unavailable(stop):
    risk = rr.build_core(_buy_rl(), **_kw(bundle=TB._bundle(total=70.0, stop=stop)))["risk"]
    assert risk["state"] == "unavailable" and risk["why"] == "the stop couldn't be read"


def test_risk_held_is_shares_times_price_minus_stop_from_the_same_home_row():
    risk = _build(_held_rl(), home_row=dict(HOME_ROW))["risk"]
    assert risk["state"] == "ok" and risk["shares"] == 10.0 and risk["loss"] == 100.0
    assert risk["line"] == "Dollar loss at your held stop: 10 shares × $10.00 = $100"
    row = {**HOME_ROW, "Shares": 2.5, "Price": 123.45, "Stop": 100.0}
    line = _build(_held_rl(), home_row=row)["risk"]["line"]
    assert line == "Dollar loss at your held stop: 2.5 shares × $23.45 = $59"


def test_risk_held_loss_uses_the_exact_share_count_not_the_truncated_one():
    # port_df "Shares" is int-truncated (the Today's-P&L baseline); "Shares Exact" is the holding
    row = {**HOME_ROW, "Shares": 2, "Shares Exact": 2.95}
    risk = _build(_held_rl(), home_row=row)["risk"]
    assert risk["shares"] == 2.95 and risk["loss"] == pytest.approx(29.5)
    assert risk["line"] == "Dollar loss at your held stop: 2.95 shares × $10.00 = $30"
    row = {**HOME_ROW, "Shares": 0, "Shares Exact": 0.4}
    risk = _build(_held_rl(), home_row=row)["risk"]
    assert risk["state"] == "ok" and risk["loss"] == pytest.approx(4.0)
    assert risk["line"] == "Dollar loss at your held stop: 0.4 shares × $10.00 = $4"
    # no "Shares Exact" (a legacy row): the whole-share column; a bad exact count falls back to it
    assert _build(_held_rl(), home_row=dict(HOME_ROW))["risk"]["shares"] == 10.0
    row = {**HOME_ROW, "Shares Exact": float("nan")}
    assert _build(_held_rl(), home_row=row)["risk"]["shares"] == 10.0
    row = {**HOME_ROW, "Shares Exact": 1200.5, "Shares": 1200}
    assert "1,200.5 shares" in _build(_held_rl(), home_row=row)["risk"]["line"]
    # an exact count of zero is unreadable, never a fall-through to a stale whole-share figure
    row = {**HOME_ROW, "Shares Exact": 0.0}
    assert _build(_held_rl(), home_row=row)["risk"]["state"] == "not_applicable"


def test_home_built_at_full_iso_datetime_shows_the_day_only_when_it_is_not_today():
    from datetime import date
    assert rr._stamp("2026-12-21T10:42:05", date(2026, 12, 21)) == "10:42 AM ET"
    assert rr._stamp("2026-12-18T15:40:05", date(2026, 12, 21)) == "Fri Dec 18 3:40 PM ET"
    rl = _buy_rl()
    out = _build(rl, home_built_at="2026-12-18T15:40:05")
    assert "Fri Dec 18 3:40 PM ET" in _book_row(out, "sector")["text"]
    out = _build(rl, home_built_at="2026-12-21T10:42:05")
    assert "built 10:42 AM ET" in _book_row(out, "sector")["text"]


def test_risk_held_gives_no_figure_on_a_breached_missing_zero_or_unreadable_input():
    held = _held_rl()
    cases = [
        ("breached", _held_rl(stop_breached=True), dict(HOME_ROW)),
        ("no row", held, None),
        ("no stop", held, {k: v for k, v in HOME_ROW.items() if k != "Stop"}),
        ("zero stop", held, {**HOME_ROW, "Stop": 0.0}),
        ("negative stop", held, {**HOME_ROW, "Stop": -3.0}),
        ("nan stop", held, {**HOME_ROW, "Stop": float("nan")}),
        ("nan gap", held, {**HOME_ROW, "Gap to Stop (%)": float("nan")}),
        ("no shares", held, {**HOME_ROW, "Shares": None}),
        ("zero shares", held, {**HOME_ROW, "Shares": 0}),
        ("nan shares", held, {**HOME_ROW, "Shares": float("nan")}),
        ("no price", held, {**HOME_ROW, "Price": None}),
    ]
    for name, rl, row in cases:
        risk = _build(rl, home_row=row)["risk"]
        assert risk["state"] == "not_applicable" and risk["why"], name
        assert "line" not in risk and "loss" not in risk, name


def test_risk_no_decision_and_held_back_states_are_not_applicable_with_their_own_text(monkeypatch):
    seen = set()
    for by, rl in _by_cases(monkeypatch):
        if by in rr._NO_DECISION_BYS:
            seen.add(by)
            r = _build(rl, home_row=dict(HOME_ROW))["risk"]
            assert r["state"] == "not_applicable", by
            assert r["why"] == "no decision, so no size and no dollar figure", by
    assert seen == set(rr._NO_DECISION_BYS)
    by_rl = {by: rl for by, rl in _by_cases(monkeypatch)}
    assert _build(by_rl["not_a_buy"])["risk"]["state"] == "not_applicable"
    assert _build(by_rl["entry_hold"])["risk"]["state"] == "not_applicable"
    assert _build(by_rl["size"])["risk"]["state"] == "not_applicable"


# ═══════════════ §6 book ═══════════════════════════════════════════════════════════════
def test_book_rows_sector_beta_leverage_budget_group():
    rl = _buy_rl()
    rl["book"] = TB._book(budget=BUDGET)
    rl["decision"] = {**rl["decision"], "sctx": TB._sctx(weight=22.46)}
    out = _build(rl, home_built_at=HOME_AT)
    assert [r["key"] for r in out["book"]["rows"]] == ["sector", "beta", "leverage", "budget", "group"]
    assert "22.5%" in _book_row(out, "sector")["text"]
    assert "(🏠 Home, built 10:42 AM ET)" in _book_row(out, "sector")["text"]
    assert "1.80×" in _book_row(out, "leverage")["text"]
    assert "$1,234 left today" in _book_row(out, "budget")["text"]


def test_money_flags_on_the_held_loss_the_not_held_stop_and_every_book_row(monkeypatch):
    # the renderer masks only money-flagged text: the owner's dollar loss and budget are money,
    # a market stop price and the book's ratios are not
    assert _build(_held_rl(), home_row=dict(HOME_ROW))["risk"]["money"] is True
    assert _build(_buy_rl())["risk"]["money"] is False
    rl = _buy_rl()
    rl["book"] = TB._book(budget=BUDGET)
    rows = {r["key"]: r for r in _build(rl, home_built_at=HOME_AT)["book"]["rows"]}
    assert {k: r["money"] for k, r in rows.items()} == {
        "sector": False, "beta": False, "leverage": False, "budget": True, "group": False}
    assert rows["budget"]["state"] == "ok" and "$" in rows["budget"]["text"]
    for by, rl2 in _by_cases(monkeypatch):                  # every row carries the flag, whatever its state
        for row in _build(rl2, home_row=dict(HOME_ROW))["book"]["rows"]:
            assert isinstance(row["money"], bool), (by, row["key"])
            assert row["money"] is (row["key"] == "budget"), (by, row["key"])
        risk = _build(rl2, home_row=dict(HOME_ROW))["risk"]
        if risk["state"] == "ok":                           # an ok risk text with a dollar figure is flagged
            assert isinstance(risk["money"], bool), by
            assert risk["money"] is ("Dollar loss" in risk["line"]), by


def test_book_unreadable_figures_say_so_never_a_number():
    rl = _buy_rl()
    rl["book"] = TB._book(beta_fit=None, budget=None)
    out = _build(rl)
    assert "couldn't be read" in _book_row(out, "beta")["text"]
    assert _book_row(out, "leverage")["state"] != "ok"
    assert _book_row(out, "budget")["state"] != "ok"


def test_book_each_number_carries_its_own_stamp_and_a_stale_day_is_named():
    rl = _buy_rl()
    rl["book"] = TB._book(budget={**BUDGET, "computed_at": "2026-12-18T15:40:00-05:00"})
    out = _build(rl, home_built_at="2026-12-21T09:31:00-05:00")
    assert "Fri Dec 18 3:40 PM ET" in _book_row(out, "budget")["text"]
    assert "9:31 AM ET" in _book_row(out, "sector")["text"]


# ═══════════════ §7 the Next step ═════════════════════════════════════════════════════
def test_next_step_is_total_over_view_by_with_a_known_button(monkeypatch):
    seen = set()
    for by, rl in _by_cases(monkeypatch):
        seen.add(by)
        ns = _build(rl)["next_step"]
        assert ns["state"] == "ok" and isinstance(ns["text"], str) and ns["text"], by
        assert ns["button"] in (None, "watchlist", "analyze"), by
    assert seen == set(bd.VIEW_BY)


def test_next_step_no_decision_states_and_holdings(monkeypatch):
    for by, rl in _by_cases(monkeypatch):
        ns = _build(rl)["next_step"]
        if by in ("crash", "entry_crashed", "withheld", "no_decision"):
            assert ns["text"] == RELOAD and ns["button"] is None, by
        if by == "holdings_unknown":
            assert ns["text"] == "No step until 🏠 Home reads your holdings: reload Home."
        if by == "unpriced":
            assert ns["text"] == f"No step until 🏠 Home can price your {T} holding: reload Home."


def test_next_step_stale_refreshes_only_when_the_relay_says_so(monkeypatch):
    rl = next(rl for by, rl in _by_cases(monkeypatch) if by == "stale")
    assert _build(rl)["next_step"]["text"] == "Refresh from 🏠 Home."
    rl["vi"] = {**rl["vi"], "refresh": False}
    assert _build(rl)["next_step"]["text"] == RELOAD


def test_next_step_held_states_say_where_the_call_lives_and_offer_no_button(monkeypatch):
    for by, rl in _by_cases(monkeypatch):
        ns = _build(rl)["next_step"]
        if by == "act_sell":
            assert ns["text"] == f"Act Today on 🏠 Home has {T}'s sell." and ns["button"] is None
        if by == "reduce":
            assert ns["text"] == f"Act Today on 🏠 Home has {T}'s Reduce/Exit call."
        if by == "stop_breached":
            assert ns["text"] == (f"{T}'s held stop is breached: exit per Act Today's stop rule "
                                  "on 🏠 Home.")
        if by in ("trend", "budget", "add_call"):
            assert ns["text"] == f"{T}'s add is Grow Today's call on 🏠 Home." and ns["button"] is None
        if by == "session" and rl["decision"]["held"]:
            assert ns["text"] == rl["view"]["title"] and ns["button"] is None


def test_no_step_text_says_exit_call():
    # a reduce covers trims and watch-the-close stops: the step uses the view's own "Reduce/Exit"
    assert "exit call" not in _MODULE.read_text(encoding="utf-8")
    for _by, rl in _by_cases(pytest.MonkeyPatch()):
        assert "exit call" not in _build(rl)["next_step"]["text"]


def test_next_step_buy_is_the_analyze_step():
    ns = _build(_buy_rl())["next_step"]
    assert ns == {"state": "ok", "why": None,
                  "text": f"▶ Analyze {T} for the share count and the dollar loss at the stop.",
                  "button": "analyze"}


def test_next_step_hold_gets_the_watchlist_step_and_sell_does_not():
    hd = TB._decide(bundle=TB._bundle("Hold"))
    ns = _build(_rl(hd, TB._rv(hd)))["next_step"]
    assert ns["button"] == "watchlist" and ns["text"].startswith(f"Add {T} to your 📋 Watchlist.")
    for label in ("Sell", "Strong Sell"):
        sd = TB._decide(bundle=TB._bundle(label))
        ns = _build(_rl(sd, TB._rv(sd)))["next_step"]
        assert ns["text"] == f"No step: the app doesn't buy on a {label}." and ns["button"] is None


def test_next_step_watchlist_sentence_states_the_scan_and_the_constant_bar():
    rl = _hold_rl(tone=TB.BEAR)
    ns = _build(rl)["next_step"]
    assert ns["button"] == "watchlist"
    assert "The 9:45 AM ET scan checks every Watchlist name" in ns["text"]
    assert f"reward : risk of at least {RR_ENTRY_MIN:g}:1" in ns["text"]
    clears = rl["decision"]["hold"]["clears_when"]
    assert ns["text"].endswith(f"Today's hold clears when: {clears.rstrip('.')}.") or \
        ns["text"].endswith(f"Today's hold clears when: {clears}")


def test_next_step_a_known_watchlist_member_opens_with_membership_and_has_no_button():
    rl = _hold_rl(tone=TB.BEAR)
    ns = _build(rl, watchlist_members=frozenset({T}))["next_step"]
    assert ns["text"].startswith(f"{T} is on your 📋 Watchlist.") and ns["button"] is None
    assert "Add " not in ns["text"]
    # an unread membership (None) or any non-frozenset is NOT a known-good read: the add is offered
    for bad in (None, {T}, [T], "x", set()):
        assert _build(rl, watchlist_members=bad)["next_step"]["button"] == "watchlist", bad
    assert _build(rl, watchlist_members=frozenset({"OTHER"}))["next_step"]["button"] == "watchlist"


_AFTER_SCAN = (f"Added now, {T} gets no size anywhere today if it reads Ready to Enter: "
               "📋 Watchlist names are sized from the 9:45 AM ET scan.")


@pytest.mark.parametrize("when,present", [
    (datetime.datetime(2026, 12, 28, 10, 0, tzinfo=ET), True),       # Monday, in session after 9:45
    (datetime.datetime(2026, 12, 28, 9, 45, tzinfo=ET), True),       # exactly at the slot
    (datetime.datetime(2026, 12, 28, 9, 40, tzinfo=ET), False),      # in session, before the scan
    (datetime.datetime(2026, 12, 28, 8, 0, tzinfo=ET), False),       # before the open
    (datetime.datetime(2026, 12, 28, 17, 0, tzinfo=ET), False),      # after the close
    (datetime.datetime(2026, 12, 26, 10, 0, tzinfo=ET), False),      # Saturday
    (datetime.datetime(2026, 12, 27, 10, 0, tzinfo=ET), False),      # Sunday
    (datetime.datetime(2026, 12, 25, 10, 0, tzinfo=ET), False),      # Christmas, a Friday
    (datetime.datetime(2027, 3, 15, 10, 0, tzinfo=ET), True),        # first Monday after DST starts
    (datetime.datetime(2027, 3, 14, 10, 0, tzinfo=ET), False),       # DST-change Sunday
    (datetime.datetime(2027, 3, 26, 10, 0, tzinfo=ET), False),       # Good Friday
    (datetime.datetime(2026, 11, 2, 10, 0, tzinfo=ET), True),        # first Monday after DST ends
    (datetime.datetime(2026, 11, 1, 10, 0, tzinfo=ET), False),       # DST-ends Sunday
    (datetime.datetime(2026, 12, 28, 10, 0), False),                 # a naive clock proves nothing
])
def test_in_session_clause_only_during_the_session_after_the_scan(when, present):
    rl = _hold_rl(tone=TB.BEAR)
    text = rr.build_core(rl, **_kw(now_et=when))["next_step"]["text"]
    assert (_AFTER_SCAN in text) is present, when


def test_in_session_clause_is_absent_for_a_member_and_never_on_other_steps():
    now = datetime.datetime(2026, 12, 28, 10, 0, tzinfo=ET)
    member = rr.build_core(_hold_rl(tone=TB.BEAR),
                           **_kw(now_et=now, watchlist_members=frozenset({T})))["next_step"]
    assert _AFTER_SCAN not in member["text"]
    buy = rr.build_core(_buy_rl(), **_kw(now_et=now))["next_step"]
    assert _AFTER_SCAN not in buy["text"]


def test_next_step_size_amber_is_the_watchlist_step_grey_is_the_size_line(monkeypatch):
    d = TB._decide()
    _stub_gate(monkeypatch, "Not a buy today", "amber", "Not a buy today — no room")
    amber = _rl(d, TB._rv(d))
    _stub_gate(monkeypatch, "No decision", "grey", "No decision — the size couldn't be checked")
    grey = _rl(d, TB._rv(d))
    a = _build(amber)["next_step"]
    assert a["button"] == "watchlist" and a["text"].startswith(f"Add {T} to your 📋 Watchlist.")
    g = _build(grey)["next_step"]
    assert g["button"] is None and g["text"].startswith("No step until the size check can run.")


def test_next_step_entry_hold_carries_the_binding_clears_when():
    rl = _hold_rl(trend=TB.HOLD_S)
    ns = _build(rl)["next_step"]
    assert ns["button"] == "watchlist"
    assert "Today's hold clears when:" in ns["text"]


# ── N3: funds never get the Watchlist step ──
def test_a_fund_never_gets_the_watchlist_step_or_button():
    base = "No Watchlist step: the 📋 Watchlist doesn't decide funds yet."
    d = TB._decide(bundle=TB._etf_bundle("Hold"))
    rl, b = _rl(d, TB._rv(d)), TB._etf_bundle("Hold")
    for fl in (frozenset({T}), frozenset({"QQQ"}), None, {T}):
        ns = rr.build_core(rl, **_kw(bundle=b, etf_fund_list=fl))["next_step"]
        assert ns["text"].startswith(base) and ns["button"] is None, fl
    assert "Grow Today's fund list" in rr.build_core(
        rl, **_kw(bundle=b, etf_fund_list=frozenset({T})))["next_step"]["text"]
    assert rr.build_core(rl, **_kw(bundle=b, etf_fund_list=None))["next_step"]["text"] == base
    # a fund held by an entry check gets the same text; a Watchlist membership is irrelevant
    bear = TB._decide(bundle=TB._etf_bundle("Buy"), run=TB._run(tone=TB.BEAR))
    ns = rr.build_core(_rl(bear, TB._rv(bear, tone_state=TB.BEAR), run=TB._run(tone=TB.BEAR)),
                       **_kw(bundle=TB._etf_bundle("Buy"), watchlist_members=frozenset({T})))["next_step"]
    assert ns["button"] is None and "is on your 📋 Watchlist" not in ns["text"]


def test_a_fund_buy_today_still_gets_the_analyze_step():
    d = TB._decide(bundle=TB._etf_bundle("Buy"))
    ns = rr.build_core(_rl(d, TB._rv(d)), **_kw(bundle=TB._etf_bundle("Buy")))["next_step"]
    assert ns["button"] == "analyze" and ns["text"].startswith("▶ Analyze")


# ── N4: the not-held session step ──
SAT = datetime.datetime(2026, 12, 26, 10, 0, tzinfo=ET)
MON_PRE = datetime.datetime(2026, 12, 28, 8, 0, tzinfo=ET)
MON_CLOSE = datetime.datetime(2026, 12, 28, 17, 0, tzinfo=ET)


def _session_rl(monkeypatch, badge="Before the open"):
    d = TB._decide()
    _stub_gate(monkeypatch, badge, "grey", f"{badge} — No buy is sized yet.")
    return _rl(d, TB._rv(d))


def test_session_candidate_gets_the_session_line_only(monkeypatch):
    rl = _session_rl(monkeypatch)
    ns = rr.build_core(rl, **_kw(now_et=SAT, candidate_tickers=frozenset({T}),
                                 watchlist_members=frozenset({T})))["next_step"]
    assert ns["text"] == rl["view"]["title"] and ns["button"] is None


def test_session_watchlist_member_gets_the_scan_sentence_with_the_next_session(monkeypatch):
    rl = _session_rl(monkeypatch)
    ns = rr.build_core(rl, **_kw(now_et=SAT, watchlist_members=frozenset({T})))["next_step"]
    assert ns["button"] is None
    assert ns["text"] == f"{T} is on your 📋 Watchlist; the Mon Dec 28 9:45 AM ET scan checks it."
    pre = rr.build_core(rl, **_kw(now_et=MON_PRE, watchlist_members=frozenset({T})))["next_step"]
    assert pre["text"] == f"{T} is on your 📋 Watchlist; today's 9:45 AM ET scan checks it."
    post = rr.build_core(rl, **_kw(now_et=MON_CLOSE, watchlist_members=frozenset({T})))["next_step"]
    assert post["text"] == f"{T} is on your 📋 Watchlist; the Tue Dec 29 9:45 AM ET scan checks it."


def test_session_otherwise_offers_the_watchlist_add_before_the_next_scan(monkeypatch):
    rl = _session_rl(monkeypatch)
    ns = rr.build_core(rl, **_kw(now_et=SAT))["next_step"]
    assert ns["button"] == "watchlist"
    assert f"Add {T} to your 📋 Watchlist before the 9:45 AM ET scan on Mon Dec 28." in ns["text"]
    assert _AFTER_SCAN not in ns["text"]
    pre = rr.build_core(rl, **_kw(now_et=MON_PRE))["next_step"]
    assert f"Add {T} to your 📋 Watchlist before today's 9:45 AM ET scan." in pre["text"]
    assert rr.build_core(rl, **_kw(now_et=SAT, watchlist_members=None))["next_step"]["button"] \
        == "watchlist"


def test_session_unknown_clock_or_no_decision_badge_is_the_reload_step(monkeypatch):
    rl = _session_rl(monkeypatch)
    for now in (datetime.datetime(2026, 12, 26, 10, 0), None, "x"):
        ns = rr.build_core(rl, **_kw(now_et=now))["next_step"]
        assert ns["text"] == RELOAD and ns["button"] is None
    # a session view whose badge is "No decision" is the reload step too
    nd = _session_rl(monkeypatch)
    nd["view"] = {**nd["view"], "badge": "No decision"}
    assert rr.build_core(nd, **_kw(now_et=SAT))["next_step"]["text"] == RELOAD


def test_session_fund_gets_the_line_and_the_fund_text(monkeypatch):
    d = TB._decide(bundle=TB._etf_bundle("Buy"))
    _stub_gate(monkeypatch, "Market closed", "grey", "Market closed — no buy is sized today.")
    rl = _rl(d, TB._rv(d))
    ns = rr.build_core(rl, **_kw(bundle=TB._etf_bundle("Buy"), now_et=SAT,
                                 etf_fund_list=frozenset({"QQQ"}),
                                 watchlist_members=frozenset({T})))["next_step"]
    assert ns["button"] is None
    assert ns["text"].startswith("Market closed — no buy is sized today. No Watchlist step:")


def test_the_slot_is_read_from_the_codes_own_constant(monkeypatch):
    from stock_analyzer import scan_freshness
    monkeypatch.setattr(scan_freshness, "_SCAN_SLOT_ET", datetime.time(10, 15))
    ns = _build(_hold_rl(tone=TB.BEAR), now_et=datetime.datetime(2026, 12, 28, 10, 10, tzinfo=ET)
                )["next_step"]
    assert "The 10:15 AM ET scan checks every Watchlist name" in ns["text"]
    late = _build(_hold_rl(tone=TB.BEAR), now_et=datetime.datetime(2026, 12, 28, 10, 20, tzinfo=ET)
                  )["next_step"]
    assert "sized from the 10:15 AM ET scan." in late["text"]


# ═══════════════ the AST rule, the phrase test, constants ═══════════════════════════════
def _tree():
    return ast.parse(_MODULE.read_text(encoding="utf-8"))


def test_the_module_never_calls_a_decision_function():
    names = set()
    for n in ast.walk(_tree()):
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Name):
                names.add(f.id)
            elif isinstance(f, ast.Attribute):
                names.add(f.attr)
    assert not (names & FORBIDDEN_CALLS), names & FORBIDDEN_CALLS


def test_the_module_is_pure_no_streamlit_clock_io_or_html():
    src = _MODULE.read_text(encoding="utf-8")
    for needle in ("import streamlit", "import requests", "open(", "datetime.now", "date.today",
                   "utcnow", "time.time", "session_state", "unsafe_allow_html", "<b>", "<span",
                   "<div", "safe_html", "environ"):
        assert needle not in src, needle


def test_the_module_has_no_threshold_literals():
    allowed = {0, 1, 2, 12, 100}
    for n in ast.walk(_tree()):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) \
                and not isinstance(n.value, bool):
            assert n.value in allowed, f"unexpected number literal {n.value!r}"


def test_the_module_source_never_writes_a_banned_phrase():
    for n in ast.walk(_tree()):
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            low = n.value.lower()
            assert not [p for p in BANNED if p in low], n.value


def _every_output(monkeypatch):
    outs = []
    for _by, rl in _by_cases(monkeypatch):
        outs.append(_build(rl, home_row=dict(HOME_ROW), home_built_at=HOME_AT,
                           watchlist_members=frozenset(), etf_fund_list=frozenset(),
                           candidate_tickers=frozenset()))
    for w in (True, False, None):
        outs.append(_build(_held_rl(), home_row=dict(HOME_ROW), in_earnings_window=w))
    for when in (SAT, MON_PRE, MON_CLOSE, datetime.datetime(2026, 12, 28, 10, 0, tzinfo=ET)):
        for rl in (_hold_rl(tone=TB.BEAR), _hold_rl(trend=TB.HOLD_S), _buy_rl()):
            for w in (None, _gd_clear(), _gd_hold()):
                outs.append(rr.build_core(_with_decision(rl, group_decision=w), **_kw(now_et=when)))
    for g in (_gd_clear(), _gd_hold(), _gd_unread(), None):
        outs.append(_build(_with_group(g), price_check=_pc(price_dispute_hold.AGREE)))
    for label in ("Hold", "Sell", "Strong Sell"):
        d = TB._decide(bundle=TB._bundle(label))
        outs.append(_build(_rl(d, TB._rv(d))))
    fd = TB._decide(bundle=TB._etf_bundle("Hold"))
    for fl in (None, frozenset({T}), frozenset()):
        outs.append(rr.build_core(_rl(fd, TB._rv(fd)),
                                  **_kw(bundle=TB._etf_bundle("Hold"), etf_fund_list=fl)))
    outs.append(_build({}))
    outs.append(_build(None))
    return outs


def test_golden_rule_phrase_test_over_every_string_every_state_can_emit(monkeypatch):
    n = 0
    for out in _every_output(monkeypatch):
        for s in _walk_strings(out):
            n += 1
            assert not [p for p in BANNED if p in s.lower()], s
    assert n > 500


def test_the_output_is_plain_text_no_html_no_markdown_bold(monkeypatch):
    for out in _every_output(monkeypatch):
        for k in SECTIONS:
            for s in _walk_strings(out[k]):
                assert "<" not in s and "**" not in s, s


def test_the_report_follows_the_constants_it_reads_at_call_time(monkeypatch):
    monkeypatch.setattr(vdist, "COMPOSITE_BUY", 90)
    d = TB._decide(bundle=TB._bundle("Hold"))
    out = rr.build_core(_rl(d, TB._rv(d)), **_kw(bundle=TB._bundle("Hold", total=70.0)))
    assert "(90)" in out["change"]["lines"][0]
    monkeypatch.setattr(rr, "RR_ENTRY_MIN", 3.0)
    assert "3:1" in _rows(_build(_buy_rl()))["rr"]["reading"]


def test_every_constant_the_report_states_is_the_constants_module_value():
    from stock_analyzer import constants as C
    for n in ("RR_ENTRY_MIN", "GROUP_CEILING", "CORR_HIGH_PAIRS_THRESHOLD"):
        assert getattr(rr, n) == getattr(C, n), n


# ═══════════════ never raises ═══════════════════════════════════════════════════════════
_GARBAGE = (None, "x", "", 3, -1.5, float("nan"), True, [], [1], (), {}, {"a": 1}, object(),
            frozenset(), {"decision": {}, "view": {}}, {"decision": 5, "view": "x", "book": 3})


def test_garbage_for_every_argument_still_returns_every_section_key():
    base = _kw()
    rl = _buy_rl()
    for name in ("ticker", "bundle", "now_et", "today", "price_check", "watchlist_members",
                 "etf_fund_list", "candidate_tickers", "home_row",
                 "home_built_at", "in_earnings_window"):
        for bad in _GARBAGE:
            out = rr.build_core(rl, **{**base, name: bad})
            assert set(out) == {"ticker", *SECTIONS}, (name, bad)
            for s in SECTIONS:
                assert out[s]["state"] in rr.SECTION_STATES, (name, bad, s)
    for bad in _GARBAGE:
        out = rr.build_core(bad, **base)
        assert set(out) == {"ticker", *SECTIONS}, bad
        for s in SECTIONS:
            assert out[s]["state"] in rr.SECTION_STATES


def test_garbage_inside_the_relay_still_returns_every_section(monkeypatch):
    for by, rl in _by_cases(monkeypatch):
        for key in ("decision", "inputs", "size", "vi", "view", "book", "run"):
            for bad in (None, "x", 3, [], {}):
                out = rr.build_core({**rl, key: bad}, **_kw(home_row=dict(HOME_ROW)))
                assert set(out) == {"ticker", *SECTIONS}, (by, key, bad)


@pytest.mark.parametrize("name", ["_header", "_decision", "_checks", "_change", "_risk", "_book",
                                  "_next_step"])
def test_a_section_that_raises_is_unavailable_logged_and_isolated(monkeypatch, caplog, name):
    def boom(c):
        raise RuntimeError("x")
    monkeypatch.setattr(rr, name, boom)
    with caplog.at_level(logging.WARNING, logger="stock_analyzer.research_report"):
        out = _build(_buy_rl())
    assert out[name.lstrip("_")] == {"state": "unavailable",
                                     "why": "this part of the report couldn't be built"}
    assert [r for r in caplog.records if r.exc_info]
    assert sum(1 for s in SECTIONS if out[s]["state"] == "unavailable") == 1


# ═══════════════ the gate file ═══════════════════════════════════════════════════════════
def test_research_report_is_a_gate_file():
    sys.path.insert(0, str(_ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/research_report.py" in p._GATE_FILES
    assert len(p._GATE_FILES) == 285   # 284 + app_value_readout.py (app-value test freeze); 283 + stop_dispute_repeat.py (DisputeGraceRepeats); 279 + decision_surfaces.py + decision_surface_baseline.tsv + test_decision_surfaces.py + _decision_surface_ast.py (decision-consistency Phase 1); 278 + broker_held.py (WatchlistHeldSetIgnoresBroker B1+B2); 277 + macro_protect_relay.py (Q8, MacroPageProtectStandingTrim); 276 + xcheck_history_write.py (ESDP O4 F10/Q2a); 275 + xcheck_read.py (XcheckRateLimitCachedClean); 274 + grow_page_hold.py (group 4 C3); 273 + stop_price_dispute.py (S2b, XcheckStraddleStop); 272 + grow_veto_kind.py (D1 C5 fix B1); 271 + email_held_list.py (D1 C5, FallingNameEnterNow); 269 + listing_age.py + young_listing.py (YoungListingPolicy C0); 268 + withheld_sell_check.py (S1, WithheldCompositeSellUnchecked); 267 + macro_trim_pace.py (S3, MacroTrimRepeatsAfterLog); 266 + own_chart_hold.py (D1 C1); 265 + email_day_call.py (HeldDayEmailBuyWords); 264 + grow_pick_card.py (GrowCardNotABuy); 263 + watchlist_card_call.py (EmailUnsizedReadyOpenNow); 262 + watchlist_lane_call.py (WatchlistLaneCall); 261 + fund_buy_bar.py (EtfBuyBarSplit C1); 260 + account_leverage.py (LeverageReadoutStaleCashMix); 258 + pick_order.py + group_restamp.py (PickZoneGuardEmailOnly / GroupReReadAfterTrade); 257 + report_chart.py (A8 C3); 256 + ask_room_links.py (C4g); 255 + research_report_html.py (A8 C2-2b)

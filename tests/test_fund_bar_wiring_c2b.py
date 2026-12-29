"""EtfBuyBarSplit C2b (the wiring; owner answers Q1-Q3 2026-12-28): the fund bar is in
`entry_eligibility.DEFAULT_CHECKS`, `buy_decision.decide` hands a not-held fund its `fund_ctx`,
`research_view` words a fund the bar rules out as grey "Not a buy" (or "No decision"), the 📄 report
has the two fund rows, and `app.py`'s `_buy_book_inputs` carries the fund registry.

* THROUGH `decide` + `research_view`: the matrix of the build spec §6 C2b (64.9 / 65.0 / 74.9 /
  75.0 on a bull day, 80 on a flat day listed / not listed, 80 on a bear / unread day, 70 on a bear
  day and under the trend hold, IVV with VOO held, an unread registry, a stale fund at 70).
* A STOCK is byte-identical: its entry run equals the same run with the two fund checks stripped.
* The caller impact: Grow Today's held-add check and the redeploy check name their checks, so the
  new DEFAULT_CHECKS members never reach them; the Watchlist reaches `entry_check` only for an
  equity-basis bundle, so a real fund is the withheld card there.
* The 📄 report rows, the Saturday session case, a real-shape `load_bundle` ETF bundle (the fund-size
  leg is read, not unread) and a fund whose quoteType came back missing (asset_type "stock", no
  fundamentals: the verdict is withheld, no sized Buy).
* Wiring (AST): `_buy_book_inputs` returns "etf_registry", `_cached_etf_registry` raises on a failed
  read (never cached), `decide` passes `fund_ctx` to `analysis_entry_decision`.

app.py is never imported by a test, so its wiring is pinned structurally.
"""
from __future__ import annotations

import ast
import datetime
import pathlib

import pytest

from stock_analyzer import buy_decision as bd
from stock_analyzer import bundle_loader
from stock_analyzer import entry_eligibility as ee
from stock_analyzer import etf_candidates as ec
from stock_analyzer import fund_buy_bar as fbb
from stock_analyzer import page_sizing
from stock_analyzer import pillar_availability as pa
from stock_analyzer import research_report as rr
from stock_analyzer import rr_readout
from stock_analyzer import watchlist_advisor as wa
from stock_analyzer import watchlist_lane as wl
from stock_analyzer.constants import (
    COMPOSITE_STRONG_BUY, ETF_AUM_THIN_FLOOR_USD, MARKET_TONE_BULL_PCT,
)
from tests import test_buy_decision as TB
from tests import test_bundle_loader_asset_type as TBL
from tests import test_research_report as TR
from tests import test_watchlist_lane_decide as D
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = _ROOT / "app.py"
_BD = _ROOT / "stock_analyzer" / "buy_decision.py"

_BAR = COMPOSITE_STRONG_BUY
_FLOOR = ETF_AUM_THIN_FLOOR_USD
_READ_AT = TB.NOW - datetime.timedelta(minutes=5)


def _ts(tone, pct, as_of=_READ_AT, available=True):
    return {"tone": tone, "sp500_pct": pct, "available": available, "source": "live",
            "as_of": as_of}


BULL = TB.BULL_FUND
FLAT = _ts("flat", 0.1)
BEAR = _ts("bear", -1.0)
UNREAD = TB.UNAVAIL

REGISTRY = {"state": "ok", "payload": {"Broad Market": ["SPY", "VOO", "IVV"], "Nasdaq": ["QQQ"]}}
LISTED_BUDGET = {"day": TB.TODAY.isoformat(), "grow_tickers": [TB.TICKER], "per_ticker": {}}


def _fund(total, label="Buy", aum=None, **kw):
    b = TB._etf_bundle(label, total=total, aum=aum)
    b.update(kw)
    return b


def _book(**over):
    return TB._book(**{"etf_registry": REGISTRY, **over})


def _decide(total=80.0, tone=BULL, label="Buy", bundle=None, book=None, ticker=TB.TICKER,
            trend=TB.CLEAR_S, **bkw):
    b = bundle if bundle is not None else _fund(total, label, **bkw)
    return TB._decide(bundle=b, book=_book() if book is None else book,
                      run=TB._run(tone=tone, trend=trend), ticker=ticker)


def _view(d, tone=BULL, **kw):
    return TB._rv(d, tone_state=tone, **kw)


def _checks(d):
    return [h["check"] for h in d["holds"]]


# ═══════════════ the matrix: through `decide` and `research_view` ═══════════════
def test_64_9_is_a_hold_label_and_no_check_runs():
    d = _decide(64.9, label="Hold")
    v = _view(d)
    assert d["basis"] == "etf" and d["label"] == "Hold"
    assert d["offer_size"] is False and d["entry_checked"] is False and d["holds"] == []
    assert v["badge"] == "Not a buy" and v["by"] == "not_a_buy"


@pytest.mark.parametrize("total", [65.0, 74.9])
def test_65_and_74_9_are_not_a_buy_with_no_size_and_no_entry_zone(total):
    d = _decide(total)
    v = _view(d)
    assert d["offer_size"] is False and d["hold"]["check"] == "fund_bar"
    assert d["hold"]["gate_value"] == total and d["hold"]["gate_threshold"] == _BAR
    assert (v["badge"], v["tone"], v["by"]) == ("Not a buy", "grey", "entry_hold")
    assert v["title"] == (f"Not a buy: a fund needs a composite of {_BAR:g} or more "
                          f"(NEWT is {total:.1f})")
    assert "Grow Today buys a fund only at" in v["body"]
    assert bd.show_entry_zone(d["basis"], d["label"], d["held"], d["offer_size"]) is False
    assert "$" not in v["title"] + v["body"] and "**" not in v["title"] + v["body"]


def test_75_on_a_bull_day_is_buy_today():
    d = _decide(_BAR)
    v = _view(d)
    assert d["offer_size"] is True and d["hold"] is None
    assert {"fund_bar", "fund_up_day"} <= {p["check"] for p in d["passed"]}
    assert v["badge"] == "Buy today" and v["tone"] == "green"
    assert bd.show_entry_zone(d["basis"], d["label"], d["held"], d["offer_size"]) is True


def test_80_on_a_flat_day_not_listed_is_the_amber_not_an_entry_today():
    d = _decide(80.0, tone=FLAT, book=_book(budget={**LISTED_BUDGET, "grow_tickers": []}))
    v = _view(d, tone=FLAT)
    assert d["offer_size"] is False and d["hold"]["check"] == "fund_up_day"
    assert (v["badge"], v["tone"], v["by"]) == ("Not an entry today", "amber", "entry_hold")
    assert v["title"].startswith("Not an entry today: funds are bought only on an up day")
    assert "+0.1%" in v["title"] and f"+{MARKET_TONE_BULL_PCT:g}%" in v["title"]


def test_80_on_a_flat_day_with_the_list_unknown_is_held_too():
    d = _decide(80.0, tone=FLAT)           # no budget cache at all: the list is unknown (None)
    assert d["offer_size"] is False and d["hold"]["check"] == "fund_up_day"


def test_80_on_a_flat_day_listed_is_a_buy_with_the_lane_note():
    d = _decide(80.0, tone=FLAT, book=_book(budget=LISTED_BUDGET))
    assert d["offer_size"] is True and d["hold"] is None
    note = next(p for p in d["passed"] if p["check"] == "fund_up_day")
    assert note["lane"] == "grow" and "Grow Today's own fund pick" in note["detail"]
    assert _view(d, tone=FLAT)["badge"] == "Buy today"


def test_80_flat_and_listed_but_price_held_is_not_listed():
    b = {**LISTED_BUDGET, "price_held": [TB.TICKER]}
    d = _decide(80.0, tone=FLAT, book=_book(budget=b))
    assert d["offer_size"] is False and d["hold"]["check"] == "fund_up_day"


def test_80_on_a_flat_day_with_only_an_emailed_allocation_is_held():
    # owner Q3: an emailed allocation alone never counts (no allocation leg, unlike `in_lane`)
    alloc = {TB.TICKER: {"shares": 3, "source": "scan:morning",
                         "created_at": "2026-12-21T14:45:00+00:00"}}
    d = _decide(80.0, tone=FLAT, book=_book(allocs=alloc))
    assert d["hold"]["check"] == "fund_up_day"


def test_80_on_a_bear_day_is_the_tone_hold_and_no_fund_hold():
    d = _decide(80.0, tone=BEAR)
    assert d["hold"]["check"] == "tone"
    assert not [c for c in _checks(d) if c in fbb.NOT_A_BUY_CHECKS]
    assert _view(d, tone=BEAR)["badge"] == "Not an entry today"


def test_80_with_the_market_unread_is_tone_unread_and_no_fund_hold():
    d = _decide(80.0, tone=UNREAD)
    assert d["hold"]["check"] == "tone_unread"
    assert not [c for c in _checks(d) if c in fbb.NOT_A_BUY_CHECKS]


def test_70_on_a_bear_day_binds_the_fund_bar_before_the_tone():
    d = _decide(70.0, tone=BEAR)
    assert d["hold"]["check"] == "fund_bar"
    assert _checks(d) == ["fund_bar", "tone"]
    v = _view(d, tone=BEAR)
    assert (v["badge"], v["tone"]) == ("Not a buy", "grey")
    assert "Also: market risk-off" in v["body"]


def test_70_under_the_trend_hold_binds_the_fund_bar_before_the_trend():
    d = _decide(70.0, trend=TB.HOLD_S)
    assert d["hold"]["check"] == "fund_bar"
    assert _checks(d).index("fund_bar") < _checks(d).index("trend")


def test_ivv_at_80_with_voo_held_is_not_a_buy_you_hold_voo():
    d = _decide(80.0, ticker="IVV", book=_book(held_set={"VOO"}))
    v = _view(d)
    assert d["offer_size"] is False and d["hold"]["check"] == "fund_bar"
    assert v["badge"] == "Not a buy" and v["tone"] == "grey"
    assert v["title"] == "Not a buy: you already hold VOO, which tracks the same Broad Market index"
    assert "Clears when: you no longer hold VOO." in v["body"]


def test_a_holding_only_in_last_held_still_counts_for_the_same_index_leg():
    # an unpriced holding is in `last_held`, not `held_set`: the union is the real pin
    d = _decide(80.0, ticker="IVV", book=_book(held_set=set(), last_held=["voo"]))
    assert d["hold"]["check"] == "fund_bar" and "you already hold VOO" in d["hold"]["reason"]


def test_a_fund_outside_every_group_clears_the_same_index_leg():
    d = _decide(80.0, ticker="QQQ", book=_book(held_set={"VOO"}))
    assert d["offer_size"] is True


def test_an_unread_registry_is_no_decision_for_a_not_held_fund():
    d = _decide(80.0, book=_book(etf_registry={"state": "unread", "why": "db down"}))
    v = _view(d)
    assert d["offer_size"] is False and d["hold"]["check"] == "fund_bar_unread"
    assert (v["badge"], v["tone"], v["by"]) == ("No decision", "grey", "entry_hold")
    assert v["title"].startswith("No decision on NEWT: the fund list couldn't be read")


def test_a_book_with_no_registry_key_is_d_g_not_wired_not_unread():
    book = TB._book()
    assert "etf_registry" not in book
    d = _decide(80.0, book=book)
    assert d["offer_size"] is True
    note = next(p for p in d["passed"] if p["check"] == "fund_bar")
    assert "tracks the same index" not in note["detail"]


def test_a_stale_fund_at_70_reads_not_a_buy_with_the_stale_hold_under_also():
    d = _decide(70.0, bundle=_fund(70.0, stale_as_of="2026-12-18"))
    v = _view(d)
    assert d["hold"]["check"] == "stale"                      # data before policy: stale binds
    assert _checks(d)[:2] == ["stale", "fund_bar"]
    assert (v["badge"], v["tone"]) == ("Not a buy", "grey")     # the fund hold supplies the banner
    assert v["title"].startswith("Not a buy: a fund needs a composite of")
    assert "Also: score uses cached data from 2026-12-18" in v["body"]
    assert "verdict stands" not in v["body"]


def test_a_fund_whose_size_is_unread_at_80_is_no_decision_and_at_70_still_not_a_buy():
    d80 = _decide(80.0, bundle={**_fund(80.0), "etf_facts": None})
    assert d80["hold"]["check"] == "fund_bar_unread"
    assert _view(d80)["badge"] == "No decision"
    d70 = _decide(70.0, bundle={**_fund(70.0), "etf_facts": None})
    assert d70["hold"]["check"] == "fund_bar" and _view(d70)["badge"] == "Not a buy"


def test_a_fund_under_the_aum_floor_is_not_a_buy():
    d = _decide(80.0, aum=_FLOOR - 1.0)
    assert d["hold"]["check"] == "fund_bar" and _view(d)["badge"] == "Not a buy"
    assert d["hold"]["clears_when"] is None


def test_a_held_fund_gets_no_fund_ctx_and_no_fund_hold():
    seen = []
    real = ee.analysis_entry_decision

    def probe(**kw):
        seen.append(kw.get("fund_ctx", "absent"))
        return real(**kw)
    ee_mod = bd._entry_elig
    orig = ee_mod.analysis_entry_decision
    ee_mod.analysis_entry_decision = probe
    try:
        _decide(80.0, book=_book(held_set={TB.TICKER}))
        _decide(80.0)
        TB._decide()                                          # a stock
    finally:
        ee_mod.analysis_entry_decision = orig
    assert seen[0] is None                                    # held: not wired
    assert isinstance(seen[1], dict) and "group" in seen[1] and seen[1]["listed"] is None
    assert seen[2] is None                                    # a stock: not wired


def test_decide_always_passes_a_fund_ctx_with_a_group_key_even_with_no_registry():
    ctx = bd.fund_ctx_for("VOO", TB._book(), None, TB.TODAY, frozenset())
    assert ctx == {"listed": None, "group": None}
    assert bd.fund_ctx_for("VOO", {}, None, TB.TODAY, frozenset())["group"]["state"] == "unread"


def test_fund_ctx_for_reads_listed_and_group_from_the_book():
    ctx = bd.fund_ctx_for("IVV", _book(held_set={"SPY"}), LISTED_BUDGET, TB.TODAY, frozenset())
    assert ctx["listed"] is False
    assert ctx["group"] == {"state": "held_group", "held": "SPY", "group": "Broad Market"}
    ctx = bd.fund_ctx_for(TB.TICKER, _book(), LISTED_BUDGET, TB.TODAY, frozenset())
    assert ctx["listed"] is True and ctx["group"] == {"state": "clear"}
    # the same price_held set `in_lane` read is the one handed to grow_listed
    ctx = bd.fund_ctx_for(TB.TICKER, _book(), LISTED_BUDGET, TB.TODAY, frozenset({TB.TICKER}))
    assert ctx["listed"] is False


# ═══════════════ stocks byte-identical ═══════════════
def _entry_args(**over):
    base = dict(bundle=TB._bundle(), tone_state=TB.FLAT, sector="Technology",
                macro_map=TB.CLEAR_MAP, news=None, earnings_days=None, ticker="ABC",
                trades_read=True, trend_state=TB.CLEAR_S)
    base.update(over)
    return base


@pytest.mark.parametrize("over", [
    {}, {"tone_state": TB.BEAR}, {"tone_state": TB.UNAVAIL}, {"bundle": {"stale_as_of": "2026-12-01"}},
    {"bundle": {"asset_type": "stock", "etf_total": 10.0}}, {"bundle": None}, {"bundle": {}},
    {"trend_state": TB.HOLD_S}, {"fund_ctx": {"listed": True, "group": {"state": "unread"}}},
])
def test_a_stock_entry_run_equals_the_run_without_the_fund_checks(over):
    full = ee.entry_check(**_entry_args(**over))
    stripped = ee.entry_check(**_entry_args(**over), checks=tuple(
        f for f in ee.DEFAULT_CHECKS if f not in (ee.check_fund_bar, ee.check_fund_up_day)))
    assert full == stripped


def test_a_stock_decision_has_no_fund_hold_note_or_tile():
    d = TB._decide()
    assert not [c for c in _checks(d) if c in fbb.NOT_A_BUY_CHECKS]
    assert not [p for p in d["passed"] if p["check"] in fbb.NOT_A_BUY_CHECKS]
    assert all(t["label"] not in ("Fund bar", "Fund up day") for t in ee.analysis_gate_tiles(d))


# ═══════════════ the other `entry_check` callers ═══════════════
def _entry_check_calls(path):
    return [n for n in ast.walk(shared_tree(path))
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == "entry_check"]


def test_grow_today_and_redeploy_name_their_checks_so_default_checks_never_reach_them():
    for rel in ("stock_analyzer/daily_briefing.py", "stock_analyzer/redeploy_buy_check.py"):
        calls = _entry_check_calls(_ROOT / rel)
        assert calls, rel
        for c in calls:
            kws = {k.arg: k.value for k in c.keywords}
            assert "checks" in kws, rel
            src = ast.unparse(kws["checks"])
            assert "check_fund_bar" not in src and "check_fund_up_day" not in src, rel


def test_the_watchlist_is_the_only_other_default_checks_caller_and_a_fund_never_reaches_it():
    calls = _entry_check_calls(_ROOT / "stock_analyzer" / "watchlist_advisor.py")
    assert len(calls) == 1 and "checks" not in {k.arg for k in calls[0].keywords}
    assert "fund_ctx" not in {k.arg for k in calls[0].keywords}       # WatchlistEtfNoCall: not wired

    def boom(**kw):
        raise AssertionError("entry_check must not run for a fund on the Watchlist")
    ctx = {"tone_state": BULL, "macro_map": TB.CLEAR_MAP, "news": None, "sector": None,
           "trades_read": True, "trend_state": TB.CLEAR_S, "as_of": TB.TODAY}
    for total, tone in ((70.0, FLAT), (80.0, FLAT), (80.0, BULL)):
        bundle = {**_fund(total), "rec": {"label": "Buy"}, "total": 70.0}
        assert pa.verdict_basis(bundle) == "etf"
        orig = wa._entry_elig.entry_check
        wa._entry_elig.entry_check = boom
        try:
            card = wa.build_watchlist_recommendation("VOO", bundle,
                                                     entry_ctx={**ctx, "tone_state": tone})
        finally:
            wa._entry_elig.entry_check = orig
        assert card["action"] == wl._ABSTAIN_ACTION, (total, card["action"])


def test_a_fund_with_fundamentals_that_reads_equity_basis_meets_the_fund_checks_on_the_watchlist():
    # the one way a fund reaches the Watchlist's entry_check: a bundle that is asset_type etf AND
    # reads equity basis (fundamentals + valuation available). The checks then bind it.
    bundle = {**TB._bundle(total=80.0), "asset_type": "etf", "etf_total": 70.0,
              "etf_facts": {"total_assets": _FLOOR + 1.0}}
    assert pa.verdict_basis(bundle) == "equity"
    r = ee.entry_check(bundle=bundle, tone_state=BULL, ticker="VOO", macro_map=TB.CLEAR_MAP)
    assert r["binding"]["check"] == "fund_bar"


# ═══════════════ the Watchlist lane: a fund check that couldn't run is No decision ═══════════════
def test_fund_bar_unread_is_a_watchlist_lane_abstention_and_fund_bar_is_not():
    assert "fund_bar_unread" in wl._ABSTAIN_HOLD
    assert "fund_bar" not in wl._ABSTAIN_HOLD and "fund_up_day" not in wl._ABSTAIN_HOLD
    unread = D._card("NVDA", "ENTRY_HELD", hold_kind="fund_bar_unread",
                     hold_reason="its fund size couldn't be read")
    assert wl._is_abstention(unread) is True
    for kind in ("fund_bar", "fund_up_day"):
        assert wl._is_abstention(D._card("NVDA", "ENTRY_HELD", hold_kind=kind,
                                         hold_reason="x")) is False


def test_a_watchlist_fund_whose_check_could_not_run_reads_no_decision_even_when_emailed():
    card = D._card("NVDA", "ENTRY_HELD", hold_kind="fund_bar_unread",
                   hold_reason="its fund size couldn't be read")
    for allocs in ({"NVDA": D._alloc()}, {}):
        r = D._decide(cards={"NVDA": card}, allocs=allocs)
        assert "NVDA" not in [x["ticker"] for k in ("withdrawn", "cooled", "cards") for x in r[k]]
        assert "NVDA" in [n["ticker"] for n in r["no_decision"]]
    policy = D._card("NVDA", "ENTRY_HELD", hold_kind="fund_bar", hold_reason="x")
    r = D._decide(cards={"NVDA": policy}, allocs={"NVDA": D._alloc()})
    assert "NVDA" in [w["ticker"] for w in r["withdrawn"]]
    assert "NVDA" not in [n["ticker"] for n in r["no_decision"]]


# ═══════════════ redeploy: a fund is never an entry ═══════════════
def test_an_unscored_candidate_never_yields_the_entry_state():
    for cand in ({"ticker": "VOO", "score": None, "passes": None, "rr": 3.0},
                 {"ticker": "VOO", "score": None, "rr": 3.0}):
        assert rr_readout.redeploy_headline([cand])["state"] == "none_scored"
        assert rr_readout.is_entry_ready(cand) is False


def test_app_scores_only_an_equity_basis_candidate_in_both_redeploy_builders():
    src = _APP.read_text(encoding="utf-8")
    assert src.count('_cb_ok = _verdict_basis(_cb) == "equity"') == 2


# ═══════════════ the report rows ═══════════════
def _report(d, v=None, *, bundle=None, **kw):
    return TR._rows(TR._build(TR._rl(d, _view(d) if v is None else v),
                              bundle=bundle if bundle is not None else _fund(80.0), **kw))


def test_report_a_fund_at_70_reads_hold_on_the_fund_buy_bar_row():
    rows = _report(_decide(70.0))
    assert rows["fund_bar"]["label"] == "Fund buy bar" and rows["fund_bar"]["state"] == "hold"
    assert "needs" in rows["fund_bar"]["reading"] or "composite of" in rows["fund_bar"]["reading"]
    assert rows["fund_up_day"]["label"] == "Fund up-day rule"


def test_report_a_fund_that_clears_both_reads_pass_on_both_rows():
    rows = _report(_decide(80.0))
    assert rows["fund_bar"]["state"] == "pass" and "clears the fund bar" in rows["fund_bar"]["reading"]
    assert rows["fund_up_day"]["state"] == "pass" and "Up day: S&P" in rows["fund_up_day"]["reading"]


def test_report_a_flat_day_fund_reads_hold_on_the_up_day_row_and_pass_on_the_bar_row():
    rows = _report(_decide(80.0, tone=FLAT), _view(_decide(80.0, tone=FLAT), tone=FLAT))
    assert rows["fund_up_day"]["state"] == "hold" and rows["fund_bar"]["state"] == "pass"


def test_report_an_unread_fund_check_reads_hold_row_with_the_no_decision_reading():
    d = _decide(80.0, book=_book(etf_registry={"state": "unread", "why": "x"}))
    rows = _report(d)
    assert rows["fund_bar"]["state"] == "hold"
    assert "fund list couldn't be read" in rows["fund_bar"]["reading"]


def test_report_a_bear_day_fund_up_day_row_defers_to_the_tone_row():
    d = _decide(80.0, tone=BEAR)
    rows = _report(d, _view(d, tone=BEAR))
    assert rows["fund_up_day"]["state"] == "not_run"
    assert rows["fund_up_day"]["reading"] == "not run: the market tone row above holds the name"


def test_report_a_fund_read_outside_the_session_says_so():
    # a Saturday-dated read: the up-day check is None (page_sizing.session_hold withholds the size)
    sat = datetime.datetime(2026, 12, 26, 10, 0, tzinfo=TB.ET)
    d = _decide(80.0, tone=_ts("bull", 1.0, as_of=sat))
    rows = _report(d)
    assert rows["fund_up_day"]["state"] == "not_run"
    assert rows["fund_up_day"]["reading"] == "not run: outside the session"


def test_report_a_stock_reads_not_a_fund_on_both_rows_and_there_is_no_not_in_the_report_row():
    d = TB._decide()
    rows = TR._rows(TR._build(TR._rl(d, TB._rv(d))))
    assert rows["fund_bar"]["state"] == "not_run" and rows["fund_up_day"]["state"] == "not_run"
    assert rows["fund_bar"]["reading"] == f"not run: {TB.TICKER} is not a fund"
    assert rows["fund_up_day"]["reading"] == f"not run: {TB.TICKER} is not a fund"
    for out in (rows, _report(_decide(70.0))):
        assert not [r for r in out.values() if "isn't in the report yet" in str(r["reading"])]


def test_report_every_default_check_has_a_row_reader():
    for fn in ee.DEFAULT_CHECKS:
        key = fn.__name__[len("check_"):]
        assert key in rr._ENTRY_ROWS and key in rr._ROW_LABELS, key


# ═══════════════ the Saturday session case ═══════════════
def test_a_fund_with_fridays_bull_read_visited_on_saturday_gets_no_size_like_a_stock():
    sat_now = datetime.datetime(2026, 12, 26, 10, 0, tzinfo=TB.ET)
    fri = datetime.datetime(2026, 12, 18, 15, 0, tzinfo=TB.ET)            # Friday Dec 18, in session
    hold = page_sizing.session_hold(sat_now)
    assert hold is not None and hold["badge"] == "Market closed"
    # the page's size step is the one place a closed market withholds a size: the SAME function and
    # badge for a fund and a stock (the up-day check judges the read's own date, not the wall clock)
    fund = bd.decide(ticker=TB.TICKER, bundle=_fund(80.0), sctx=TB._sctx(), news_items=TB.GOOD_NEWS,
                     book=_book(), run=TB._run(tone=_ts("bull", 1.0, as_of=fri)),
                     today=sat_now.date(), now_et=sat_now, epoch=TB.EPOCH)
    stock = bd.decide(ticker=TB.TICKER, bundle=TB._bundle(), sctx=TB._sctx(),
                      news_items=TB.GOOD_NEWS, book=_book(),
                      run=TB._run(tone=_ts("bull", 1.0, as_of=fri)),
                      today=sat_now.date(), now_et=sat_now, epoch=TB.EPOCH)
    assert fund["hold"] is None and stock["hold"] is None
    assert page_sizing.session_hold(sat_now) == hold


# ═══════════════ a real-shape bundle and a fund whose quoteType came back missing ═══════════════
@pytest.fixture
def _real_loader(monkeypatch):
    monkeypatch.setattr(bundle_loader, "db", TBL._NoopDb)
    monkeypatch.setattr(bundle_loader, "fetch_etf_lookthrough", lambda t: None)
    return monkeypatch


def test_a_load_bundle_shaped_etf_bundle_carries_the_fund_size_so_the_leg_is_not_unread(_real_loader):
    info = {"quoteType": "ETF", "sector": "", "category": "Large Blend",
            "netExpenseRatio": 0.03, "longName": "Test ETF", "totalAssets": 1_000_000_000}
    _real_loader.setattr(bundle_loader, "fetch_ticker_bundle",
                         lambda ticker, period: TBL._fake_bundle(info))
    out = bundle_loader.load_bundle("TESTETF")
    assert out["etf_facts"]["total_assets"] == 1_000_000_000
    s = fbb.score_legs(out)
    assert s["leg"] != fbb.LEG_AUM_UNREAD and s["values"]["aum"] == 1_000_000_000
    assert s["state"] in ("clear", "hold")


def test_a_fund_whose_quote_type_came_back_missing_gets_no_sized_buy(_real_loader):
    # C1 review carry-over (a): no quoteType -> asset_type "stock" -> the fund bar skips it, so the
    # fundamentals gate must withhold the verdict (no fundamentals, no valuation metrics).
    info = {"sector": "", "longName": "Test ETF", "totalAssets": 1_000_000_000}
    _real_loader.setattr(bundle_loader, "fetch_ticker_bundle",
                         lambda ticker, period: TBL._fake_bundle(info))
    out = bundle_loader.load_bundle("TESTETF")
    assert out["asset_type"] == "stock" and fbb.is_fund(out) is False
    assert pa.verdict_basis(out) == "withheld"
    d = TB._decide(bundle=out)
    assert d["basis"] == "withheld" and d["label"] is None
    assert d["offer_size"] is False and d["entry_checked"] is False
    assert d["reason_if_no_size"] == "verdict withheld"
    assert TB._rv(d)["by"] == "withheld"


# ═══════════════ etf_newpick_eligible: the structural refusal ═══════════════
def test_a_hold_leg_that_is_not_the_score_leg_never_falls_through_to_a_pass(monkeypatch):
    bundle = {"asset_type": "etf", "stale_as_of": None, "etf_available": True,
              "t_available": True, "etf_total": 80.0, "etf_facts": {"total_assets": _FLOOR + 1}}
    assert ec.etf_newpick_eligible(bundle, "bull") == (True, None)
    monkeypatch.setattr(fbb, "score_legs", lambda b: {
        "state": "hold", "leg": "some_future_leg", "values": {"total": 80.0, "aum": None}})
    assert ec.etf_newpick_eligible(bundle, "bull") == (False, "ETF composite unavailable")
    monkeypatch.setattr(fbb, "score_legs", lambda b: {
        "state": "hold", "leg": fbb.LEG_AUM_LOW, "values": {"total": 80.0, "aum": 1.0}})
    assert ec.etf_newpick_eligible(bundle, "bull") == (False, "AUM below floor")
    monkeypatch.setattr(fbb, "score_legs", lambda b: {
        "state": "hold", "leg": fbb.LEG_SCORE, "values": {"total": 70.0, "aum": _FLOOR + 1}})
    assert ec.etf_newpick_eligible(bundle, "flat") == (False, ec.REASON_BULL_DAYS_ONLY)
    assert ec.etf_newpick_eligible(bundle, "bull") == (
        False, f"composite 70.0 below {COMPOSITE_STRONG_BUY}")


# ═══════════════ wiring (AST) ═══════════════
def _func(tree, name):
    return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)


def test_buy_book_inputs_returns_the_etf_registry_key():
    fn = _func(shared_tree(_APP), "_buy_book_inputs")
    rets = [n for n in ast.walk(fn) if isinstance(n, ast.Return) and isinstance(n.value, ast.Dict)]
    assert rets and any(isinstance(k, ast.Constant) and k.value == "etf_registry"
                        for r in rets for k in r.value.keys)
    src = ast.unparse(fn)
    assert "_cached_etf_registry()" in src and "'state': 'ok'" in src and "'state': 'unread'" in src


def test_cached_etf_registry_is_a_cache_data_read_that_raises_on_a_failed_read():
    tree = shared_tree(_APP)
    fn = _func(tree, "_cached_etf_registry")
    deco = ast.unparse(fn.decorator_list[0])
    assert "st.cache_data" in deco and "ttl=300" in deco
    assert any(isinstance(n, ast.Raise) for n in ast.walk(fn))
    assert 'resolve_universe_or_none("etf_registry")' in ast.unparse(fn).replace("'", '"')
    # defined before `_buy_book_inputs` (app.py runs top to bottom)
    assert fn.lineno < _func(tree, "_buy_book_inputs").lineno


def test_the_registry_is_not_a_session_key():
    src = _APP.read_text(encoding="utf-8")
    assert 'session_state["etf_registry"]' not in src and "session_state['etf_registry']" not in src


def test_decide_passes_fund_ctx_to_analysis_entry_decision_only_for_a_not_held_fund():
    fn = _func(shared_tree(_BD), "decide")
    call = next(n for n in ast.walk(fn) if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute) and n.func.attr == "analysis_entry_decision")
    assert "fund_ctx" in {k.arg for k in call.keywords}
    src = ast.unparse(fn)
    assert "basis == 'etf' and (not held)" in src
    assert "fund_ctx_for(" in src
    assert "_price_held" in src          # the same price_held set `in_lane` read


# ── 📈 Analysis keeps the fund hold's body (lead, C2b) ─────────────────────────────────────
def test_analysis_decision_line_keeps_the_fund_hold_body():
    from stock_analyzer import analysis_verdict_line as avl
    dec = {"basis": "etf", "held": False}
    for badge in ("Not a buy", "No decision"):
        view = {"badge": badge, "tone": "grey", "title": "T", "body": "B. Clears when: X.",
                "source": None, "by": "entry_hold"}
        line = avl.decision_line(dec, view=view, held_sell=None, breach_caption=None)
        assert line["body"] == "B. Clears when: X."
    # a verdict "Not a buy" (by not_a_buy) still drops its Research-only body
    view = {"badge": "Not a buy", "tone": "grey", "title": "T", "body": "▶ Analyze it",
            "source": None, "by": "not_a_buy"}
    assert avl.decision_line(dec, view=view, held_sell=None, breach_caption=None)["body"] == ""

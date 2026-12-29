"""Option B C1a (docs/plans/option-b-research-decides.md): the per-ticker buy / add decision
that 📈 Analysis built inline moved into `stock_analyzer.buy_decision`, a pure function a
second page (C1b) calls too.

* PARITY: `decide(...)` equals a hand-composed run of the same five steps (the real
  underlying functions, called in the order app.py called them before the move), for every
  hold kind, held-add state, sold today, fit hold, unpriced holding, holdings unknown,
  withheld basis, ETF pass / ETF beta hold and a crashed check; plus the firing control
  (an outcome assertion) so the parity check is not a tautology.
* FAIL CLOSED per missing input (run context, macro map, journal read, trend, sector
  context, news read, Grow Today, epoch, memo date) and when `decide` itself raises.
* WIRING (AST): app.py calls `buy_decision.decide(` the named number of times and no longer
  calls the five steps directly.
* C1b: `research_view` states the decision for the 🏠 Research a Stock box, one test per case
  row of the plan's table, plus the absence of the retired advice phrases, the C1a reviewer's
  N2 (a held name's crash banner says "add") and N3 (`decide` logs the crash it swallows).

app.py is never imported by a test, so its wiring is pinned structurally.
"""
import ast
import datetime
import logging
import pathlib
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import act_sell_mention as asm
from stock_analyzer import analysis_fit_hold as afh
from stock_analyzer import buy_decision as bd
from stock_analyzer import entry_eligibility as ee
from stock_analyzer import entry_rr_hold as erh
from stock_analyzer import journal_read
from stock_analyzer import macro_read
from stock_analyzer import pillar_availability as pa
from stock_analyzer import sizing_path as sp
from stock_analyzer import trend_hold as th
from stock_analyzer import watchlist_advisor as wa
from stock_analyzer.asset_type import ASSET_TYPE_ETF
from stock_analyzer.constants import (
    COMPOSITE_STRONG_BUY, EARNINGS_IMMINENT_DAYS, ETF_AUM_THIN_FLOOR_USD,
    PORTFOLIO_BETA_CEILING, SECTOR_CEILING, TICKER_BETA_CRITICAL,
)
from tests._ast_cache import shared_tree
from tests.test_trend_hold_a1 import CLEAR_S, HOLD_S, UNKNOWN_S

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = _ROOT / "app.py"
_BD_PATH = _ROOT / "stock_analyzer" / "buy_decision.py"

# One direct caller: 📈 Analysis. (C1b) 🏠 Research a Stock now reaches `decide` through
# `buy_call_relay.compose` (batch 1b C3b: `_relay_buy_view`), so app.py has no direct call for it.
APP_DECIDE_CALLS = 1
# ⚖️ Rebalancer's own read of Grow Today's add verdict stays in app.py (not Analysis).
APP_HELD_ADD_VERDICT_CALLS = 1

ET = ZoneInfo("America/New_York")
TODAY = datetime.date(2026, 12, 21)                       # a Monday
NOW = datetime.datetime(2026, 12, 21, 10, 5, tzinfo=ET)
EPOCH = 7
TICKER = "NEWT"
_EPS = 0.01

FLAT = {"tone": "flat", "sp500_pct": -0.1, "available": True, "source": "live", "as_of": None}
BEAR = {"tone": "bear", "sp500_pct": -0.8, "available": True, "source": "home", "as_of": None}
UNAVAIL = {"tone": None, "sp500_pct": None, "available": False, "source": None, "as_of": None,
           "why": "live_failed", "home_read_at": None}
CLEAR_MAP = {"sectors": set(), "reasons": {}}
HIT_MAP = {"sectors": {"Technology"}, "reasons": {"Technology": "CPI (2026-12-23) — 2d away"}}
GOOD_NEWS = [{"title": "Fine quarter", "compound": 0.3}]
NEG_NEWS = [{"title": "Probe widens", "compound": -0.5}]
READY = {"state": "ready", "unpriced_sectors": set(), "unpriced": {}}


# ───────────────────────────── fixtures ─────────────────────────────────────────────
# Batch 1e C1: every not-held Buy now meets the entry R:R leg, so a fixture bundle carries a
# readable triple that clears the bar (price 100, stop 95, base target 112.5: R:R 2.5:1).
_RR_OK = {"current_price": 100.0, "stop": 95.0,
          "targets": {"base": 112.5, "base_source": "analyst"}}


def _bundle(label="Buy", beta=1.0, earnings=None, **over):
    b = {"rec": {"label": label}, "sector": "Technology", "earnings": earnings,
         "risk_metrics": {"beta": beta}, **{k: dict(v) if isinstance(v, dict) else v
                                            for k, v in _RR_OK.items()}}
    b.update(over)
    return b


def _etf_bundle(label="Buy", beta=1.0, total=COMPOSITE_STRONG_BUY + 5.0, aum=None):
    """A fund bundle that clears the fund buy bar by default (EtfBuyBarSplit C2b: composite above
    COMPOSITE_STRONG_BUY, fund assets above the floor); pass ``total`` / ``aum`` for a fund that
    doesn't. ``aum=None`` reads as the floor plus one."""
    return {"asset_type": ASSET_TYPE_ETF, "sector": "", "fundamentals_available": False,
            "etf_available": True, "etf_total": total, "etf_rec": {"label": label},
            "etf_facts": {"total_assets": (ETF_AUM_THIN_FLOOR_USD + 1.0 if aum is None else aum)},
            "stale_as_of": None,
            "earnings": None, "risk_metrics": {"beta": beta},
            "current_price": 100.0, "stop": 95.0,
            "targets": {"base": 112.5, "base_source": "analyst"}}


def _sctx(weight=0.0, **over):
    s = {"sector": "Technology", "classified": True, "label_source": "curated",
         "provider_label": None, "weight_pct": weight}
    s.update(over)
    return s


def _memo(date=None, epoch=EPOCH, read_at=None):
    read = read_at or (NOW - datetime.timedelta(minutes=5))
    return {"date": (date or TODAY).isoformat(), "epoch": epoch, "built_at": "10:00",
            "bundle": {"_market_context": {"tone": "bull", "sp500_pct": 1.0,
                                           "tone_available": True, "tone_read_at": read}}}


_ADD = {"tone": "bull", "new_picks": [],
        "add_positions": [{"ticker": TICKER, "score": 80.0, "sizing": {"shares": 3}}]}
_PAUSED = {"tone": "bull", "risk_blocked_adds": [
    {"ticker": TICKER, "reason": "beta", "title": "T", "gate_id": "G-01"}]}
_NOT_CALLED = {"tone": "flat"}


def _book(**over):
    b = {"pdf": None, "held_set": set(), "last_held": [], "holdings_state": "ready",
         "unpriced": set(), "memo": _memo(), "grow": _ADD, "built_at": "10:00",
         "beta_fit": {"portfolio_beta": 1.0, "fit_state": READY}}
    b.update(over)
    return b


def _run(tone=FLAT, macro=CLEAR_MAP, trades_read=True, trend=CLEAR_S, sold=frozenset()):
    return {"run_ctx": {"tone_state": tone, "macro_map": macro, "trades_read": trades_read,
                        "trend_state": trend},
            "tone_state": tone, "home_state": ee.HOME_NOT_TODAY, "trend_state": trend,
            "sold": set(sold) if sold is not None else None}


# A live bull read dated five minutes before NOW (Monday 10:05 ET, inside the session): the up-day
# leg of the fund bar reads the read's own `as_of`, so a fund is decided against this by default.
BULL_FUND = {"tone": "bull", "sp500_pct": 1.0, "available": True, "source": "live",
             "as_of": NOW - datetime.timedelta(minutes=5)}


def _is_fund_bundle(bundle) -> bool:
    return isinstance(bundle, dict) and bundle.get("asset_type") == ASSET_TYPE_ETF


def _run_for(bundle, **kw):
    """`_run(...)` for ``bundle``: a fund is decided on the bull day above unless the test says
    otherwise (``tone=``); a stock keeps the usual flat read, so every stock test is unchanged."""
    if _is_fund_bundle(bundle) and "tone" not in kw:
        kw["tone"] = BULL_FUND
    return _run(**kw)


def _decide(bundle=None, sctx=None, news=GOOD_NEWS, book=None, run=None, ticker=TICKER,
            epoch=EPOCH):
    return bd.decide(ticker=ticker, bundle=_bundle() if bundle is None else bundle,
                     sctx=_sctx() if sctx is None else sctx, news_items=news,
                     book=_book() if book is None else book,
                     run=_run_for(bundle) if run is None else run,
                     today=TODAY, now_et=NOW, epoch=epoch)


_EXTRAS = ("basis", "label", "held", "unpriced", "sctx", "grow_lane", "watchlist_emailed",
           "watchlist_lane_member")


def _compose(bundle, sctx, news, book, run, ticker=TICKER, epoch=EPOCH):
    """The five steps exactly as app.py's 📈 Analysis ran them before C1a (two passes over
    the tickers), called here for one ticker with the real underlying functions."""
    tk = ticker.strip().upper()
    basis = pa.verdict_basis(bundle)
    label = (None if basis == "withheld"
             else (bundle["etf_rec"] if basis == "etf" else bundle["rec"])["label"])
    held = tk in book["held_set"]
    d = ee.analysis_entry_decision(
        bundle=bundle, basis=basis, label=label, held=held, run_ctx=run["run_ctx"],
        sector=sctx["sector"], classified=sctx["classified"], news_items=news,
        earnings=bundle.get("earnings"), today=TODAY, ticker=ticker,
        sector_error=sctx.get("error") is True)
    if book["holdings_state"] == "unknown":
        d = sp.analysis_holdings_unknown(d)
    else:
        if tk in book["unpriced"]:
            d = sp.analysis_holdings_unknown(d, ticker=tk, unpriced=True)
        elif held:
            v = sp.held_add_verdict(
                ticker, book["grow"], brief_date=book["memo"]["date"], today=TODAY,
                brief_epoch=book["memo"]["epoch"], epoch=epoch,
                home_ctx=book["memo"]["bundle"]["_market_context"], now_et=NOW)
            d = sp.analysis_offer_held_add(d, v)
        elif run["sold"] and tk in run["sold"]:
            d = journal_read.analysis_sold_today(d, tk)
        if not (held or tk in book["unpriced"]):
            d = afh.apply(d, ticker=ticker, bundle=bundle, sctx=sctx,
                          beta_fit=book["beta_fit"], holdings_state=book["holdings_state"])
            # Batch 1e C1: the entry R:R leg sits between the fit holds and the group cap.
            d = erh.apply(d, ticker=ticker, bundle=bundle,
                          lane=erh.in_lane(
                              tk, erh.lane_budget(book.get("budget"), book.get("memo"), TODAY, epoch),
                              book.get("allocs"), TODAY))
    return d


def _same(bundle=None, sctx=None, news=GOOD_NEWS, book=None, run=None, **kw):
    """decide == the hand-composed steps (minus the added fact keys); returns decide's dict."""
    bundle = _bundle() if bundle is None else bundle
    sctx = _sctx() if sctx is None else sctx
    book = _book() if book is None else book
    run = _run_for(bundle) if run is None else run
    got = bd.decide(ticker=kw.get("ticker", TICKER), bundle=bundle, sctx=sctx,
                    news_items=news, book=book, run=run, today=TODAY, now_et=NOW,
                    epoch=kw.get("epoch", EPOCH))
    want = _compose(bundle, sctx, news, book, run, **kw)
    assert {k: v for k, v in got.items() if k not in _EXTRAS} == want
    return got


# ═══════════════════════ parity matrix: not-held Buy ═══════════════════════════════
def test_not_held_buy_passes_and_is_sized():
    d = _same()
    assert d["offer_size"] is True and d["entry_checked"] is True and d["hold"] is None
    assert d["basis"] == "equity" and d["label"] == "Buy"
    assert d["held"] is False and d["unpriced"] is False
    assert d["sctx"] == _sctx()


def test_not_held_strong_buy_is_sized_the_same():
    assert _same(bundle=_bundle("Strong Buy"))["offer_size"] is True


@pytest.mark.parametrize("name,kw,check", [
    ("tone", {"run": _run(tone=BEAR)}, "tone"),
    ("tone_unread", {"run": _run(tone=UNAVAIL)}, "tone_unread"),
    ("macro", {"run": _run(macro=HIT_MAP)}, "macro"),
    ("macro_unread", {"run": _run(macro=None)}, macro_read.entry_hold()["check"]),
    ("news", {"news": NEG_NEWS}, "news"),
    ("earnings", {"bundle": _bundle(
        earnings=(TODAY + datetime.timedelta(days=EARNINGS_IMMINENT_DAYS)).isoformat())},
     "earnings"),
    ("trades_unread", {"run": _run(trades_read=False)}, journal_read.CHECK_UNREAD),
    ("trend", {"run": _run(trend=HOLD_S)}, th.CHECK_TREND),
])
def test_a_not_held_buy_the_check_holds_back(name, kw, check):
    d = _same(**kw)
    assert d["offer_size"] is False and d["entry_checked"] is True, name
    assert d["hold"]["check"] == check, name
    assert d["reason_if_no_size"], name


def test_sold_today_holds_a_not_held_buy():
    d = _same(run=_run(sold={TICKER}))
    assert d["offer_size"] is False and d["hold"]["check"] == journal_read.CHECK_SOLD_TODAY
    # the control: another name sold today does not touch it
    assert _same(run=_run(sold={"OTHR"}))["offer_size"] is True


def test_sold_today_is_not_applied_to_a_held_name():
    d = _same(book=_book(held_set={TICKER}), run=_run(sold={TICKER}))
    assert d["hold"] is None or d["hold"].get("check") != journal_read.CHECK_SOLD_TODAY


def test_fit_hold_g05_sector_cap():
    d = _same(sctx=_sctx(weight=SECTOR_CEILING))
    assert d["offer_size"] is False and d["hold"]["check"] == "fit_sector"


def test_fit_hold_g06_beta():
    d = _same(bundle=_bundle(beta=TICKER_BETA_CRITICAL + _EPS),
              book=_book(beta_fit={"portfolio_beta": PORTFOLIO_BETA_CEILING + _EPS,
                                   "fit_state": READY}))
    assert d["offer_size"] is False and d["hold"]["check"] == "fit_beta"


def test_fit_check_failed_withholds(monkeypatch):
    monkeypatch.setattr(wa, "portfolio_fit_hold",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    d = _same()
    assert d["offer_size"] is False and d["hold"]["check"] == afh.CHECK_FIT_FAILED


def test_fit_hold_joins_the_holds_of_an_already_held_back_buy():
    d = _same(run=_run(tone=BEAR), sctx=_sctx(weight=SECTOR_CEILING))
    assert d["hold"]["check"] == "tone"
    assert [h["check"] for h in d["holds"]] == ["tone", "fit_sector"]


# ═══════════════════════ parity: ETF, withheld, other labels ═══════════════════════
def test_etf_buy_passes_and_is_sized():
    d = _same(bundle=_etf_bundle())
    assert d["basis"] == "etf" and d["offer_size"] is True


def test_etf_buy_meets_only_the_beta_hold():
    d = _same(bundle=_etf_bundle(beta=TICKER_BETA_CRITICAL + _EPS),
              book=_book(beta_fit={"portfolio_beta": PORTFOLIO_BETA_CEILING + _EPS,
                                   "fit_state": READY}))
    assert d["offer_size"] is False and d["hold"]["check"] == "fit_beta"


def test_withheld_basis_has_no_size_and_no_label():
    d = _same(bundle={})
    assert d["basis"] == "withheld" and d["label"] is None
    assert d["offer_size"] is False and d["entry_checked"] is False
    assert d["reason_if_no_size"] == "verdict withheld"


@pytest.mark.parametrize("label", ["Hold", "Sell", "Strong Sell"])
def test_a_non_buy_label_gets_no_size(label):
    d = _same(bundle=_bundle(label))
    assert d["offer_size"] is False and d["entry_checked"] is False and d["label"] == label


# ═══════════════════════ parity: held names (the add is Grow Today's) ═══════════════
def _held_book(**over):
    return _book(held_set={TICKER}, **over)


def test_held_buy_add_is_sized_from_grow_todays_call():
    d = _same(book=_held_book())
    assert d["held"] is True
    assert d["held_add"]["state"] == "add" and d["offer_size"] is True


def test_held_buy_add_paused():
    d = _same(book=_held_book(grow=_PAUSED))
    assert d["held_add"]["state"] == "paused" and d["offer_size"] is False


def test_held_buy_add_not_called():
    d = _same(book=_held_book(grow=_NOT_CALLED))
    assert d["held_add"]["state"] == "not_called" and d["offer_size"] is False


def test_held_buy_add_unknown_without_grow_today():
    d = _same(book=_held_book(grow=None))
    assert d["held_add"]["state"] == "unknown" and d["offer_size"] is False


def test_held_hold_carries_the_add_verdict_and_no_size():
    d = _same(bundle=_bundle("Hold"), book=_held_book())
    assert d["offer_size"] is False and isinstance(d["held_add"], dict)


def test_held_buy_the_trend_holds():
    d = _same(book=_held_book(), run=_run(trend=HOLD_S))
    assert d["offer_size"] is False and d.get("trend_held") is True


def test_held_name_is_never_given_a_fit_hold():
    d = _same(book=_held_book(), sctx=_sctx(weight=SECTOR_CEILING))
    assert all(not str(h.get("check", "")).startswith("fit_") for h in d["holds"])


# ═══════════════════════ parity: the book could not be read / priced ═══════════════
def test_unpriced_holding_gets_no_size_and_a_note():
    d = _same(book=_book(unpriced={TICKER}))
    assert d["unpriced"] is True and d["offer_size"] is False
    assert d["holdings_unknown"] is True and TICKER in d["holdings_note"]


def test_holdings_unknown_gives_no_name_a_size():
    d = _same(book=_book(holdings_state="unknown"))
    assert d["offer_size"] is False and d["holdings_unknown"] is True
    held = _same(book=_book(holdings_state="unknown", held_set={TICKER}))
    assert held["offer_size"] is False and held["holdings_unknown"] is True


def test_flat_book_is_judged_like_a_ready_one():
    assert _same(book=_book(holdings_state="flat"))["offer_size"] is True


def test_ticker_case_and_spacing_are_normalised_like_the_page():
    d = _same(ticker=" newt ", book=_held_book())
    assert d["held"] is True


# ═══════════════════════ a crashed check, and decide itself raising ═════════════════
def test_a_crashed_entry_check_fails_closed():
    run = _run()
    run["run_ctx"] = None
    d = _same(run=run)
    assert d["offer_size"] is False and d["crashed"] is True
    assert d["entry_checked"] is True and d["reason_if_no_size"] == "entry check couldn't run"
    assert not d.get("decide_crashed")


def test_decide_raising_is_a_fail_closed_dict(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(bd.analysis_fit_hold, "apply", boom)
    d = _decide()
    assert d["decide_crashed"] is True and d["offer_size"] is False
    assert d["crashed"] is True and d["entry_checked"] is True
    assert d["holds"] == [] and d["unchecked"] == [] and d["passed"] == []
    assert d["hold"] is None and d["reason_if_no_size"] == "entry check couldn't run"
    # the facts known before the failure are still reported
    assert d["basis"] == "equity" and d["label"] == "Buy" and d["held"] is False


def test_decide_with_an_unusable_book_never_raises():
    d = bd.decide(ticker=TICKER, bundle=_bundle(), sctx=_sctx(), news_items=GOOD_NEWS,
                  book=None, run=_run(), today=TODAY, now_et=NOW, epoch=EPOCH)
    assert d["decide_crashed"] is True and d["offer_size"] is False


def test_the_crash_dict_carries_every_key_the_page_reads():
    d = bd.decide(ticker=TICKER, bundle=None, sctx=None, news_items=None, book=None,
                  run=None, today=TODAY, now_et=NOW, epoch=EPOCH)
    for k in ("offer_size", "hold", "holds", "unchecked", "passed", "reason_if_no_size",
              "entry_checked", "crashed"):
        assert k in d, k
    # a crash is never a silent blank: the page's crash banner fires and every
    # gate tile reads "not checked"
    banner = ee.analysis_hold_banner(d)
    assert banner is not None and "couldn't run" in banner["title"]
    tiles = ee.analysis_gate_tiles(d)
    assert tiles and all(t["state"] is None for t in tiles)
    assert ee.analysis_shares_label(d)


# ═══════════════════════ fail closed per missing input ═════════════════════════════
def test_control_with_every_input_present_is_sized():
    assert _decide()["offer_size"] is True
    held = _decide(book=_held_book())
    assert held["offer_size"] is True


def test_missing_run_context_holds_a_not_held_buy():
    run = _run()
    run["run_ctx"] = None
    d = _decide(run=run)
    assert d["offer_size"] is False and d["crashed"] is True


def test_missing_macro_calendar_holds():
    d = _decide(run=_run(macro=None))
    assert d["offer_size"] is False and d["hold"]["check"] == macro_read.entry_hold()["check"]


def test_unread_journal_holds():
    d = _decide(run=_run(trades_read=False))
    assert d["offer_size"] is False and d["hold"]["check"] == journal_read.CHECK_UNREAD


def test_unknown_trend_holds_both_a_new_entry_and_a_held_add():
    d = _decide(run=_run(trend=UNKNOWN_S))
    assert d["offer_size"] is False and d["hold"]["check"] == th.CHECK_UNREAD
    held = _decide(book=_held_book(), run=_run(trend=UNKNOWN_S))
    assert held["offer_size"] is False and held.get("trend_held") is True


def test_unresolved_sector_holds_when_a_sector_event_is_pending():
    err = {"sector": None, "classified": False, "error": True}
    d = _decide(sctx=err, run=_run(macro=HIT_MAP))
    assert d["offer_size"] is False
    assert d["sctx"] is err


def test_unread_news_is_disclosed_as_unchecked_never_as_passed():
    # The entry check's own rule (not changed by the move): a news read that failed does
    # not hold, it is named as "not checked" so the box can say so; it is never "passed".
    d = _same(news=None)
    assert [u["check"] for u in d["unchecked"]] == ["news"]
    assert all(p.get("check") != "news" for p in d["passed"])


def test_missing_grow_today_gives_a_held_name_no_add():
    d = _decide(book=_held_book(grow=None))
    assert d["offer_size"] is False and d["held_add"]["state"] == "unknown"


def test_epoch_mismatch_gives_a_held_name_no_add():
    d = _decide(book=_held_book(), epoch=EPOCH + 1)
    assert d["offer_size"] is False and d["held_add"]["state"] == "unknown"
    assert _decide(book=_held_book(), epoch=EPOCH)["offer_size"] is True


def test_memo_from_another_day_gives_a_held_name_no_add():
    d = _decide(book=_held_book(memo=_memo(date=TODAY - datetime.timedelta(days=1))))
    assert d["offer_size"] is False and d["held_add"]["state"] == "unknown"


def test_a_missing_memo_gives_a_held_name_no_add():
    d = _decide(book=_held_book(memo=None))
    assert d["offer_size"] is False and d["held_add"]["state"] == "unknown"


def test_unread_book_beta_holds_a_high_beta_buy():
    d = _decide(bundle=_bundle(beta=TICKER_BETA_CRITICAL + _EPS),
                book=_book(beta_fit={"portfolio_beta": None, "fit_state": READY}))
    assert d["offer_size"] is False and d["hold"]["check"].startswith("fit_")


# ═══════════════════════ the helpers ═══════════════════════════════════════════════
def test_ticker_inputs_returns_the_sector_context_and_news(monkeypatch):
    monkeypatch.setattr(bd.sector_fit, "sector_gate_context", lambda t, s, p: _sctx())
    monkeypatch.setattr(bd, "curate_news_items", lambda d: GOOD_NEWS)
    out = bd.ticker_inputs(TICKER, _bundle(), None)
    assert out == {"sctx": _sctx(), "news_items": GOOD_NEWS}


def test_a_failed_sector_read_keeps_the_news_and_says_error(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(bd.sector_fit, "sector_gate_context", boom)
    monkeypatch.setattr(bd, "curate_news_items", lambda d: GOOD_NEWS)
    out = bd.ticker_inputs(TICKER, _bundle(), None)
    assert out["sctx"] == {"sector": None, "classified": False, "error": True}
    assert out["news_items"] == GOOD_NEWS


def test_a_failed_news_read_is_none_and_keeps_the_sector(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(bd.sector_fit, "sector_gate_context", lambda t, s, p: _sctx())
    monkeypatch.setattr(bd, "curate_news_items", boom)
    out = bd.ticker_inputs(TICKER, _bundle(), None)
    assert out["news_items"] is None and out["sctx"] == _sctx()


def test_a_malformed_bundle_never_raises_in_ticker_inputs():
    out = bd.ticker_inputs(TICKER, None, None)
    assert out["sctx"]["error"] is True and out["news_items"] is None


def test_needs_run_ctx_only_for_a_not_held_buy():
    held = {TICKER}
    assert bd.needs_run_ctx({TICKER: _bundle("Buy")}, set()) is True
    assert bd.needs_run_ctx({TICKER: _bundle("Strong Buy")}, set()) is True
    assert bd.needs_run_ctx({TICKER: _bundle("Buy")}, held) is False
    assert bd.needs_run_ctx({TICKER: _bundle("Hold")}, set()) is False
    assert bd.needs_run_ctx({TICKER: {}}, set()) is False
    assert bd.needs_run_ctx({TICKER: _etf_bundle("Buy")}, set()) is True
    assert bd.needs_run_ctx({"A": _bundle("Hold"), "B": _bundle("Buy")}, set()) is True
    assert bd.needs_run_ctx({}, set()) is False


def test_needs_run_ctx_builds_the_context_when_a_bundle_is_malformed():
    assert bd.needs_run_ctx({TICKER: {"rec": None, "etf_rec": None}}, set()) is True


# ═══════════════════════ wiring (AST): app.py never imports a test ══════════════════
def _attr_calls(tree, attr, base=None):
    out = []
    for n in ast.walk(tree):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr == attr
                and (base is None or (isinstance(n.func.value, ast.Name)
                                      and n.func.value.id == base))):
            out.append(n)
    return out


def test_app_calls_the_shared_decision_the_named_number_of_times():
    tree = shared_tree(_APP)
    assert len(_attr_calls(tree, "decide", "buy_decision")) == APP_DECIDE_CALLS
    assert len(_attr_calls(tree, "ticker_inputs", "buy_decision")) == APP_DECIDE_CALLS
    assert len(_attr_calls(tree, "needs_run_ctx", "buy_decision")) >= 1


def test_app_no_longer_runs_the_five_steps_itself():
    tree = shared_tree(_APP)
    for attr, base in (("analysis_entry_decision", None),
                       ("analysis_offer_held_add", None),
                       ("analysis_holdings_unknown", None),
                       ("analysis_sold_today", None),
                       ("apply", "analysis_fit_hold")):
        assert not _attr_calls(tree, attr, base), f"{base or ''}.{attr}"
    # the Rebalancer's own read of the add verdict is the one that stays
    assert len(_attr_calls(tree, "held_add_verdict", "_sizing_path")) == APP_HELD_ADD_VERDICT_CALLS


def test_buy_decision_holds_each_of_the_five_steps_once_in_order():
    src = _BD_PATH.read_text(encoding="utf-8")
    steps = ("_entry_elig.analysis_entry_decision(", "_sizing_path.analysis_holdings_unknown(",
             "verdict = held_add_for(", "journal_read.analysis_sold_today(",
             "analysis_fit_hold.apply(")
    pos = [src.index(s) for s in steps]
    assert pos == sorted(pos)
    # batch 1b C1b: the verdict read itself lives in `held_add_for` (the drill-down's Add button
    # reads the same one); `decide` is its only caller in this module
    assert src.count("_sizing_path.held_add_verdict(") == 1
    assert src.count("held_add_for(") == 2      # the def and decide's one call
    assert src.count("_sizing_path.analysis_offer_held_add(") == 1
    assert src.count("analysis_fit_hold.apply(") == 1


def test_buy_decision_is_pure_no_streamlit_and_no_threshold_literal():
    src = _BD_PATH.read_text(encoding="utf-8")
    tree = ast.parse(src)
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module:
            mods.add(n.module.split(".")[0])
    assert "streamlit" not in mods
    nums = [n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, (int, float))
            and not isinstance(n.value, bool)]
    assert nums == []


def test_app_helpers_sit_between_trend_state_now_and_home():
    src = _APP.read_text(encoding="utf-8")
    i_trend = src.index("def _trend_state_now() -> dict:")
    i_book = src.index("def _buy_book_inputs() -> dict:")
    i_ctx = src.index("def _buy_check_run_ctx(need_ctx, pdf) -> dict:")
    i_home = src.index('\nif page == "🏠 Home":')
    i_analysis = src.index('elif page == "📈 Analysis":')
    assert i_trend < i_book < i_ctx < i_home < i_analysis
    # the Analysis page reads through them and never assigns the sold set itself
    page = src[i_analysis:]
    assert "_buy_book_inputs()" in page and "_buy_check_run_ctx(_an_need_ctx, _an_pdf)" in page


# ═══════════════════════ C1b: the Research box view ═════════════════════════════════
_BANNED = ("Normal Entry Conditions", "Avoid Chasing", "Wait for Pullback", "Potential Entry",
           "may wait", "score ≥", "score >=", "Add to position if")


def _banned_in(text):
    low = str(text).lower()
    return [b for b in _BANNED if b.lower() in low]


# Batch 1e C2: a not-held Buy reads Research's own `size` (buy_size), not the budget cache. This
# one stands for "Buy today": a sized F-255 ask and a plan row with a whole share. The rooms and
# causes behind a "Not a buy today" are tested against the REAL plan in tests/test_buy_size.py.
SIZE_OK = {"ask": {"held": False, "ps": {"shares": 5}, "size_res": None, "no_size_reason": None,
                   "ask": {"ticker": "NEWT", "composite": 77.0, "price": 100.0,
                           "ps": {"shares": 5}}},
           "plan": {"state": "ok", "reason": None, "summary": {"left": 1000.0},
                    "results": {"NEWT": {"status": "passthrough", "ps": {"shares": 5},
                                         "note": None}}},
           "portfolio_value": 14000.0, "net_capital": 10000.0}
ROOM = {"state": "ok", "reason": None, "called_by": None}
CALLED = {"state": "called", "reason": "net capital is at or below zero", "called_by": None}
LEVERAGE = {"state": "called", "reason": "account leverage is at or above your limit",
            "called_by": "leverage", "leverage": 2.6, "leverage_max": 2.25,
            "basis_source": "journal"}


def _rv(d, sells=frozenset(), reduce=False, **kw):
    """`research_view` for decision `d`, with the act note built the way the page builds it
    (the Research box's own surface), room left in today's budget and no breached stop."""
    held = isinstance(d, dict) and d.get("held") is True
    note = asm.analysis_plan_note(TICKER, bd.plan_kind(d), sells, held=held, reduce_call=reduce,
                                  surface="research")
    args = dict(ticker=TICKER, act_note=note, sells_checked=sells is not None,
                reduce_call=reduce, tone_state=FLAT, home_state=ee.HOME_NOT_TODAY,
                trend_state=CLEAR_S, built_at="10:00", budget=ROOM, stop_breached=False,
                size=SIZE_OK)
    args.update(kw)
    return bd.research_view(d, **args)


def _keys(v):
    assert set(v) == {"badge", "tone", "title", "body", "source", "caption", "by"}
    assert v["tone"] in ("green", "amber", "grey", "red")
    assert v["by"] in bd.VIEW_BY      # A8 C1-a: every view names the branch that made it
    return v


# ── the guard test cannot pass vacuously ──
def test_the_banned_phrase_finder_does_fire():
    assert _banned_in("Wait for Pullback") == ["Wait for Pullback"]
    assert _banned_in("add if score ≥ 65") == ["score ≥"]
    assert _banned_in("Not a buy") == []


# ── case 1: the decision is unusable ──
def test_view_crash_decision_is_no_decision():
    d = bd.decide(ticker=TICKER, bundle=None, sctx=None, news_items=None, book=None,
                  run=None, today=TODAY, now_et=NOW, epoch=EPOCH)
    v = _keys(_rv(d))
    assert v["badge"] == "No decision" and v["tone"] == "grey"
    assert v["title"] == "No decision — the buy check couldn't run"
    assert v["body"] == "No buy or add call until it can run; reload the page to retry."


@pytest.mark.parametrize("bad", [None, "x", 5, []])
def test_view_a_non_dict_decision_is_the_crash_view(bad):
    v = _keys(bd.research_view(bad, ticker=TICKER, act_note={}, sells_checked=True,
                               reduce_call=False, tone_state=None, home_state=None,
                               trend_state=None, built_at=None, budget=ROOM,
                               stop_breached=False, size=None))
    assert v["title"] == "No decision — the buy check couldn't run"


def test_view_never_raises_when_a_helper_raises(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(bd._sizing_path, "add_call_box", boom)
    v = _keys(_rv(_decide(book=_held_book())))
    assert v["title"] == "No decision — the buy check couldn't run"


# ── case 2: a held name Act Today sells ──
def test_view_held_name_sold_by_act_today_states_that_call_and_no_add():
    d = _decide(book=_held_book())
    v = _keys(_rv(d, sells={TICKER}))
    assert v["badge"] == "Act Today sells" and v["tone"] == "red"
    assert v["title"] == (f"🏠 {TICKER} has a sell in today's Act Today call; the size is on "
                          "its Act Today card below. Follow that call first.")
    assert "Add today" not in v["badge"] and v["body"] == ""
    # the box sits on Home: it never points to Home, "this page" or an exit plan
    for verdict_label in ("Buy", "Hold", "Sell"):
        t = _rv(_decide(bundle=_bundle(verdict_label), book=_held_book()),
                sells={TICKER})["title"]
        assert "see 🏠 Home" not in t and "this page" not in t and "exit plan" not in t
        assert "add-on" not in t and "hold only" not in t


def test_view_act_today_sell_comes_before_withheld_and_holdings_unknown():
    d = _decide(bundle={}, book=_held_book())
    assert _rv(d, sells={TICKER})["badge"] == "Act Today sells"


def test_view_a_sell_on_a_name_not_held_is_not_this_banner():
    v = _rv(_decide(), sells={TICKER})
    assert v["badge"] == "Buy today"


# ── case 3: withheld ──
def test_view_withheld_not_held():
    v = _keys(_rv(_decide(bundle={})))
    assert (v["badge"], v["tone"]) == ("No decision", "grey")
    assert v["title"] == "No decision — verdict withheld"
    assert v["body"] == ("The composite couldn't be measured, so there is no buy or add call; "
                         "the Signal line below says why.")


def test_view_withheld_held_reads_no_add_decision():
    v = _keys(_rv(_decide(bundle={}, book=_held_book())))
    assert v["badge"] == "No add decision" and v["title"] == "No decision — verdict withheld"


# ── cases 4 / 5: holdings unknown, unpriced ──
def test_view_holdings_unknown():
    v = _keys(_rv(_decide(book=_book(holdings_state="unknown"))))
    assert (v["badge"], v["tone"]) == ("No decision", "grey")
    assert v["title"] == "No decision — your holdings couldn't be checked this session"
    assert v["body"] == "A name you hold would read as new, so no buy or add call is made."


def test_view_unpriced_holding_carries_the_note():
    d = _decide(book=_book(unpriced={TICKER}))
    v = _keys(_rv(d))
    assert v["badge"] == "No decision"
    assert v["title"] == "No decision — " + d["holdings_note"]
    assert "couldn't be priced" in v["title"]


# ── case 6: a held name under an open Reduce/Exit call ──
def test_view_held_with_a_reduce_call_is_no_add():
    d = _decide(book=_held_book())
    v = _keys(_rv(d, sells=frozenset(), reduce=True))
    assert (v["badge"], v["tone"]) == ("No add today", "amber")
    assert v["title"] == f"No add today — {TICKER} has an open Reduce/Exit call."
    # even when the verified sells could not be read (the raw reduce check still fires)
    assert _rv(d, sells=None, reduce=True)["badge"] == "No add today"


# ── case 7: a held name's add states (Grow Today's call, relayed) ──
@pytest.mark.parametrize("grow,badge,tone,title", [
    (_ADD, "Add today", "green", "➕ Add — Grow Today's call today"),
    (_PAUSED, "Add paused", "amber", "➕ Add — paused in Grow Today today"),
    (_NOT_CALLED, "No add today", "grey", "➕ No add call today"),
    (None, "No add decision", "grey", "➕ Add call not available"),
])
def test_view_held_add_states_relay_grow_todays_call(grow, badge, tone, title):
    v = _keys(_rv(_decide(book=_held_book(grow=grow))))
    assert (v["badge"], v["tone"], v["title"]) == (badge, tone, title)


def test_view_held_add_points_at_the_grow_today_card_and_says_when_it_was_built():
    v = _rv(_decide(book=_held_book()))
    assert v["body"] == "The size is on its 🏠 Grow Today card below."
    assert "built 10:00 ET" in v["source"] and "composite there 80" in v["source"]
    assert v["caption"] is None


def test_view_held_add_says_when_todays_sells_could_not_be_checked():
    v = _rv(_decide(book=_held_book()), sells=None)
    assert v["caption"] == f"⚪ Today's Act Today call couldn't be checked for {TICKER}."
    assert v["badge"] == "Add today"        # the call itself is Grow Today's, shown as is


def test_view_held_buy_the_trend_holds_is_not_an_add():
    d = _decide(book=_held_book(), run=_run(trend=HOLD_S))
    assert d["trend_held"] is True
    v = _keys(_rv(d, trend_state=HOLD_S))
    assert (v["badge"], v["tone"]) == ("Not an add today", "amber")
    assert v["title"].startswith("Not an add today — held:")
    assert v["badge"] != "Add today"


# ── case 8: not held, not a Buy ──
def test_not_a_buy_line_is_the_one_sentence():
    assert bd.not_a_buy_line("Hold") == (
        "Not a buy — the verdict is Hold; the app enters only on a Buy or Strong Buy.")


@pytest.mark.parametrize("label", ["Hold", "Sell", "Strong Sell"])
def test_view_not_held_non_buy_is_not_a_buy(label):
    v = _keys(_rv(_decide(bundle=_bundle(label))))
    assert (v["badge"], v["tone"]) == ("Not a buy", "grey")
    assert v["title"] == bd.not_a_buy_line(label) and v["body"] == ""


def test_view_etf_reads_the_etf_label():
    v = _rv(_decide(bundle=_etf_bundle("Hold")))
    assert v["badge"] == "Not a buy" and "the verdict is Hold" in v["title"]
    assert _rv(_decide(bundle=_etf_bundle("Buy")))["badge"] == "Buy today"


# ── case 9: not held, the checks pass ──
def test_view_not_held_buy_that_passes_is_buy_today_without_a_size():
    v = _keys(_rv(_decide()))
    assert (v["badge"], v["tone"]) == ("Buy today", "green")
    assert v["title"] == "✅ Buy today — the entry checks pass"
    assert v["body"] == (f"Share count: ▶ Analyze {TICKER} "
                         "(it sizes against today's new-position budget).")
    assert v["caption"] is None
    assert "shares" not in v["body"].replace("Share count", "")     # never a number here


def test_view_buy_today_names_what_was_not_checked():
    d = _decide(news=None)
    assert [u["check"] for u in d["unchecked"]] == ["news"]
    v = _rv(d)
    assert v["badge"] == "Buy today"
    assert v["body"].endswith(f" Not checked: {d['unchecked'][0]['why']}.")


def test_view_buy_today_for_strong_buy():
    assert _rv(_decide(bundle=_bundle("Strong Buy")))["badge"] == "Buy today"


# ── case 10: not held, held back ──
@pytest.mark.parametrize("kw", [
    {"run": _run(tone=BEAR)}, {"news": NEG_NEWS}, {"run": _run(trend=HOLD_S)},
    {"sctx": _sctx(weight=SECTOR_CEILING)}, {"run": _run(sold={TICKER})},
])
def test_view_held_back_buy_is_the_hold_banner_verbatim(kw):
    d = _decide(**kw)
    want = ee.analysis_hold_banner(d, FLAT, ee.HOME_NOT_TODAY, HOLD_S)
    assert want is not None
    v = _keys(_rv(d, tone_state=FLAT, home_state=ee.HOME_NOT_TODAY, trend_state=HOLD_S))
    assert (v["badge"], v["tone"]) == ("Not an entry today", "amber")
    assert (v["title"], v["body"], v["source"]) == (want["title"], want["body"], want["source"])


def test_view_trend_hold_carries_the_trend_source_line():
    v = _rv(_decide(run=_run(trend=HOLD_S)), trend_state=HOLD_S)
    assert v["source"] and v["badge"] == "Not an entry today"


def test_view_a_crashed_entry_check_is_the_banner_not_a_buy():
    run = _run()
    run["run_ctx"] = None
    v = _rv(_decide(run=run))
    assert v["badge"] == "Not an entry today"
    assert v["title"] == "Not an entry today — the entry check couldn't run"


def test_view_held_back_with_no_banner_is_no_decision_with_the_reason():
    d = {"basis": "equity", "label": "Buy", "held": False, "unpriced": False,
         "offer_size": False, "entry_checked": False, "reason_if_no_size": "no reading today"}
    v = _keys(_rv(d))
    assert (v["badge"], v["tone"]) == ("No decision", "grey")
    assert v["title"] == "No decision — no reading today"


# ── Option B C1b review: today's new-position budget gates "Buy today" / "Add today" ──
LEVERAGE_WHY = "account leverage is at or above your 2.25× limit"


def test_budget_fixtures_match_the_published_cache_shape():
    # the keys the gate reads are the ones budget_view.postpass publishes
    from stock_analyzer import budget_view as bv
    assert bv.leverage_banner(LEVERAGE) is not None
    assert bv.leverage_banner(CALLED) is None and bv.leverage_banner(ROOM) is None


def test_budget_room_left_changes_nothing():
    v = _keys(_rv(_decide(), budget=ROOM))
    assert (v["badge"], v["tone"]) == ("Buy today", "green")
    assert v["title"] == "✅ Buy today — the entry checks pass"
    assert v["body"].startswith(f"Share count: ▶ Analyze {TICKER} ")
    a = _keys(_rv(_decide(book=_held_book()), budget=ROOM))
    assert (a["badge"], a["tone"]) == ("Add today", "green")
    assert a["title"] == "➕ Add — Grow Today's call today"


def test_a_not_held_buy_reads_its_own_size_not_the_budget_cache():
    # Batch 1e C2 (owner Q5 = B): the budget cache gates a held ADD only. A not-held Buy is
    # "Buy today" iff Research's own sizing (buy_size.research_gate over Analysis's plan) says
    # so; the called / leverage / spent wordings for it are tested in tests/test_buy_size.py.
    for bud in (None, CALLED, LEVERAGE, ROOM, _bud(_PLAIN), _bud(None, left=0.0)):
        v = _keys(_rv(_decide(), budget=bud))
        assert (v["badge"], v["tone"]) == ("Buy today", "green")


def test_budget_called_held_is_no_add_today():
    v = _keys(_rv(_decide(book=_held_book()), budget=CALLED))
    assert (v["badge"], v["tone"]) == ("No add today", "amber")
    assert v["title"] == "No add today — net capital is at or below zero"
    assert v["badge"] != "Add today"


def test_budget_called_without_a_reason_reads_the_budgets_own_called_reason():
    from stock_analyzer import daily_budget as db_
    bare = {"state": "called", "called_by": None}
    assert _rv(_decide(book=_held_book()), budget=bare)["title"] == (
        f"No add today — {db_.CALLED_REASON}")


def test_budget_leverage_limit_reads_the_leverage_text_not_net_capital():
    h = _keys(_rv(_decide(book=_held_book()), budget=LEVERAGE))
    assert (h["badge"], h["tone"]) == ("No add today", "amber")
    assert h["title"] == f"No add today — {LEVERAGE_WHY}"


@pytest.mark.parametrize("bad", [None, "x", 5, [], {}, {"state": "unknown"},
                                 {"state": None}])
def test_budget_unreadable_is_no_decision_not_a_buy(bad):
    h = _keys(_rv(_decide(book=_held_book()), budget=bad))
    assert (h["badge"], h["tone"]) == ("No add decision", "grey")
    assert h["title"] == "No decision — today's new-position budget couldn't be checked"


def test_a_not_held_buy_with_no_size_is_no_decision_never_buy_today():
    v = _keys(_rv(_decide(), size=None))
    assert (v["badge"], v["tone"]) == ("No decision", "grey")
    assert v["title"] == "No decision — today's new-position budget couldn't be checked"
    assert v["body"] == "" and "Buy today" not in v["title"]


def test_a_held_add_ignores_size_and_still_reads_the_budget():
    # the held leg is unchanged: a missing / garbage `size` changes nothing, the budget gates it
    for size in (None, "x", SIZE_OK):
        assert _rv(_decide(book=_held_book()), budget=ROOM, size=size)["badge"] == "Add today"
        h = _rv(_decide(book=_held_book()), budget=CALLED, size=size)
        assert (h["badge"], h["title"]) == ("No add today",
                                            "No add today — net capital is at or below zero")


def test_the_not_held_view_is_the_research_gates_view(monkeypatch):
    seen = {}
    gate = {"badge": "Not a buy today", "tone": "amber", "title": "T", "body": "B",
            "source": None, "caption": None}

    def fake(size, t):
        seen["args"] = (size, t)
        return gate
    monkeypatch.setattr(bd.buy_size, "research_gate", fake)
    sz = {"marker": 1}
    # A8 C1-a: the view is a copy of the gate's own, plus the branch it came from
    got = _rv(_decide(), size=sz, ticker=f" {TICKER.lower()} ")
    assert got == {**gate, "by": "size"} and got is not gate and "by" not in gate
    assert seen["args"] == (sz, TICKER)


def test_budget_gates_only_the_buy_and_add_calls():
    # every earlier case reads the same whatever the budget says
    for bud in (None, CALLED, LEVERAGE, ROOM):
        assert _rv(_decide(bundle={}), budget=bud)["title"] == "No decision — verdict withheld"
        assert _rv(_decide(bundle=_bundle("Hold")), budget=bud)["badge"] == "Not a buy"
        assert _rv(_decide(book=_book(holdings_state="unknown")),
                   budget=bud)["title"].startswith("No decision — your holdings")
        assert _rv(_decide(book=_book(unpriced={TICKER})),
                   budget=bud)["badge"] == "No decision"
        assert _rv(_decide(book=_held_book()), sells={TICKER}, budget=bud)["badge"] == "Act Today sells"
        assert _rv(_decide(book=_held_book()), reduce=True, budget=bud)["title"] == (
            f"No add today — {TICKER} has an open Reduce/Exit call.")
        held_back = _rv(_decide(run=_run(tone=BEAR)), tone_state=BEAR, budget=bud)
        assert held_back["badge"] == "Not an entry today"
        trend = _rv(_decide(book=_held_book(), run=_run(trend=HOLD_S)),
                    trend_state=HOLD_S, budget=bud)
        assert trend["badge"] == "Not an add today"
    # a crashed decision stays the crash view
    d = bd.decide(ticker=TICKER, bundle=None, sctx=None, news_items=None, book=None,
                  run=None, today=TODAY, now_et=NOW, epoch=EPOCH)
    assert _rv(d, budget=CALLED)["title"] == "No decision — the buy check couldn't run"


@pytest.mark.parametrize("grow,badge", [(_PAUSED, "Add paused"), (_NOT_CALLED, "No add today"),
                                        (None, "No add decision")])
def test_budget_does_not_rewrite_grow_todays_other_add_states(grow, badge):
    for bud in (None, CALLED, LEVERAGE):
        assert _rv(_decide(book=_held_book(grow=grow)), budget=bud)["badge"] == badge


def test_budget_gate_on_an_add_keeps_the_act_today_unchecked_caption():
    v = _rv(_decide(book=_held_book()), sells=None, budget=CALLED)
    assert v["badge"] == "No add today"
    assert v["caption"] == f"⚪ Today's Act Today call couldn't be checked for {TICKER}."


# ── Option B C1b review 2: the name's OWN budget entry and a spent whole budget ──
from stock_analyzer import daily_budget as _db  # noqa: E402


def _ent(status, **extra):
    """A `daily_budget.allocate` per_ticker entry (the keys `_entry` writes)."""
    return {"status": status, "shares": None, "dollars": None, "uncapped_shares": None,
            "reason": None, **extra}


def _bud(ent=None, left=100.0, key=None, state="ok"):
    per = {} if ent is None else {(key or TICKER): ent}
    return {"state": state, "left": left, "per_ticker": per, "called_by": None,
            "reason": None}


_PLAIN = _ent(_db.BUDGET_EXHAUSTED)
_RELEASED = _ent(_db.BUDGET_EXHAUSTED, exhausted_by=_db.EXHAUSTED_BY_RELEASED,
                 released_at="2026-12-18T15:00:00+00:00")
_FLOOR = _ent(_db.BUDGET_EXHAUSTED, exhausted_by=_db.EXHAUSTED_BY_FLOOR, floor_shares=2,
              uncapped_shares=10)
_USED_UP = "today's new-position budget is used up"


def _cases():
    from stock_analyzer import hold_reasons as hr
    return [("plain", _PLAIN, _USED_UP),
            ("released", _RELEASED, hr.released_unsized_why()),
            ("floor", _FLOOR, hr.floor_unsized_why())]


@pytest.mark.parametrize("name", ["plain", "released", "floor"])
def test_own_exhausted_entry_is_no_add(name):
    ent, why = {n: (e, w) for n, e, w in _cases()}[name]
    hv = _keys(_rv(_decide(book=_held_book()), budget=_bud(ent)))
    assert (hv["badge"], hv["tone"]) == ("No add today", "amber")
    assert hv["title"] == f"No add today — {why}"


def test_the_own_entry_wording_is_the_grow_today_cards_own_reason():
    from stock_analyzer import budget_view as bv
    for _n, ent, why in _cases():
        assert bv.unsized_reason(_db.apply_to_sizing({"shares": 5}, ent)) == why


def test_own_exhausted_entry_beats_room_left_and_the_whole_budget_check():
    held = _decide(book=_held_book())
    assert _rv(held, budget=_bud(_PLAIN, left=9999.0))["badge"] == "No add today"
    assert _rv(held, budget=_bud(_PLAIN, left=None))["badge"] == "No add today"


def test_the_entry_reason_is_used_when_it_is_present():
    ent = _ent(_db.BUDGET_EXHAUSTED, reason="a stated reason")
    assert _rv(_decide(book=_held_book()),
               budget=_bud(ent))["title"] == "No add today — a stated reason"


@pytest.mark.parametrize("key", [TICKER, TICKER.lower()])
def test_the_entry_is_read_by_the_upper_case_ticker(key):
    d = _decide(book=_held_book())
    v = _rv(d, budget=_bud(_PLAIN, key=key), ticker=f" {TICKER.lower()} ")
    # per_ticker is keyed upper-case by allocate; a lower-case key is simply not that entry
    assert v["badge"] == ("No add today" if key == TICKER else "Add today")


def test_own_unknown_entry_is_no_decision():
    ent = _ent(_db.BUDGET_UNKNOWN, reason="no usable price")
    h = _keys(_rv(_decide(book=_held_book()), budget=_bud(ent)))
    assert (h["badge"], h["tone"]) == ("No add decision", "grey")
    bare = _rv(_decide(book=_held_book()), budget=_bud(_ent(_db.BUDGET_UNKNOWN)))
    assert bare["title"] == "No decision — today's new-position budget couldn't be checked"


@pytest.mark.parametrize("status", [_db.SIZED, _db.BUDGET_PARTIAL, _db.BUDGET_RESERVED])
def test_own_sized_entry_keeps_buy_and_add_even_when_the_budget_is_spent(status):
    for left in (100.0, 0.0):
        assert _rv(_decide(), budget=_bud(_ent(status), left=left))["badge"] == "Buy today"
        assert _rv(_decide(book=_held_book()),
                   budget=_bud(_ent(status), left=left))["badge"] == "Add today"


def test_passthrough_entry_or_no_entry_falls_through_to_the_whole_budget():
    held = _decide(book=_held_book())
    for bud in (_bud(_ent(_db.PASSTHROUGH)), _bud(None)):
        assert _rv(held, budget={**bud, "left": 100.0})["badge"] == "Add today"
        spent = _rv(held, budget={**bud, "left": 0.0})
        assert spent["title"] == f"No add today — {_USED_UP}"


@pytest.mark.parametrize("left", [0.0, -1.0])
def test_a_spent_whole_budget_is_used_up(left):
    h = _keys(_rv(_decide(book=_held_book()), budget=_bud(None, left=left)))
    assert (h["badge"], h["tone"], h["title"]) == ("No add today", "amber",
                                                   f"No add today — {_USED_UP}")


@pytest.mark.parametrize("left", [None, float("nan"), float("inf"), True, "x", 0.01, 5])
def test_an_unreadable_or_positive_left_is_no_gate(left):
    assert _rv(_decide(), budget=_bud(None, left=left))["badge"] == "Buy today"
    assert _rv(_decide(book=_held_book()), budget=_bud(None, left=left))["badge"] == "Add today"


def test_called_and_unreadable_still_beat_the_per_ticker_entry():
    sized = _ent(_db.SIZED)
    c = {**_bud(sized), "state": "called", "reason": "net capital is at or below zero"}
    held = _decide(book=_held_book())
    assert _rv(held, budget=c)["title"] == "No add today — net capital is at or below zero"
    assert _rv(held, budget=_bud(sized, state="unknown"))["badge"] == "No add decision"
    assert _rv(held, budget=None)["badge"] == "No add decision"


def test_per_ticker_gate_reads_only_the_buy_and_add_branches():
    for bud in (_bud(_PLAIN), _bud(_RELEASED), _bud(_FLOOR), _bud(None, left=0.0),
                _bud(_ent(_db.BUDGET_UNKNOWN))):
        assert _rv(_decide(bundle={}), budget=bud)["title"] == "No decision — verdict withheld"
        assert _rv(_decide(bundle=_bundle("Hold")), budget=bud)["badge"] == "Not a buy"
        assert _rv(_decide(book=_held_book()), sells={TICKER}, budget=bud)["badge"] == "Act Today sells"
        assert _rv(_decide(book=_held_book()), reduce=True, budget=bud)["title"] == (
            f"No add today — {TICKER} has an open Reduce/Exit call.")
        assert _rv(_decide(book=_held_book()), stop_breached=True,
                   budget=bud)["title"] == "No add today — the stop is breached"
        assert _rv(_decide(run=_run(tone=BEAR)), tone_state=BEAR,
                   budget=bud)["badge"] == "Not an entry today"
        assert _rv(_decide(book=_book(unpriced={TICKER})), budget=bud)["badge"] == "No decision"
        assert _rv(_decide(book=_book(holdings_state="unknown")),
                   budget=bud)["title"].startswith("No decision — your holdings")
        assert _rv(_decide(book=_held_book(), run=_run(trend=HOLD_S)),
                   trend_state=HOLD_S, budget=bud)["badge"] == "Not an add today"
        for grow, badge in ((_PAUSED, "Add paused"), (_NOT_CALLED, "No add today"),
                            (None, "No add decision")):
            assert _rv(_decide(book=_held_book(grow=grow)), budget=bud)["badge"] == badge


def test_real_allocate_output_gates_the_box():
    """The shapes `daily_budget.allocate` really writes, end to end."""
    cand = {"ticker": TICKER, "sizing": {"shares": 10}, "price": 50.0, "composite": 80}
    ok = {"state": "ok", "basis": 100.0, "leverage_room": 1e9}
    held = _decide(book=_held_book())
    tiny = _db.allocate(ok, {}, {}, [cand])            # a share doesn't fit the budget
    assert _rv(held, budget=tiny)["title"] == f"No add today — {_USED_UP}"
    rel = _db.allocate({"state": "ok", "basis": 1000.0, "leverage_room": 1e9}, {},
                       {TICKER: {"dollars": 100, "released_at": "2026-12-18T15:00:00+00:00"}},
                       [cand])
    assert _rv(held, budget=rel)["title"].endswith(
        "you marked it Not buying today")
    flo = _db.allocate({"state": "ok", "basis": 1000.0, "leverage_room": 1e9}, {"ZZZ": 300.0}, {}, [cand])
    assert flo["per_ticker"][TICKER]["exhausted_by"] == _db.EXHAUSTED_BY_FLOOR
    assert _rv(held, budget=flo)["title"].startswith("No add today — what's left")
    c2 = [dict(cand, ticker="BBB", composite=70), dict(cand, composite=80)]
    two = _db.allocate({"state": "ok", "basis": 1000.0, "leverage_room": 1e9}, {}, {}, c2)
    assert two["left"] == 0.0 and two["per_ticker"][TICKER]["status"] == _db.BUDGET_PARTIAL
    assert _rv(held, budget=two)["badge"] == "Add today"
    assert _rv(held, budget=two, ticker="BBB")["badge"] == "No add today"


def test_no_room_left_helper():
    from stock_analyzer import budget_view as bv
    assert bv.no_room_left({"state": "ok", "left": 0.0}) is True
    assert bv.no_room_left({"state": "ok", "left": 1.0}) is False
    assert bv.no_room_left({"state": "called", "left": 0.0}) is False
    assert bv.no_room_left(None) is False and bv.no_room_left({"state": "ok"}) is False


# ── Option B C1b review: a held name's breached stop is never an add ──
def test_breached_stop_on_a_held_add_is_no_add_today():
    v = _keys(_rv(_decide(book=_held_book()), stop_breached=True))
    assert (v["badge"], v["tone"]) == ("No add today", "amber")
    assert v["title"] == "No add today — the stop is breached"
    assert v["source"] is None and v["body"] == ""


@pytest.mark.parametrize("grow", [_ADD, _PAUSED, _NOT_CALLED, None])
def test_breached_stop_comes_before_every_add_state_and_the_budget(grow):
    for bud in (ROOM, None, CALLED, LEVERAGE):
        v = _rv(_decide(book=_held_book(grow=grow)), stop_breached=True, budget=bud)
        assert v["title"] == "No add today — the stop is breached"


def test_breached_stop_comes_after_act_sell_and_reduce_but_before_the_trend_hold():
    d = _decide(book=_held_book())
    assert _rv(d, sells={TICKER}, stop_breached=True)["badge"] == "Act Today sells"
    assert _rv(d, reduce=True, stop_breached=True)["title"] == (
        f"No add today — {TICKER} has an open Reduce/Exit call.")
    # Batch 1b C1b (BreachedHeldAddNoExitLine): a breached stop is stated before the trend hold,
    # so a trend-held held name with a breached stop never reads as only "held by the trend"
    th = _decide(book=_held_book(), run=_run(trend=HOLD_S))
    assert th.get("trend_held") is True
    t = _rv(th, trend_state=HOLD_S, stop_breached=True)
    assert (t["badge"], t["title"]) == ("No add today", "No add today — the stop is breached")
    assert t["tone"] == "amber"
    # not breached: the trend hold still reads
    assert _rv(th, trend_state=HOLD_S, stop_breached=False)["badge"] == "Not an add today"
    # and the Reduce/Exit check stays first, even on a trend-held breached name
    assert _rv(th, trend_state=HOLD_S, reduce=True, stop_breached=True)["title"] == (
        f"No add today — {TICKER} has an open Reduce/Exit call.")


@pytest.mark.parametrize("label", ["Hold", "Buy", "Strong Buy"])
@pytest.mark.parametrize("trend", [CLEAR_S, HOLD_S])
@pytest.mark.parametrize("breached", [True, False, None])
def test_held_label_x_breached_x_trend_held(label, trend, breached):
    d = _decide(bundle=_bundle(label), book=_held_book(), run=_run(trend=trend))
    v = _rv(d, trend_state=trend, stop_breached=breached)
    if breached is True:
        assert v["title"] == "No add today — the stop is breached"
    elif d.get("trend_held") is True:
        assert v["badge"] == "Not an add today"
    else:
        assert v["title"] != "No add today — the stop is breached"
        assert v["badge"] in ("Add today", "Add paused", "No add today", "No add decision")


def test_breached_stop_is_only_read_on_a_held_name():
    assert _rv(_decide(), stop_breached=True)["badge"] == "Buy today"
    assert _rv(_decide(bundle=_bundle("Hold")), stop_breached=True)["badge"] == "Not a buy"


def test_a_stop_that_is_not_breached_changes_nothing():
    for flag in (False, None):
        assert _rv(_decide(book=_held_book()), stop_breached=flag)["badge"] == "Add today"


# ── Option B C1b review: the Research box's Act Today wording ──
def test_research_surface_act_sell_line_per_verdict():
    for verdict in ("buy", "hold", "sell", "withheld"):
        n = asm.analysis_plan_note(TICKER, verdict, {TICKER}, held=True, surface="research")
        assert n["line"] == asm.RESEARCH_SELL_LINE.format(t=TICKER)
        assert (n["act_sell"], n["show_add"]) == (True, False)
    # the default surface is byte-identical to before
    a = asm.analysis_plan_note(TICKER, "buy", {TICKER}, held=True)
    assert a == asm.analysis_plan_note(TICKER, "buy", {TICKER}, held=True, surface="analysis")
    assert "see 🏠 Home for the size" in a["line"] and "this page's Buy rating" in a["line"]


def test_research_surface_leaves_the_silent_cases_silent_and_covered_blank():
    assert asm.analysis_plan_note(TICKER, "buy", {TICKER}, held=False, surface="research") == \
        asm.analysis_plan_note(TICKER, "buy", {TICKER}, held=False)
    assert asm.analysis_plan_note(TICKER, "buy", frozenset(), held=True, surface="research") == \
        asm.analysis_plan_note(TICKER, "buy", frozenset(), held=True)
    assert asm.analysis_plan_note(TICKER, "buy", None, held=True, surface="research") == \
        asm.analysis_plan_note(TICKER, "buy", None, held=True)
    assert asm.analysis_plan_note(TICKER, "buy", {TICKER}, held=True, covered=True,
                                  surface="research")["line"] is None


def test_research_sell_line_has_no_markup_or_dollar():
    line = asm.RESEARCH_SELL_LINE.format(t=TICKER)
    assert not any(c in line for c in "$<>") and "**" not in line


def test_the_fallback_line_in_the_view_is_the_research_wording():
    d = _decide(book=_held_book())
    v = bd.research_view(d, ticker=TICKER, act_note={"act_sell": True, "line": None},
                         sells_checked=True, reduce_call=False, tone_state=FLAT,
                         home_state=ee.HOME_NOT_TODAY, trend_state=CLEAR_S, built_at="10:00",
                         budget=ROOM, stop_breached=False, size=None)
    assert v["title"] == asm.RESEARCH_SELL_LINE.format(t=TICKER)


# ── absence: the retired advice never comes back through the box ──
def _every_view():
    out = []
    grows = (_ADD, _PAUSED, _NOT_CALLED, None)
    for g in grows:
        out.append(_rv(_decide(book=_held_book(grow=g))))
        out.append(_rv(_decide(book=_held_book(grow=g)), sells=None))
    out.append(_rv(_decide(book=_held_book()), sells={TICKER}))
    out.append(_rv(_decide(book=_held_book()), reduce=True))
    for label in ("Strong Buy", "Buy", "Hold", "Sell", "Strong Sell"):
        out.append(_rv(_decide(bundle=_bundle(label))))
    for kw in ({"run": _run(tone=BEAR)}, {"news": NEG_NEWS}, {"run": _run(trend=HOLD_S)},
               {"sctx": _sctx(weight=SECTOR_CEILING)}, {"news": None}, {"bundle": {}}):
        out.append(_rv(_decide(**kw), trend_state=HOLD_S))
    out.append(_rv(_decide(book=_book(unpriced={TICKER}))))
    out.append(_rv(_decide(book=_book(holdings_state="unknown"))))
    for bud in (None, CALLED, LEVERAGE):
        out.append(_rv(_decide(), budget=bud))
        out.append(_rv(_decide(book=_held_book()), budget=bud))
    out.append(_rv(_decide(), size=None))
    out.append(_rv(_decide(book=_held_book()), stop_breached=True))
    out.append(_rv(None))
    return out


def test_view_outputs_carry_none_of_the_retired_advice():
    views = _every_view()
    assert len(views) > 20
    for v in views:
        for field in ("badge", "title", "body", "source", "caption"):
            assert _banned_in(v[field] or "") == [], (field, v)


def test_buy_decision_source_carries_none_of_the_retired_advice():
    src = _BD_PATH.read_text(encoding="utf-8")
    assert _banned_in(src) == []


# ── plan_kind ──
@pytest.mark.parametrize("d,want", [
    ({"basis": "withheld", "label": None}, "withheld"),
    ({"basis": "equity", "label": "Sell"}, "sell"),
    ({"basis": "equity", "label": "Strong Sell"}, "sell"),
    ({"basis": "etf", "label": "Hold"}, "hold"),
    ({"basis": "equity", "label": "Buy"}, "buy"),
    ({"basis": "equity", "label": "Strong Buy"}, "buy"),
    (None, "buy"),
])
def test_plan_kind(d, want):
    assert bd.plan_kind(d) == want


# ── C1a review N3: the crash `decide` swallows is logged ──
def test_decide_logs_the_crash_it_swallows(caplog):
    with caplog.at_level(logging.ERROR, logger="stock_analyzer.buy_decision"):
        d = bd.decide(ticker=TICKER, bundle=_bundle(), sctx=_sctx(), news_items=GOOD_NEWS,
                      book=None, run=_run(), today=TODAY, now_et=NOW, epoch=EPOCH)
    assert d["decide_crashed"] is True
    recs = [r for r in caplog.records if r.name == "stock_analyzer.buy_decision"]
    assert len(recs) == 1
    assert recs[0].getMessage() == f"buy_decision.decide crashed for {TICKER}"
    assert recs[0].exc_info is not None


def test_a_clean_decision_logs_nothing(caplog):
    with caplog.at_level(logging.DEBUG, logger="stock_analyzer.buy_decision"):
        _decide()
    assert not [r for r in caplog.records if r.name == "stock_analyzer.buy_decision"]


# ── C1a review N2: a held name's crashed check is an add check ──
def test_a_held_names_crash_banner_says_add(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(bd._sizing_path, "held_add_verdict", boom)
    d = _decide(book=_held_book())
    assert d["decide_crashed"] is True and d["held"] is True
    banner = ee.analysis_hold_banner(d)
    assert banner["title"] == "Not an add today — the add check couldn't run"
    assert "no size is offered" in banner["body"]


def test_a_not_held_crash_banner_still_says_entry(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(bd.analysis_fit_hold, "apply", boom)
    d = _decide()
    assert d["decide_crashed"] is True and d["held"] is False
    assert ee.analysis_hold_banner(d)["title"] == "Not an entry today — the entry check couldn't run"
    # a crash before the book was read leaves `held` unknown: also the entry wording
    unknown = bd.decide(ticker=TICKER, bundle=_bundle(), sctx=_sctx(), news_items=GOOD_NEWS,
                        book=None, run=_run(), today=TODAY, now_et=NOW, epoch=EPOCH)
    assert unknown["held"] is None
    assert ee.analysis_hold_banner(unknown)["title"].startswith("Not an entry today")


# ═══════════════════════ C1b wiring (AST / source): the Research block ═══════════════
def _research_block():
    src = _APP.read_text(encoding="utf-8")
    a = src.index("# ── Quick Research — label · input · button on one row")
    b = src.index("# ── Grow Today (before Act Today on bull days")
    assert a < b
    return src[a:b]


def _view_inputs_helper():
    """`_decision_view_inputs` (batch 1b C1a): the act note, the verified sells, the Reduce/Exit
    read and the stop-breach test, moved out of the Research block so 📈 Analysis reads them the
    same way."""
    src = _APP.read_text(encoding="utf-8")
    a = src.index("def _decision_view_inputs(")
    return src[a:src.index("\ndef ", a + 10)]


def _relay_helper():
    """`_relay_buy_view` (batch 1b C3b): the one assembly of the per-ticker buy / add call that
    🏠 Research (and later the Scanner and Catalyst Watch) calls."""
    src = _APP.read_text(encoding="utf-8")
    a = src.index("def _relay_buy_view(")
    return src[a:src.index("\ndef ", a + 10)]


def test_research_block_reads_the_decision_not_the_raw_act_today_cards():
    blk = _research_block()
    assert '_daily_brief.get("act_today"' not in blk
    assert "act_today_flags" not in blk
    # C3b: Research calls the one relay; the decide / research_view composition lives in
    # `buy_call_relay.compose` (pinned there), the book / run context / view inputs in the helper.
    assert "_relay_buy_view(" in blk
    for needle in ("buy_decision.decide(", "buy_decision.research_view(",
                   "buy_decision.ticker_inputs("):
        assert needle not in blk, needle
    helper = _relay_helper()
    for needle in ("buy_decision.needs_run_ctx(", "_buy_book_inputs()", "_buy_check_run_ctx(",
                   "_decision_view_inputs(", "buy_call_relay.compose("):
        assert needle in helper, needle
    relay = (_ROOT / "stock_analyzer" / "buy_call_relay.py").read_text(encoding="utf-8")
    for needle in ("buy_decision.ticker_inputs(", "buy_decision.decide(",
                   "buy_decision.research_view("):
        assert needle in relay, needle
    helper = _view_inputs_helper()
    for needle in ("buy_decision.plan_kind(", "_verified_act_today_read()",
                   "act_sell_mention.analysis_plan_note("):
        assert needle in helper, needle


def test_research_block_passes_the_budget_cache_and_the_stop_breach_and_the_surface():
    blk = _research_block()
    # batch 1b C3b: the budget cache is read inside `_relay_buy_view` (asserted below)
    assert 'session_state.get("_new_position_budget_cache")' not in blk
    assert 'session_state.get("_new_position_budget_cache")' not in _relay_helper()
    # batch 1b C1a: the stop-breach test moved into the shared helper (same test, same inputs);
    # Research still passes Home's own book frame and its own wording surface.
    helper = _view_inputs_helper()
    assert "act_today_precedence.is_stop_breached(" in helper
    assert 'gap_missing=bool(pd.isna(_vi_hrow.get("Gap to Stop (%)")))' in helper
    assert '_pos_or_zero(_vi_hrow.get("Stop")) or None' in helper
    # batch 1b C3b: the budget cache and the view inputs are read inside `_relay_buy_view`;
    # `compose` maps `stop_breached=vi["stop_breached"]` into research_view (its unit test).
    relay_helper = _relay_helper()
    assert '_get_or_offline(st.session_state, "_new_position_budget_cache")' in relay_helper
    assert "budget=_get_or_offline(st.session_state" in relay_helper
    # (carry-in 8, batch 1b C3c: an AST check, not a whitespace-exact source pin)
    relay_fn = next(n for n in ast.walk(shared_tree(_APP))
                    if isinstance(n, ast.FunctionDef) and n.name == "_relay_buy_view")
    vi_calls = [n for n in ast.walk(relay_fn) if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Name) and n.func.id == "_decision_view_inputs"]
    assert len(vi_calls) == 1
    assert [ast.unparse(a) for a in vi_calls[0].args] == ["ticker", "_rb_d", "view_pdf"]
    assert {k.arg: ast.unparse(k.value) for k in vi_calls[0].keywords} == {"surface": "surface"}
    assert 'stop_breached=vi["stop_breached"]' in (
        _ROOT / "stock_analyzer" / "buy_call_relay.py").read_text(encoding="utf-8")
    assert "view_pdf=port_df" in blk and 'surface="research"' in blk
    # the escaped ticker in the header strip
    assert "{_safe_html(_qr_res['ticker'])}" in blk


def test_research_block_stores_the_ticker_not_a_result_and_clear_removes_it():
    blk = _research_block()
    assert '"_qr_ticker"' in blk and '"_qr_result"' not in blk
    clear = blk[blk.index('key="_qr_clear_btn"'):]
    assert '"_qr_ticker"' in clear and '"_qr_resolved"' in clear


def test_research_block_reads_reduce_calls_without_collapsing_offline():
    blk = _view_inputs_helper()
    assert '_get_or_offline(st.session_state, "_reduce_calls")' in blk
    assert 'get("_reduce_calls") or' not in blk and "or {}" not in blk.split("_reduce_calls")[1][:400]


def test_research_block_helpers_are_defined_above_home():
    src = _APP.read_text(encoding="utf-8")
    i_home = src.index('\nif page == "🏠 Home":')
    for name in ("def _buy_book_inputs() -> dict:", "def _buy_check_run_ctx(need_ctx, pdf) -> dict:",
                 "def _verified_act_today_read():"):
        assert src.index(name) < i_home, name


# ═══════════════════════ C2: Trade Plan entry zone / held add box / held sell relay ═══

@pytest.mark.parametrize("basis,label,held,offer,want", [
    ("equity", "Buy", False, True, True),
    ("equity", "Strong Buy", False, True, True),
    ("etf", "Buy", False, True, True),               # an ETF reads its etf_rec label
    ("etf", "Strong Buy", False, True, True),
    ("equity", "Buy", False, False, False),          # a Buy the checks hold back: "—" (Q8-5)
    ("equity", "Strong Buy", False, None, False),
    ("equity", "Buy", False, 1, False),              # only a real True offers a zone
    ("equity", "Buy", True, True, False),            # held: a zone is an entry
    ("equity", "Hold", False, True, False),
    ("equity", "Sell", False, True, False),
    ("equity", "Strong Sell", False, True, False),
    ("etf", "Hold", False, True, False),
    ("etf", "Sell", False, True, False),
    ("withheld", None, False, True, False),
    ("withheld", "Buy", False, True, False),
    (None, None, False, True, False),
])
def test_show_entry_zone(basis, label, held, offer, want):
    assert bd.show_entry_zone(basis, label, held, offer) is want


def test_show_entry_zone_never_raises():
    assert bd.show_entry_zone(object(), [], {}, "x") is False


def test_show_entry_zone_agrees_with_a_real_decision():
    """The zone shows exactly when `decide` offers a size to a not-held Buy."""
    for label in ("Strong Buy", "Buy", "Hold", "Sell", "Strong Sell"):
        d = _decide(bundle=_bundle(label))
        want = label in ("Strong Buy", "Buy") and d["offer_size"] is True
        assert bd.show_entry_zone(d["basis"], d["label"], d["held"], d["offer_size"]) is want
    held_back = _decide(bundle=_bundle("Buy"), news=NEG_NEWS)
    assert held_back["offer_size"] is False
    assert bd.show_entry_zone(held_back["basis"], held_back["label"], held_back["held"],
                              held_back["offer_size"]) is False
    etf = _decide(bundle=_etf_bundle("Buy"))
    assert bd.show_entry_zone(etf["basis"], etf["label"], etf["held"], etf["offer_size"]) is (
        etf["offer_size"] is True)


@pytest.mark.parametrize("grow", [_ADD, _PAUSED, _NOT_CALLED, None])
def test_hold_add_box_is_the_add_call_box_of_the_held_add(grow):
    d = _decide(bundle=_bundle("Hold"), book=_held_book(grow=grow))
    box = bd.hold_add_box(d.get("held_add"), True, built_at="10:00")
    assert box == sp.add_call_box(d.get("held_add"), ps=None, size_text=bd._HOLD_ADD_SIZE_TEXT,
                                  built_at="10:00")
    for field in ("title", "body", "source"):
        assert "Add to position if score" not in str(box[field] or "")
        assert _banned_in(box[field] or "") == []


@pytest.mark.parametrize("show_add", [False, None, 0, "yes"])
def test_hold_add_box_is_none_unless_show_add_is_true(show_add):
    d = _decide(bundle=_bundle("Hold"), book=_held_book())
    assert bd.hold_add_box(d["held_add"], show_add, built_at="10:00") is None


def test_hold_add_box_passes_the_size_through_like_the_buy_box():
    va = {"state": "add", "item": {"score": 80.0}}
    ps = {"shares": 3, "total_cost": 300.0}
    kw = dict(ps=ps, size_text="the size text", same_size=True)
    assert bd.hold_add_box(va, True, built_at="10:00", **kw) == sp.add_call_box(
        va, built_at="10:00", **kw)
    assert bd.hold_add_box(va, True, built_at="10:00", size_text="the size text")["body"] == "the size text"


def test_hold_add_box_an_add_call_says_where_the_size_is():
    # F3: a Hold has no sized box of its own, so an add call never reads "No share count..."
    box = bd.hold_add_box({"state": "add", "item": {"score": 80.0}}, True, built_at="10:00")
    assert box["body"] == "The size is on its 🏠 Grow Today card on Home."
    assert "No share count" not in box["body"]


@pytest.mark.parametrize("grow", [_ADD, _PAUSED, _NOT_CALLED, None])
def test_hold_add_box_breached_stop_is_a_grey_no_add_box(grow):
    # B2: a breached stop outranks every add state, and the words are the Research box's
    d = _decide(bundle=_bundle("Hold"), book=_held_book(grow=grow))
    box = bd.hold_add_box(d.get("held_add"), True, built_at="10:00", stop_breached=True)
    assert box == {"tone": "grey", "show_home": False, "source": None,
                   "title": "➕ No add today — the stop is breached", "body": ""}
    research = _rv(_decide(book=_held_book()), stop_breached=True)
    assert research["title"] in box["title"]


def test_hold_add_box_breached_stop_still_steps_aside_for_a_sold_or_reduce_name():
    # show_add False (sold today / Reduce-Exit) stays None: that banner speaks for the name
    assert bd.hold_add_box(None, False, built_at="10:00", stop_breached=True) is None


@pytest.mark.parametrize("flag", [False, None, 0, "yes"])
def test_hold_add_box_only_a_real_true_breach_replaces_the_box(flag):
    box = bd.hold_add_box({"state": "not_called", "reason": "r"}, True, built_at="10:00",
                          stop_breached=flag)
    assert box["title"] == "➕ No add call today"


def test_hold_add_box_never_raises_on_a_malformed_verdict():
    box = bd.hold_add_box(object(), True, built_at="10:00")
    assert box["title"] == "➕ Add call not available"


_STOP = 12.5


@pytest.mark.parametrize("ticker", [TICKER, "newt", " NEWT "])
def test_held_sell_line_sold_today_names_no_second_call(ticker):
    out = bd.held_sell_line(ticker, {TICKER, "OTHR"}, _STOP)
    assert out == {"state": "sold", "line": None}


def test_held_sell_line_checked_and_not_sold_names_the_held_stop():
    for sells in (set(), {"OTHR"}, frozenset({"OTHR"})):
        out = bd.held_sell_line(TICKER, sells, _STOP)
        assert out["state"] == "not_sold"
        assert out["line"] == ("No sell today — Act Today doesn't sell NEWT; "
                               "the held stop $12.50 is the exit.")


@pytest.mark.parametrize("stop", [None, 0, -1.0, float("nan"), "n/a", float("inf")])
def test_held_sell_line_without_a_usable_stop_drops_only_the_stop_clause(stop):
    out = bd.held_sell_line(TICKER, set(), stop)
    assert out == {"state": "not_sold", "line": "No sell today — Act Today doesn't sell NEWT."}


@pytest.mark.parametrize("sells", [None, "garbage", 5])
def test_held_sell_line_unverified_check_is_no_decision(sells):
    out = bd.held_sell_line(TICKER, sells, _STOP)
    assert out == {"state": "unknown",
                   "line": "No sell decision — today's Act Today sell check couldn't run."}


def test_held_sell_line_never_reads_an_unverified_set_as_not_sold():
    assert bd.held_sell_line(TICKER, None, _STOP)["state"] != "not_sold"
    assert bd.held_sell_line(TICKER, set(), _STOP)["state"] == "not_sold"


@pytest.mark.parametrize("label", ["Sell", "Strong Sell"])
@pytest.mark.parametrize("make", [_bundle, _etf_bundle])
def test_held_sell_line_is_the_same_relay_for_sell_and_strong_sell_stock_and_etf(label, make):
    # the relay reads the published sells and the stop only; the verdict label moves nothing
    d = _decide(bundle=make(label), book=_held_book())
    assert d["held"] is True and d["label"] == label
    lines = {bd.held_sell_line(TICKER, s, _STOP)["state"]: bd.held_sell_line(TICKER, s, _STOP)["line"]
             for s in ({TICKER}, set(), None)}
    assert lines == {"sold": None,
                     "not_sold": "No sell today — Act Today doesn't sell NEWT; "
                                 "the held stop $12.50 is the exit.",
                     "unknown": "No sell decision — today's Act Today sell check couldn't run."}


def test_held_sell_line_carries_none_of_the_retired_advice():
    for s in ({TICKER}, set(), None):
        line = bd.held_sell_line(TICKER, s, _STOP)["line"] or ""
        for phrase in ("Exit full position", "Consider reducing or exiting",
                       "raise your stop loss", "bearish signals"):
            assert phrase not in line


def test_held_sell_line_raises_nothing(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(bd._act_sell_mention, "analysis_plan_note", boom)
    assert bd.held_sell_line(TICKER, {TICKER}, _STOP)["state"] == "unknown"


# ── C2 wiring (AST / source): app.py reads these, the retired text is gone ──
def _analysis_page():
    src = _APP.read_text(encoding="utf-8")
    a = src.index('elif page == "📈 Analysis":')
    return src[a:src.index("\nelif page == ", a + 10)]


@pytest.mark.parametrize("gone", [
    "Add to position if score", "Add to position only if score", "_hold_add_txt",
    "Consider reducing or exiting", "Exit full position. Multiple bearish",
    "Avoid opening a position", "Not an entry — wait for these signals",
    "informational Sell signal for awareness only", "consider reduced add-on size",
    "Wait for clearer trend", "_today_et() + timedelta(days=7)",
    "sizing opportunity — add shares", "Consider trimming to bring",
    "original thesis still holds before this position grows",
    "Investor Mirror — Orphan Conviction", "Investor Mirror — Accidental Overexposure",
    "Investor Mirror — Legacy Overhang", "_earn_is_add",
])
def test_app_no_longer_carries_the_retired_text(gone):
    # (the 🎯 My Edge Investor Mirror tab keeps its own, differently worded lines)
    # Analysis page only: the in-app User Guide's own text is a docs-sync item (C3)
    assert gone not in _analysis_page(), gone


def test_the_analysis_page_no_longer_reads_the_mirror_caches():
    page = _analysis_page()
    for k in ("_mirror_orphans", "_mirror_overexp", "_mirror_overhangs"):
        assert k not in page, k


def test_app_calls_the_c2_helpers():
    src = _APP.read_text(encoding="utf-8")
    assert src.count("session_dates.recheck_date(_today_et())") == 1
    assert "buy_decision.hold_add_box(" in src
    assert "buy_decision.held_sell_line(" in src
    assert src.count("buy_decision.show_entry_zone(") == 3   # scorecard, Hold metric, Buy metric
    assert "buy_decision.not_a_buy_line(" in src
    tree = shared_tree(_APP)
    assert len(_attr_calls(tree, "show_entry_zone", base="buy_decision")) == 3
    assert len(_attr_calls(tree, "hold_add_box", base="buy_decision")) == 1
    # the Exit Plan's Sell decision box + the 📈 Analysis decision line's pre-pass (batch 1b C1a)
    assert len(_attr_calls(tree, "held_sell_line", base="buy_decision")) == 2
    assert len(_attr_calls(tree, "recheck_date", base="session_dates")) == 1


def test_the_held_buy_and_hold_boxes_share_one_render_helper():
    src = _APP.read_text(encoding="utf-8")
    assert src.count("def _render_add_call_box(box, ticker):") == 1
    assert src.count("_render_add_call_box(") == 3            # def + held Buy + held Hold
    assert src.count("key=f\"_an_addcall_home_{ticker}\"") == 1
    # defined above the Analysis page (app.py runs top to bottom)
    assert src.index("def _render_add_call_box(") < src.index('elif page == "📈 Analysis":')


def test_the_held_sell_box_relays_act_today_and_the_not_held_box_says_not_a_buy():
    page = _analysis_page()
    i = page.rindex("buy_decision.held_sell_line(")       # the Exit Plan's box (the pre-pass call is earlier)
    seg = page[i - 900:i + 1700]
    assert "_an_act_sells" in seg and '_pos_or_zero(_sa_holding.get("Stop"))' in seg
    assert "buy_decision.not_a_buy_line(rec[\"label\"])" in seg
    assert "if _exit_action:" in seg                        # a name Act Today sells gets no second box
    assert "_safe_html(_exit_action)" in seg
    # the warning naming the Act Today sell is still rendered above the box
    assert page.index('ticker, "sell", _an_act_sells') < i


# ── C2 fix round: stop breach (B1 / B2), unread holdings (F2), no duplicate caption (F4) ──
@pytest.mark.parametrize("price,stop,gap_missing,want", [
    (9.0, 10.0, False, True),        # price through the stop
    (10.0, 10.0, False, True),       # at the stop
    (10.004, 10.0, False, True),     # gap 0.04% rounds to 0.0: breached (the Brief's own test)
    (10.1, 10.0, False, False),      # gap ~1%: not breached
    (11.0, 10.0, False, False),
    (9.0, 10.0, True, False),        # a NaN gap is a data gap, never a breach
    (9.0, None, False, False),       # no held stop = nothing to breach
    (9.0, 0.0, False, False),
    (9.0, float("nan"), False, False),
    (9.0, -5.0, False, False),
    (9.0, "bad", False, False),
    (None, 10.0, False, False),
    (0, 10.0, False, False),
])
def test_stop_breached_mirrors_the_apps_rule(price, stop, gap_missing, want):
    from stock_analyzer import act_today_precedence as atp
    assert bd.stop_breached(price, stop, gap_missing=gap_missing) is want
    if isinstance(stop, (int, float)) and stop == stop and stop > 0:
        assert bd.stop_breached(price, stop, gap_missing=gap_missing) is atp.is_stop_breached(
            price, stop, gap_missing=gap_missing)


def test_stop_breached_never_raises():
    assert bd.stop_breached(object(), object(), gap_missing=object()) is False


@pytest.mark.parametrize("sells", [set(), {"OTHR"}, None])
def test_held_sell_line_breached_and_not_sold_steps_aside(sells):
    out = bd.held_sell_line(TICKER, sells, 10.0, price=9.5)
    assert out == {"state": "breached", "line": None}


def test_held_sell_line_breached_and_sold_is_the_sold_state():
    assert bd.held_sell_line(TICKER, {TICKER}, 10.0, price=9.5) == {"state": "sold", "line": None}


def test_held_sell_line_not_breached_is_unchanged():
    out = bd.held_sell_line(TICKER, set(), 10.0, price=11.0)
    assert out["state"] == "not_sold" and "the held stop $10.00 is the exit" in out["line"]
    assert bd.held_sell_line(TICKER, None, 10.0, price=11.0)["state"] == "unknown"
    # no price given (older callers): never a breach
    assert bd.held_sell_line(TICKER, set(), 10.0)["state"] == "not_sold"


def test_held_sell_line_a_missing_gap_is_not_a_breach():
    out = bd.held_sell_line(TICKER, set(), 10.0, price=9.5, gap_missing=True)
    assert out["state"] == "not_sold"


def test_held_sell_line_never_says_no_sell_today_when_breached():
    for sells in (set(), None, {"OTHR"}, {TICKER}):
        for stop in (10.0, 9.5, None):
            line = bd.held_sell_line(TICKER, sells, stop, price=9.0)["line"] or ""
            if stop == 10.0 or stop == 9.5:
                assert "No sell today" not in line


@pytest.mark.parametrize("unpriced,state,want", [
    (set(), "unknown", "No sell decision — your holdings couldn't be read this session."),
    ({TICKER}, "unknown", "No sell decision — your holdings couldn't be read this session."),
    ({TICKER}, "ready", "No sell decision — your NEWT holding couldn't be priced."),
    ({"OTHR"}, "ready", None),
    (set(), "ready", None),
    (None, "ready", None),
    ("garbage", "ready", None),
])
def test_unread_holding_line(unpriced, state, want):
    assert bd.unread_holding_line(TICKER, unpriced, state) == want
    assert bd.unread_holding_line(" newt ", unpriced, state) == want


def test_unread_holding_line_agrees_with_decide_on_who_is_unread():
    d = _decide(bundle=_bundle("Sell"), book=_book(unpriced={TICKER}))
    assert d["unpriced"] is True
    assert bd.unread_holding_line(TICKER, {TICKER}, "ready") is not None
    d = _decide(bundle=_bundle("Sell"), book=_book(holdings_state="unknown"))
    assert d.get("holdings_unknown") is True
    assert bd.unread_holding_line(TICKER, set(), "unknown") is not None


def test_unread_holding_line_never_raises():
    assert bd.unread_holding_line(object(), object(), object()) is None


@pytest.mark.parametrize("gone", [
    "a break below this may accelerate the decline", "Exit before stop is tested",
    "momentum has reversed", "ATR downside level",
])
def test_the_not_held_sell_captions_are_gone(gone):
    # B3: advice on a name you don't hold; the held branch uses held_exit_stop_caption
    assert gone not in _analysis_page(), gone
    assert gone not in _APP.read_text(encoding="utf-8")


def test_the_sell_branch_feeds_the_live_breach_inputs_and_the_unread_guard():
    page = _analysis_page()
    i = page.rindex("buy_decision.held_sell_line(")       # the Exit Plan's box (the pre-pass call is earlier)
    seg = page[i:i + 400]
    assert "price=price" in seg and 'gap_missing=bool(pd.isna(_sa_holding.get("Gap to Stop (%)")))' in seg
    assert "buy_decision.unread_holding_line(" in page
    j = page.index("buy_decision.unread_holding_line(")
    assert "_an_unpriced" in page[j:j + 120] and "_an_holdings_state" in page[j:j + 120]
    # the info line is gated on the guard, the box has a Sell-decision case for it
    assert "if _sell_unread is None:" in page and "elif _sell_unread is not None:" in page


def test_the_sell_branch_has_no_unverified_caption_of_its_own():
    # F4: the Sell decision box says the check couldn't run once, so the plan-note caption
    # is not printed on the Sell branch (it stays on the Hold and Buy branches)
    page = _analysis_page()
    a = page.index("_an_note_s = act_sell_mention.analysis_plan_note(")
    seg = page[a:a + 400]
    assert 'st.warning(_an_note_s["line"])' in seg
    assert '_an_note_s["caption"]' not in seg
    assert '_an_note_h["caption"]' in page and '_an_note_b["caption"]' in page


def test_the_hold_branch_passes_the_breach_into_the_add_box():
    page = _analysis_page()
    i = page.index("buy_decision.hold_add_box(")
    seg = page[i:i + 700]
    # C1c (HeldHoldBoxOnBreach): the breach is computed ONCE, before the Hold box, and the add
    # box reads it (the Hold box states the exit when it's set).
    assert "stop_breached=_hold_breached" in seg
    j = page.index("_hold_breached = bool(_hold_stop) and buy_decision.stop_breached(")
    assert j < i
    seg_b = page[j:j + 300]
    assert "price, _hold_stop" in seg_b
    assert 'gap_missing=bool(pd.isna(_sa_holding.get("Gap to Stop (%)")))' in seg_b
    assert "size_text" not in seg        # the default says where the size is


_PARITY_PRICES = (None, 0, float("nan"), 99.94, 100.0, 100.06, 120.0)
_PARITY_STOPS = (None, 0, -1, float("nan"), 100.0)
_PARITY_GAPS = (None, float("nan"), 0, -1, 1)


@pytest.mark.parametrize("price", _PARITY_PRICES)
@pytest.mark.parametrize("stop", _PARITY_STOPS)
@pytest.mark.parametrize("gap", _PARITY_GAPS)
def test_a_relay_breach_always_has_the_stop_caption_beside_it(price, stop, gap):
    # C2 review round 2 (non-blocking 1): held_sell_line's "breached" state prints no line
    # because the Exit Plan's ⛔ caption states the call. So every breach the relay sees
    # must also render that caption, else the Sell box goes empty with no call stated.
    import math
    from stock_analyzer import held_stop_view as hv
    held_stop = stop if (stop is not None and not (isinstance(stop, float) and math.isnan(stop))
                         and stop > 0) else 0.0          # app.py's _pos_or_zero(Stop)
    gap_missing = gap is None or (isinstance(gap, float) and math.isnan(gap))
    if not bd.stop_breached(price, held_stop, gap_missing=gap_missing):
        return
    row = {"Ticker": "OKTA", "Stop": stop, "Gap to Stop (%)": gap, "Stop Type": None}
    now = datetime.datetime(2026, 12, 21, 10, 30, tzinfo=ZoneInfo("America/New_York"))
    cap = hv.held_exit_stop_caption(row, price, now_et=now)
    assert cap is not None and cap.startswith("⛔"), (price, stop, gap, cap)


# ═══════════════════════ A8 C1-a: every view names the branch that made it (`by`) ═══════════
_ET = ZoneInfo("America/New_York")
_CLOSED = datetime.datetime(2026, 12, 21, 16, 0, tzinfo=_ET)      # at the close: session hold
_NAIVE = datetime.datetime(2026, 12, 21, 10, 5)                   # unreadable clock: "No decision"


def _crashed_decision():
    return bd.decide(ticker=TICKER, bundle=None, sctx=None, news_items=None, book=None,
                     run=None, today=TODAY, now_et=NOW, epoch=EPOCH)


def _by_fixtures(monkeypatch):
    """(expected `by`, view) for every branch of `research_view`; the not-held `buy_size` gate
    branches use a stand-in gate (the real gate's views are pinned in tests/test_buy_size.py)."""
    out = []
    held = _decide(book=_held_book())
    out.append(("crash", _rv(None)))
    out.append(("crash", _rv(_crashed_decision())))
    out.append(("act_sell", _rv(held, sells={TICKER})))
    out.append(("withheld", _rv(_decide(bundle={}))))
    out.append(("withheld", _rv(_decide(bundle={}, book=_held_book()))))
    out.append(("holdings_unknown", _rv(_decide(book=_book(holdings_state="unknown")))))
    out.append(("unpriced", _rv(_decide(book=_book(unpriced={TICKER})))))
    out.append(("reduce", _rv(held, reduce=True)))
    out.append(("stop_breached", _rv(held, stop_breached=True)))
    out.append(("trend", _rv(_decide(book=_held_book(), run=_run(trend=HOLD_S)),
                             trend_state=HOLD_S)))
    out.append(("stale", _rv(held, withheld_line=f"No decision on {TICKER}: its sale couldn't be read.")))
    out.append(("session", _rv(held, now_et=_CLOSED)))
    out.append(("session", _rv(held, now_et=_NAIVE)))             # badge "No decision", still the session
    out.append(("budget", _rv(held, budget=CALLED)))
    out.append(("budget", _rv(held, budget=None)))
    out.append(("budget", _rv(held, budget=_bud(_PLAIN))))
    out.append(("add_call", _rv(held)))
    out.append(("add_call", _rv(_decide(book=_held_book(grow=_PAUSED)))))
    out.append(("not_a_buy", _rv(_decide(bundle=_bundle("Hold")))))
    out.append(("size", _rv(_decide(), size=None)))
    out.append(("buy", _rv(_decide())))
    out.append(("entry_hold", _rv(_decide(run=_run(tone=BEAR)), tone_state=BEAR)))
    crashed_run = _run()
    crashed_run["run_ctx"] = None
    cd = _decide(run=crashed_run)
    assert cd.get("crashed") is True
    out.append(("entry_crashed", _rv(cd)))
    out.append(("no_decision", _rv({
        "basis": "equity", "label": "Buy", "held": False, "unpriced": False,
        "offer_size": False, "entry_checked": False, "reason_if_no_size": "no reading today"})))
    # the not-held gate branches: the session hold's two badges are "session", any other "size"
    for badge, want in (("Before the open", "session"), ("Market closed", "session"),
                        ("No decision", "size"), ("Not a buy today", "size")):
        gate = {"badge": badge, "tone": "grey", "title": "T", "body": "", "source": None,
                "caption": None}
        monkeypatch.setattr(bd.buy_size, "research_gate", lambda size, t, _g=gate: _g)
        out.append((want, _rv(_decide())))
    return out


def test_every_view_carries_the_branch_it_came_from(monkeypatch):
    for want, v in _by_fixtures(monkeypatch):
        assert v["by"] == want, (want, v)


def test_the_eighteen_branches_are_exactly_view_by_and_each_is_reachable(monkeypatch):
    assert len(bd.VIEW_BY) == 18
    assert {w for w, _ in _by_fixtures(monkeypatch)} == set(bd.VIEW_BY)


def test_view_by_is_a_frozen_closed_set():
    assert isinstance(bd.VIEW_BY, frozenset)
    assert bd.VIEW_BY == frozenset({
        "crash", "act_sell", "withheld", "holdings_unknown", "unpriced", "reduce",
        "stop_breached", "trend", "stale", "session", "budget", "add_call", "not_a_buy", "size",
        "buy", "entry_hold", "entry_crashed", "no_decision"})


def test_a_view_that_raises_inside_is_the_crash_view_by_crash(monkeypatch):
    monkeypatch.setattr(bd._sizing_path, "add_call_box",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert _rv(_decide(book=_held_book()))["by"] == "crash"


def test_the_six_display_keys_are_unchanged_by_the_new_key(monkeypatch):
    # `by` is the only new key; every display key still reads its own value (the per-branch
    # wordings are pinned by the tests above) and the gate's own view is not mutated.
    plain = {k: v for k, v in _rv(_decide()).items() if k != "by"}
    assert plain == {"badge": "Buy today", "tone": "green",
                     "title": "✅ Buy today — the entry checks pass",
                     "body": (f"Share count: ▶ Analyze {TICKER} "
                              "(it sizes against today's new-position budget)."),
                     "source": None, "caption": None}
    crash = {k: v for k, v in _rv(None).items() if k != "by"}
    assert crash == {"badge": "No decision", "tone": "grey",
                     "title": "No decision — the buy check couldn't run",
                     "body": "No buy or add call until it can run; reload the page to retry.",
                     "source": None, "caption": None}
    for _want, v in _by_fixtures(monkeypatch):      # last: it stubs the gate for the rest of the test
        assert set(v) - {"by"} == {"badge", "tone", "title", "body", "source", "caption"}


def test_the_session_view_of_a_held_add_with_a_budget_caption_keeps_both():
    held = _decide(book=_held_book())
    v = _rv(held, now_et=_CLOSED, sells=None)
    assert v["by"] == "session" and v["caption"] == (
        f"⚪ Today's Act Today call couldn't be checked for {TICKER}.")

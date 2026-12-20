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

app.py is never imported by a test, so its wiring is pinned structurally.
"""
import ast
import datetime
import pathlib
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import analysis_fit_hold as afh
from stock_analyzer import buy_decision as bd
from stock_analyzer import entry_eligibility as ee
from stock_analyzer import journal_read
from stock_analyzer import macro_read
from stock_analyzer import pillar_availability as pa
from stock_analyzer import sizing_path as sp
from stock_analyzer import trend_hold as th
from stock_analyzer import watchlist_advisor as wa
from stock_analyzer.asset_type import ASSET_TYPE_ETF
from stock_analyzer.constants import (
    EARNINGS_IMMINENT_DAYS, PORTFOLIO_BETA_CEILING, SECTOR_CEILING, TICKER_BETA_CRITICAL,
)
from tests._ast_cache import shared_tree
from tests.test_trend_hold_a1 import CLEAR_S, HOLD_S, UNKNOWN_S

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = _ROOT / "app.py"
_BD_PATH = _ROOT / "stock_analyzer" / "buy_decision.py"

# C1b adds the second caller (🏠 Research a Stock): bump this one number then.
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
def _bundle(label="Buy", beta=1.0, earnings=None, **over):
    b = {"rec": {"label": label}, "sector": "Technology", "earnings": earnings,
         "risk_metrics": {"beta": beta}}
    b.update(over)
    return b


def _etf_bundle(label="Buy", beta=1.0):
    return {"asset_type": ASSET_TYPE_ETF, "sector": "", "fundamentals_available": False,
            "etf_available": True, "etf_total": 70.0, "etf_rec": {"label": label},
            "earnings": None, "risk_metrics": {"beta": beta}}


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


def _decide(bundle=None, sctx=None, news=GOOD_NEWS, book=None, run=None, ticker=TICKER,
            epoch=EPOCH):
    return bd.decide(ticker=ticker, bundle=_bundle() if bundle is None else bundle,
                     sctx=_sctx() if sctx is None else sctx, news_items=news,
                     book=_book() if book is None else book,
                     run=_run() if run is None else run,
                     today=TODAY, now_et=NOW, epoch=epoch)


_EXTRAS = ("basis", "label", "held", "unpriced", "sctx")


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
    return d


def _same(bundle=None, sctx=None, news=GOOD_NEWS, book=None, run=None, **kw):
    """decide == the hand-composed steps (minus the added fact keys); returns decide's dict."""
    bundle = _bundle() if bundle is None else bundle
    sctx = _sctx() if sctx is None else sctx
    book = _book() if book is None else book
    run = _run() if run is None else run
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
             "_sizing_path.held_add_verdict(", "journal_read.analysis_sold_today(",
             "analysis_fit_hold.apply(")
    pos = [src.index(s) for s in steps]
    assert pos == sorted(pos)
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

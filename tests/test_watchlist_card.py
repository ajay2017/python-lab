"""BuyWindowSplit Part 2 C1a (docs/plans/buy-window-part2-spec.md): the one Watchlist card
builder, `stock_analyzer/watchlist_card.py`.

`build_card` is the sector context -> portfolio context -> ticker context -> advisor chain the
cron used to inline in `headless_alert_engine.compute_watchlist_entries`. The equivalence tests
rebuild that pre-refactor inline code in `_old_inline` and require `==` on every fixture, so a
behaviour change in the move fails here. `lane_read` is the old `_grow_lane_cache` body.
"""
import ast
import datetime
import pathlib
from unittest import mock

import pandas as pd
import pytest

from stock_analyzer import buy_check_state as bcs
from stock_analyzer import entry_eligibility as ee
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import watchlist_card
from stock_analyzer.constants import SECTOR_CEILING
from stock_analyzer.sector_fit import sector_gate_context
from stock_analyzer.watchlist_advisor import build_watchlist_recommendation

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
TODAY = datetime.date(2026, 12, 24)
NOW = datetime.datetime(2026, 12, 24, 9, 45)
FLAT = {"tone": "flat", "sp500_pct": -0.1, "available": True, "source": "live", "as_of": None}
READY = bcs.fit_state([{"ticker": "AAA"}], pd.DataFrame({"Ticker": ["AAA"]}))
GOOD_NEWS = [{"title": "fine", "compound": 0.1}]


def _calm_df(end=datetime.date(2026, 12, 23), n=60):
    """Flat bars ending the prior session, so the price-stretch check (G-40) can measure and a
    clean bundle is not held as `stretch_unread` (a bundle with no `df` is, by design)."""
    idx = pd.bdate_range(end=end, periods=n)
    return pd.DataFrame({"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0}, index=idx)


def _bundle(**ov):
    d = {
        "total": 70.0, "rec": {"label": "Buy"}, "current_price": 100.0,
        "entry_lo": 95.0, "entry_hi": 100.0, "stop": 90.0,
        "targets": {"base": 130.0}, "earnings": None, "sector": "Technology",
        "risk_metrics": {"beta": 1.0}, "df": _calm_df(),
    }
    d.update(ov)
    return d


def _port_df(sector="Technology", weight=10.0):
    return pd.DataFrame({"Ticker": ["AAA"], "Sector": [sector], "Weight (%)": [weight]})


def _run_ctx(**ov):
    rc = ee.watchlist_run_ctx(FLAT, [], TODAY, NOW, trades_read=True, trend_state=None)
    rc.update(ov)
    return rc


def _old_inline(ticker, data, *, port_df, portfolio_beta, fit_state, run_ctx, news_items,
                grow_lane, group_read):
    """The pre-refactor cron code, rebuilt (compute_watchlist_entries, before C1a)."""
    _provider_sector = data.get("sector") if isinstance(data, dict) else None
    _sctx = sector_gate_context(ticker, _provider_sector, port_df)
    pctx = {
        "sector_of_ticker":    _sctx["sector"] if _sctx["classified"] else "",
        "sector_weight_pct":   _sctx["weight_pct"],
        "sector_classified":   _sctx["classified"],
        "sector_label_source": _sctx["label_source"],
        "sector_provider_label": _sctx.get("provider_label"),
        "portfolio_beta":    portfolio_beta,
        "fit_state":         fit_state,
        "active_high_risk_alerts": [],
        "grow_today_sectors":      set(),
    }
    entry_ctx = ee.watchlist_ticker_ctx(
        run_ctx, sector=_sctx["sector"], classified=_sctx["classified"],
        news_items=news_items, grow_lane=grow_lane)
    return build_watchlist_recommendation(
        ticker, data, portfolio_ctx=pctx, entry_ctx=entry_ctx, group_read=group_read)


def _case(**ov):
    c = dict(ticker="ZQXV", data=_bundle(), port_df=_port_df(), portfolio_beta=1.0,
             fit_state=READY, run_ctx=_run_ctx(), news_items=GOOD_NEWS, grow_lane=None,
             group_read=None)
    c.update(ov)
    return c


CASES = {
    "enter_now": _case(),
    "near_entry": _case(data=_bundle(current_price=105.0)),
    "sector_breach_hold": _case(
        data=_bundle(sector="Semiconductors"),
        port_df=_port_df("Semiconductors", SECTOR_CEILING + 1.0)),
    "beta_unknown_unread_book_beta": _case(
        portfolio_beta=None, data=_bundle(risk_metrics={"beta": None})),
    "unclassified_sector": _case(data=_bundle(sector=None), ticker="ZZZQ"),
    "grow_lane_true": _case(grow_lane=True),
    "grow_lane_false": _case(grow_lane=False),
    "grow_lane_none": _case(grow_lane=None),
    "news_unread": _case(news_items=None),
    "no_fit_state_unknown": _case(fit_state={"state": bcs.FIT_UNKNOWN, "unpriced_sectors": None,
                                              "unpriced": None}),
}


def _new(c, **extra):
    return watchlist_card.build_card(
        c["ticker"], c["data"], port_df=c["port_df"], portfolio_beta=c["portfolio_beta"],
        fit_state=c["fit_state"], run_ctx=c["run_ctx"], news_items=c["news_items"],
        grow_lane=c["grow_lane"], group_read=c["group_read"], **extra)


def _old(c):
    return _old_inline(
        c["ticker"], c["data"], port_df=c["port_df"], portfolio_beta=c["portfolio_beta"],
        fit_state=c["fit_state"], run_ctx=c["run_ctx"], news_items=c["news_items"],
        grow_lane=c["grow_lane"], group_read=c["group_read"])


# ═════════════ equivalence with the pre-refactor inline code ═════════════
_C5B_STAMPS = ("sector", "sector_exempt", "group_room")


def _unstamped(card):
    """The card without the ClusterWeightUncapped C5b stamps an ENTER_NOW card now carries."""
    return {k: v for k, v in card.items() if k not in _C5B_STAMPS}


@pytest.mark.parametrize("name", sorted(CASES))
def test_build_card_equals_the_old_inline_card(name):
    c = CASES[name]
    assert _unstamped(_new(c)) == _old(c)


@pytest.mark.parametrize("name", sorted(CASES))
def test_a_precomputed_sector_ctx_gives_the_same_card(name):
    c = CASES[name]
    sctx = sector_gate_context(
        c["ticker"], c["data"].get("sector") if isinstance(c["data"], dict) else None,
        c["port_df"])
    assert _unstamped(_new(c, sector_ctx=sctx)) == _unstamped(_new(c)) == _old(c)


def test_the_fixtures_reach_the_branches_they_are_named_for():
    # firing controls: the equivalence above is not vacuous (the cards really differ)
    assert _new(CASES["enter_now"])["action"] == "ENTER_NOW"
    assert _new(CASES["near_entry"])["action"] == "NEAR_ENTRY"
    breach = _new(CASES["sector_breach_hold"])
    assert breach["action"] == "NEAR_ENTRY" and breach["suppression_kind"] == "sector"
    assert _new(CASES["beta_unknown_unread_book_beta"])["suppression_kind"] == "beta_unknown"
    assert _new(CASES["unclassified_sector"])["suppression_kind"] == "sector_unknown"
    assert _new(CASES["no_fit_state_unknown"])["suppression_kind"] == "fit_unknown"


_OK_READ = {"state": "not_applicable"}          # decide_for: CLEAR, no held group to join


def test_c5b_an_enter_now_card_gains_the_room_stamps_and_other_actions_do_not():
    c = dict(CASES["enter_now"], group_read=_OK_READ)
    card = _new(c)
    assert card["action"] == "ENTER_NOW"
    assert card["sector"] == "Technology"
    assert card["group_room"] == {"set": None, "as_of": None, "worst": False}
    assert "sector_exempt" not in card
    near = _new(dict(CASES["near_entry"], group_read=_OK_READ))
    assert near["action"] == "NEAR_ENTRY"
    assert not any(k in near for k in _C5B_STAMPS)
    # no read (not wired): the card carries a sector but no group stamp (reads as UNKNOWN downstream)
    assert "group_room" not in _new(CASES["enter_now"])


def test_c5b_an_etf_bundle_is_stamped_sector_exempt():
    etf = dict(CASES["enter_now"], data=_bundle(asset_type="etf"), group_read=_OK_READ)
    card = _new(etf)
    assert card["action"] == "ENTER_NOW" and card["sector_exempt"] is True


def test_c5b_the_advisors_clear_and_the_stamps_clear_agree(monkeypatch):
    from stock_analyzer import group_cap, group_cap_surfaces
    d_clear = {"decision": group_cap.CLEAR, "hi_set": ["SNDK"], "unmeasured": []}
    d_held = {"decision": group_cap.HELD, "check": group_cap.CHECK_GROUP, "ticker": "ZQXV",
              "group": ["SNDK"], "hi": 40.0, "reason": "Not buying today: x", "hi_set": ["SNDK"]}
    for d, enter in ((d_clear, True), (d_held, False)):
        monkeypatch.setattr(group_cap_surfaces, "decide_for", lambda *_a, _d=d, **_k: _d)
        card = _new(dict(CASES["enter_now"], group_read=_OK_READ))
        assert (card["action"] == "ENTER_NOW") is enter       # the advisor's last step
        assert ("group_room" in card) is enter                # the stamp is set only on the same CLEAR
        if enter:
            assert card["group_room"]["set"] == ["SNDK"]


def test_a_group_read_passes_through_to_the_advisor(monkeypatch):
    seen = {}

    def fake(ticker, data, **kw):
        seen.update(kw)
        return {"ticker": ticker, "action": "X"}

    monkeypatch.setattr(watchlist_card, "build_watchlist_recommendation", fake)
    gr = {"state": "ok"}
    _new(_case(group_read=gr))
    assert seen["group_read"] is gr
    assert seen["entry_ctx"]["grow_lane"] is None and seen["portfolio_ctx"]["fit_state"] is READY


@pytest.mark.parametrize("lane,news,news_failed", [
    (True, GOOD_NEWS, False), (False, GOOD_NEWS, False), (None, None, True), (True, None, True),
])
def test_the_lane_and_the_news_read_reach_the_entry_ctx_unswapped(monkeypatch, lane, news,
                                                                  news_failed):
    # C1a review: the grow_lane / news_unread fixtures above give the same ENTER_NOW card as
    # enter_now, so the equivalence alone can't catch a swapped argument; pin the values here.
    seen = {}

    def fake(ticker, data, **kw):
        seen.update(kw)
        return {"ticker": ticker, "action": "X"}

    monkeypatch.setattr(watchlist_card, "build_watchlist_recommendation", fake)
    _new(_case(grow_lane=lane, news_items=news))
    assert seen["entry_ctx"]["grow_lane"] is lane
    assert seen["entry_ctx"]["news_read_failed"] is news_failed


# ═════════════ the soft-caution keys ═════════════
def _pctx_of(c, **extra):
    seen = {}

    def fake(ticker, data, **kw):
        seen.update(kw["portfolio_ctx"])
        return {"ticker": ticker}

    with mock.patch.object(watchlist_card, "build_watchlist_recommendation", fake):
        _new(c, **extra)
    return seen


def test_soft_none_is_the_crons_pctx_exactly():
    p = _pctx_of(_case())
    assert p["active_high_risk_alerts"] == [] and p["grow_today_sectors"] == set()
    assert "grow_today_sector_tickers" not in p
    assert set(p) == {"sector_of_ticker", "sector_weight_pct", "sector_classified",
                      "sector_label_source", "sector_provider_label", "portfolio_beta",
                      "fit_state", "active_high_risk_alerts", "grow_today_sectors"}


def test_a_soft_dict_passes_through_and_nothing_else_is_overridden():
    soft = {"active_high_risk_alerts": ["Concentration Risk"],
            "grow_today_sectors": {"Technology"},
            "grow_today_sector_tickers": {"Technology": ["AAA"]},
            "portfolio_beta": 9.9}                       # not a soft key: ignored
    p = _pctx_of(_case(), soft=soft)
    assert p["active_high_risk_alerts"] == ["Concentration Risk"]
    assert p["grow_today_sectors"] == {"Technology"}
    assert p["grow_today_sector_tickers"] == {"Technology": ["AAA"]}
    assert p["portfolio_beta"] == 1.0


def test_a_partial_soft_dict_keeps_the_crons_value_for_the_missing_keys():
    p = _pctx_of(_case(), soft={"grow_today_sectors": {"Energy"}})
    assert p["grow_today_sectors"] == {"Energy"}
    assert p["active_high_risk_alerts"] == [] and "grow_today_sector_tickers" not in p


def test_exceptions_propagate_to_the_callers_own_try():
    # run_ctx None: watchlist_ticker_ctx reads attributes off it (AttributeError), and build_card
    # does not swallow it; the cron's per-ticker try records it as "recommendation build failed".
    with pytest.raises(AttributeError):
        watchlist_card.build_card(
            "XYZ", _bundle(), port_df=_port_df(), portfolio_beta=1.0, fit_state=READY,
            run_ctx=None, news_items=GOOD_NEWS, grow_lane=None, group_read=None)


# ═════════════ lane_read ═════════════
def test_lane_read_none_is_unknown_never_no_picks():
    assert watchlist_card.lane_read(None, TODAY)["grow_tickers"] is None


def test_lane_read_of_an_empty_brief_is_an_empty_list():
    r = watchlist_card.lane_read({}, TODAY)
    assert isinstance(r["grow_tickers"], list) and r["grow_tickers"] == []
    assert r["day"] == TODAY.isoformat() and r["per_ticker"] == {}


@pytest.mark.parametrize("grow", [None, {}, {"picks": []}, "junk"])
def test_grow_lane_cache_alias_returns_the_same_as_lane_read(grow):
    assert hae._grow_lane_cache(grow, TODAY) == watchlist_card.lane_read(grow, TODAY)


# ═════════════ AST pin: one call site for the advisor ═════════════
def _calls(tree, name):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and getattr(n.func, "id", getattr(n.func, "attr", None)) == name]


def test_the_engine_no_longer_calls_the_advisor_directly():
    engine = ast.parse((ROOT / "stock_analyzer" / "headless_alert_engine.py")
                       .read_text(encoding="utf-8"))
    card = ast.parse((ROOT / "stock_analyzer" / "watchlist_card.py").read_text(encoding="utf-8"))
    assert _calls(engine, "build_watchlist_recommendation") == []
    assert _calls(engine, "watchlist_ticker_ctx") == []
    assert len(_calls(card, "build_watchlist_recommendation")) == 1
    mine = [c for c in _calls(engine, "build_card")
            if ast.unparse(c.func) == "watchlist_card.build_card"]
    assert len(mine) == 1
    kws = {k.arg for k in mine[0].keywords}
    assert {"port_df", "portfolio_beta", "fit_state", "run_ctx", "news_items", "grow_lane",
            "group_read", "sector_ctx"} <= kws
    assert "soft" not in kws            # the cron never passes the page's soft keys


def test_watchlist_card_is_a_gate_file():
    import sys
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/watchlist_card.py" in p._GATE_FILES

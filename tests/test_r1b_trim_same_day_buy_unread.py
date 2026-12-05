"""R1-B B2 (TrimSameDayBuyUnread): the trim's same-day-buy exclusion on an unread journal.

Home's risk build used the lenient session `trades_df`, which is an empty frame after a failed
read, so `bought_today_tickers` found no same-day BUY and a name bought today could be named
for a full exit. Home now passes the strict read plus `trades_unread=`; the sector rec and the
beta rec say so. Disclosure only: no trim is suppressed or resized.
"""
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import concentration_recs as cr
from stock_analyzer import home_risk_synthesis as hrs
from stock_analyzer.risk_advisor import build_risk_advisor_recommendations
from tests.conftest import find_rec, make_risk_advisor_inputs

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent

_SECTOR_LINE = "Today's trades couldn't be read, so a name bought today may be listed in this trim."
_BETA_LINE = "Today's trades couldn't be read, so this may be a name bought today. "

_SECTOR_ROWS = [
    {"ticker": "OLDCO", "weight": 20.0, "market_value": 20_000.0, "sector": "Tech", "score": 50},
    {"ticker": "NEWCO", "weight": 20.0, "market_value": 20_000.0, "sector": "Tech", "score": 40},
]
# Beta rec with a named trim (the characterization case in test_risk_advisor.py).
_BETA_ROWS = [{"ticker": "HIGH", "weight": 60.0, "market_value": 14700.0, "beta": 4.15}]


def _sector_rec(**kw):
    port_df, held_data, port_risk, h_rets, pv, gd = make_risk_advisor_inputs(_SECTOR_ROWS)
    recs = build_risk_advisor_recommendations(port_df, held_data, port_risk, h_rets, pv, gd, **kw)
    return find_rec(recs, "sector_concentration")


def _beta_rec(**kw):
    port_df, held_data, port_risk, h_rets, pv, gd = make_risk_advisor_inputs(
        _BETA_ROWS, beta=2.46, portfolio_value=24500.0)
    recs = build_risk_advisor_recommendations(port_df, held_data, port_risk, h_rets, pv, gd, **kw)
    return find_rec(recs, "beta")


# ── sector rec ────────────────────────────────────────────────────────────────

def test_sector_line_only_with_trades_unread_and_candidates():
    rec = _sector_rec(trades_df=None, trades_unread=True)
    assert rec["trim_candidates"]
    assert rec["trim_unscored_note"] == _SECTOR_LINE


def test_sector_default_call_unchanged():
    rec = _sector_rec(trades_df=None)
    assert rec["trim_unscored_note"] is None
    rec2 = _sector_rec(trades_df=None, trades_unread=False)
    assert rec2["trim_unscored_note"] is None


def test_sector_line_appends_after_an_existing_unscored_note():
    rows = _SECTOR_ROWS + [{"ticker": "NOSCORE", "weight": 5.0, "market_value": 5_000.0,
                            "sector": "Tech", "score": None}]
    port_df, held_data, port_risk, h_rets, pv, gd = make_risk_advisor_inputs(rows)
    plain = find_rec(build_risk_advisor_recommendations(
        port_df, held_data, port_risk, h_rets, pv, gd), "sector_concentration")
    unread = find_rec(build_risk_advisor_recommendations(
        port_df, held_data, port_risk, h_rets, pv, gd, trades_unread=True), "sector_concentration")
    assert plain["trim_unscored_note"].startswith("Not ranked in the trim order")
    assert unread["trim_unscored_note"] == plain["trim_unscored_note"] + " " + _SECTOR_LINE


def test_sector_no_line_without_trim_candidates():
    # every member unscored -> no trim candidates -> nothing to say about same-day buys
    rows = [{"ticker": "A", "weight": 20.0, "market_value": 20_000.0, "sector": "Tech", "score": None},
            {"ticker": "B", "weight": 20.0, "market_value": 20_000.0, "sector": "Tech", "score": None}]
    port_df, held_data, port_risk, h_rets, pv, gd = make_risk_advisor_inputs(rows)
    rec = find_rec(build_risk_advisor_recommendations(
        port_df, held_data, port_risk, h_rets, pv, gd, trades_unread=True), "sector_concentration")
    assert rec["trim_candidates"] == []
    assert _SECTOR_LINE not in (rec["trim_unscored_note"] or "")


def test_sector_unread_changes_nothing_but_the_note():
    a = _sector_rec(trades_df=None)
    b = _sector_rec(trades_df=None, trades_unread=True)
    a2, b2 = dict(a), dict(b)
    a2.pop("trim_unscored_note"); b2.pop("trim_unscored_note")
    assert a2 == b2


def test_concentration_build_takes_the_keyword_directly():
    port_df, held_data, _risk, _h, pv, gd = make_risk_advisor_inputs(_SECTOR_ROWS)
    recs = cr.build(port_df, held_data, pv, gd, trades_unread=True)
    rec = next(r for r in recs if r["type"] == "sector_concentration")
    assert rec["trim_unscored_note"] == _SECTOR_LINE


# ── beta rec ──────────────────────────────────────────────────────────────────

def test_beta_line_only_with_trades_unread_and_a_named_trim():
    plain = _beta_rec()
    unread = _beta_rec(trades_unread=True)
    assert _BETA_LINE not in plain["recommendation"]
    assert _BETA_LINE in unread["recommendation"]
    # after the sell sentence, before the closing cash-funded paragraph
    assert unread["recommendation"].index("Sell ") < unread["recommendation"].index(_BETA_LINE)
    assert unread["recommendation"].index(_BETA_LINE) < unread["recommendation"].index("A cash-funded add")


def test_beta_unread_changes_only_the_recommendation_text():
    plain, unread = _beta_rec(), _beta_rec(trades_unread=True)
    assert unread["recommendation"].replace(_BETA_LINE, "") == plain["recommendation"]
    assert {k: v for k, v in plain.items() if k != "recommendation"} == \
           {k: v for k, v in unread.items() if k != "recommendation"}


def test_beta_no_line_when_no_trim_is_named():
    # a beta rec with no trim candidate (no per-name beta data) names no trim -> no line
    port_df, held_data, port_risk, h_rets, pv, gd = make_risk_advisor_inputs(
        [{"ticker": "HIGH", "weight": 60.0, "market_value": 14700.0, "beta": None}],
        beta=2.46, portfolio_value=24500.0)
    rec = find_rec(build_risk_advisor_recommendations(
        port_df, held_data, port_risk, h_rets, pv, gd, trades_unread=True), "beta")
    assert rec is not None
    assert _BETA_LINE not in rec["recommendation"]


# ── bought_today_tickers unchanged ────────────────────────────────────────────

def test_bought_today_tickers_unchanged():
    assert cr.bought_today_tickers(None) == set()
    assert cr.bought_today_tickers(pd.DataFrame()) == set()


# ── bundle + app wiring ───────────────────────────────────────────────────────

def test_build_risk_bundle_threads_trades_unread_to_both_builds():
    import inspect
    sig = inspect.signature(hrs.build_risk_bundle)
    p = sig.parameters["trades_unread"]
    assert p.kind is inspect.Parameter.KEYWORD_ONLY and p.default is False
    src = (ROOT / "stock_analyzer" / "home_risk_synthesis.py").read_text(encoding="utf-8")
    assert src.count("trades_unread=trades_unread") == 2


def test_home_call_passes_the_strict_journal_and_trades_unread():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    i = src.index("_rb = home_risk_synthesis.build_risk_bundle(")
    block = src[i:i + 1200]
    assert "_hd_trades," in block
    assert 'st.session_state.get("trades_df")' not in block
    assert "trades_unread=(_hd_trades is None)" in block

"""R7 C4 (docs/plans/r7-failed-reads.md section 3 "C4"; register rows RiskBudgetYoung
and MacroGap f/u leg 7).

RiskBudgetYoung: `portfolio_intelligence.risk_budget` cut the book listwise
(`pd.DataFrame(series).dropna()`), so ONE young holding shrank the Risk Budget /
Structural Scan volatility to that name's few days, with no caption. It now builds
the return matrix from `risk_window.classify_holdings(... min_returns=BETA_MIN_RETURNS)`
COUNTED holdings only and returns two additive keys: `left_out` (the young / unpriced
names, sorted by ticker, each with the reason classify_holdings gives) and `n_days`
(trading days in the matrix). Every old key keeps its meaning for a fully counted book.

MacroGap leg 7: a test that pins the `port_df["Sector"].isin(affected_sectors)`
crossing in `daily_briefing._review_list` for a held row whose provider label was
translated by sector_vocab to the curated name the macro block set is keyed on.
"""
import datetime
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import portfolio, portfolio_intelligence, sector_vocab
from stock_analyzer import daily_briefing as db
from stock_analyzer.constants import BETA_MIN_RETURNS
from stock_analyzer.macro_calendar import HIGH as MC_HIGH, affected_sectors
from tests.conftest import make_port_df

pytestmark = pytest.mark.fast

_N_FULL = 120   # closes for an old holding


def _frame(n_closes, seed, start="2026-01-02"):
    """A Close frame of n_closes business days ENDING on the same last session for
    every holding (so a young name's closes sit at the tail of the old names')."""
    end = pd.Timestamp("2026-06-30")
    idx = pd.bdate_range(end=end, periods=n_closes)
    rng = np.random.default_rng(seed)
    close = 100.0 * np.cumprod(1.0 + rng.normal(0.0005, 0.015, n_closes))
    return pd.DataFrame({"Close": close}, index=idx)


def _book(young_closes=None):
    held = {
        "AAA": {"df": _frame(_N_FULL, 1)},
        "BBB": {"history": _frame(_N_FULL, 2)},
        "CCC": {"df": _frame(_N_FULL, 3)},
    }
    if young_closes is not None:
        held["YNG"] = {"df": _frame(young_closes, 4)}
    return held


_W = {"AAA": 30.0, "BBB": 25.0, "CCC": 20.0, "YNG": 15.0}


def _head_risk_budget(held_data, weights, trading_days=252):
    """The pre-C4 body, verbatim, as the pinned reference for a fully counted book."""
    series = {}
    for ticker, data in held_data.items():
        hist = data.get("df") if data.get("df") is not None else data.get("history")
        if hist is not None and not hist.empty and "Close" in hist.columns:
            series[ticker] = hist["Close"]
    prices = pd.DataFrame(series).dropna()
    returns = prices.pct_change().dropna()
    vol = returns.std() * (trading_days ** 0.5)
    corr = returns.corr()
    tickers = [t for t in returns.columns.tolist() if float(weights.get(t, 0.0) or 0.0) >= 0]
    w = np.array([float(weights.get(t, 0.0) or 0.0) / 100.0 for t in tickers])
    vol_arr = vol[tickers].values
    corr_arr = corr.loc[tickers, tickers].values
    Sigma = np.outer(vol_arr, vol_arr) * corr_arr
    port_var = float(w @ Sigma @ w)
    port_vol = port_var ** 0.5 if port_var > 0 else 0.0
    mcr = (Sigma @ w) / port_vol
    rc_pct = w * mcr / port_vol * 100
    positions = []
    for i, t in enumerate(tickers):
        w_pct = round(float(weights.get(t, 0.0) or 0.0), 1)
        positions.append({
            "ticker": t, "weight_pct": w_pct,
            "risk_pct": round(float(rc_pct[i]), 1),
            "vol_annualized_pct": round(float(vol_arr[i] * 100), 1),
            "risk_to_weight_ratio": round(float(rc_pct[i]) / w_pct, 2) if w_pct > 0 else None,
        })
    positions.sort(key=lambda p: -p["risk_pct"])
    return {"positions": positions,
            "portfolio_vol_annualized_pct": round(port_vol * 100, 1),
            "n_included": len(tickers)}


# -- RiskBudgetYoung ---------------------------------------------------------------

def test_a_ten_day_old_holding_is_left_out_and_named():
    young = portfolio_intelligence.risk_budget(_book(young_closes=10), _W)
    assert [x["ticker"] for x in young["left_out"]] == ["YNG"]
    assert young["left_out"][0]["reason"] == "short_history"
    assert young["left_out"][0]["n_returns"] == 9
    assert "YNG" not in [p["ticker"] for p in young["positions"]]
    assert young["n_included"] == 3


def test_budget_over_the_counted_set_equals_the_budget_without_the_young_name():
    with_young = portfolio_intelligence.risk_budget(_book(young_closes=10), _W)
    without = portfolio_intelligence.risk_budget(_book(), _W)
    assert with_young["positions"] == without["positions"]
    assert with_young["portfolio_vol_annualized_pct"] == without["portfolio_vol_annualized_pct"]
    assert with_young["n_included"] == without["n_included"] == 3
    # not the 9-day listwise cut the old code produced
    old = _head_risk_budget(_book(young_closes=10), _W)
    assert old["portfolio_vol_annualized_pct"] != with_young["portfolio_vol_annualized_pct"]


def test_n_days_is_the_trading_days_in_the_matrix():
    full = portfolio_intelligence.risk_budget(_book(), _W)
    assert full["n_days"] == _N_FULL - 1
    young = portfolio_intelligence.risk_budget(_book(young_closes=10), _W)
    assert young["n_days"] == _N_FULL - 1   # the young name no longer shortens it


def test_a_counted_late_starter_still_sets_the_window_and_n_days_says_so():
    # 25 closes = 24 returns >= BETA_MIN_RETURNS: counted, so it stays in; the matrix
    # is still joint over the counted set, and n_days discloses the shortened window.
    out = portfolio_intelligence.risk_budget(_book(young_closes=BETA_MIN_RETURNS + 5), _W)
    assert out["left_out"] == []
    assert out["n_included"] == 4
    assert out["n_days"] == BETA_MIN_RETURNS + 4


def test_the_count_boundary_is_beta_min_returns():
    just_under = portfolio_intelligence.risk_budget(_book(young_closes=BETA_MIN_RETURNS), _W)   # 19 returns
    assert [x["ticker"] for x in just_under["left_out"]] == ["YNG"]
    at = portfolio_intelligence.risk_budget(_book(young_closes=BETA_MIN_RETURNS + 1), _W)       # 20 returns
    assert at["left_out"] == [] and at["n_included"] == 4


def test_full_book_matches_the_pinned_head_result_and_adds_only_the_new_keys():
    held = _book(young_closes=60)   # all counted
    new = portfolio_intelligence.risk_budget(held, _W)
    old = _head_risk_budget(held, _W)
    assert new["left_out"] == []
    for k in ("positions", "portfolio_vol_annualized_pct", "n_included"):
        assert new[k] == old[k], k
    assert set(new) == set(old) | {"left_out", "n_days"}


def test_full_book_without_a_young_name_matches_head_too():
    held = _book()
    new = portfolio_intelligence.risk_budget(held, _W)
    old = _head_risk_budget(held, _W)
    for k in ("positions", "portfolio_vol_annualized_pct", "n_included"):
        assert new[k] == old[k], k


def test_a_holding_with_no_prices_is_left_out_as_no_prices():
    held = _book()
    held["NOP"] = {"df": pd.DataFrame({"Close": []})}
    held["NIL"] = {}
    out = portfolio_intelligence.risk_budget(held, {**_W, "NOP": 5.0, "NIL": 5.0})
    assert {x["ticker"]: x["reason"] for x in out["left_out"]} == {
        "NOP": "no_prices", "NIL": "no_prices"}
    assert out["n_included"] == 3


def test_left_out_is_sorted_by_ticker():
    held = _book()
    held["ZZZ"] = {"df": _frame(5, 7)}
    held["MMM"] = {"df": _frame(8, 8)}
    out = portfolio_intelligence.risk_budget(held, _W)
    assert [x["ticker"] for x in out["left_out"]] == ["MMM", "ZZZ"]


def test_fewer_than_two_counted_gives_the_empty_shape_and_names_the_rest():
    held = {"AAA": {"df": _frame(_N_FULL, 1)}, "YNG": {"df": _frame(10, 4)}}
    out = portfolio_intelligence.risk_budget(held, _W)
    assert out["positions"] == []
    assert out["portfolio_vol_annualized_pct"] is None
    assert out["n_included"] == 0
    assert out["n_days"] == 0
    assert [x["ticker"] for x in out["left_out"]] == ["YNG"]


def test_nothing_counted_and_empty_input_never_raise():
    young_only = {"A": {"df": _frame(5, 1)}, "B": {"df": _frame(6, 2)}}
    out = portfolio_intelligence.risk_budget(young_only, {"A": 50.0, "B": 50.0})
    assert out["positions"] == [] and out["n_included"] == 0
    assert [x["ticker"] for x in out["left_out"]] == ["A", "B"]
    for bad in (None, {}):
        o = portfolio_intelligence.risk_budget(bad, _W)
        assert o["positions"] == [] and o["left_out"] == [] and o["n_days"] == 0
    o = portfolio_intelligence.risk_budget({"A": "not a dict"}, _W)
    assert o["positions"] == []


# -- MacroGap f/u leg 7: the macro-exposure `isin` crossing ----------------------------

_TODAY = datetime.date(2026, 11, 27)


def _macro_item(port_df):
    ev = {"date": (_TODAY + datetime.timedelta(days=1)).isoformat(),
          "impact": MC_HIGH, "category": "Inflation", "event": "CPI",
          "affected_tickers": []}
    # A4 C3b-1: ZZFIN's 40% would also draw a single-name concentration trim that outsells the
    # macro trim these tests pin (the merge is pinned in test_concentration_trim_brief).
    with patch("stock_analyzer.concentration_trim.review_items", return_value=[]):
        items = db._review_list(port_df, [], [ev], {}, _TODAY,
                                portfolio_value=10_000.0, act_today=[], macro_exclude=None)
    return [i for i in items if i.get("icon") == "🌐"]


def _book_with_sector(label_for_zzfin):
    rows = [
        {"ticker": "ZZFIN", "weight": 40.0, "sector": label_for_zzfin, "score": 60.0},
        {"ticker": "OTHER", "weight": 60.0, "sector": "Healthcare", "score": 70.0},
    ]
    return make_port_df(rows)


def test_leg7_precondition_the_translation_and_the_event_are_what_the_test_assumes():
    assert "ZZFIN" not in portfolio.TICKER_SECTORS
    assert sector_vocab.to_curated("Financial Services") == "Financials"
    assert portfolio.resolve_sector("ZZFIN", "Financial Services") == "Financials"
    assert "Financials" in affected_sectors("Inflation")
    assert "Healthcare" not in affected_sectors("Inflation")


def test_leg7_a_translated_held_row_crosses_the_isin_and_counts_toward_exposure():
    translated = portfolio.resolve_sector("ZZFIN", "Financial Services")
    macro = _macro_item(_book_with_sector(translated))
    assert macro, "the macro card must exist: the translated row is in the affected set"
    action = macro[0].get("action") or {}
    # 40% affected exposure sits in the sized-trim band (not broad), so the card
    # proposes a protective trim and the only affected name is ZZFIN.
    assert action.get("type") == "PROTECTIVE_TRIM"
    assert action.get("trim_ticker") == "ZZFIN"


def test_leg7_an_untranslated_provider_label_does_not_cross_the_isin():
    # The reason sector_vocab exists: the raw provider label is not in the curated
    # block set, so membership would pass it silently (MacroGap, 2026-11-03).
    macro = _macro_item(_book_with_sector("Financial Services"))
    for m in macro:
        assert (m.get("action") or {}).get("trim_ticker") != "ZZFIN"

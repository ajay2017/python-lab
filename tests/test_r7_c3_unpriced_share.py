"""R7 C3: the unpriced share of the book (RiskNoPriceShare, UnpricedBookBeta's G-06 leg,
SectorTrimUnpriced, QuickResearchUnpriced, MacroGap leg 2).

Spec: docs/plans/r7-failed-reads.md section 3 "C3" and 3a "C3 G-06 wiring design". The pure
module `stock_analyzer/unpriced_share.py` is the REAL code in every test; only the I/O boundary
(db, providers, bundles) is patched in the cron tests, as in tests/test_beta_gate_grow_today.py
and tests/test_risk_young_holding_headless.py. Every boundary is read from `constants.py`.
"""
import ast
import copy
import importlib
import logging
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

for _mod in ("streamlit", "vaderSentiment", "vaderSentiment.vaderSentiment"):
    if _mod not in sys.modules:
        try:
            importlib.import_module(_mod)
        except ImportError:
            sys.modules[_mod] = MagicMock()

from stock_analyzer import (  # noqa: E402
    analysis_fit_hold, buy_check_state, concentration_recs, gate_ledger, portfolio,
    redeploy_buy_check, sector_unpriced, unpriced_share,
)
from stock_analyzer import daily_briefing as dbr  # noqa: E402
from stock_analyzer import headless_alert_engine as hae  # noqa: E402
from stock_analyzer.buy_check_state import UNPRICED_ALL  # noqa: E402
from stock_analyzer.constants import (  # noqa: E402
    PORTFOLIO_BETA_CEILING,
    PORTFOLIO_RISK_UNMEASURED_MAX_PCT as CAP,
    SECTOR_CEILING,
    TICKER_BETA_CRITICAL,
    UNCLASSIFIED_SECTOR,
)
from stock_analyzer.watchlist_advisor import _portfolio_risk_gate  # noqa: E402
from tests._ast_cache import shared_tree  # noqa: E402
from tests.conftest import make_port_df  # noqa: E402
from tests.test_beta_gate_grow_today import (  # noqa: E402
    _OpenClock, _fit, _pick_scn, _run, _tickers, _with_beta,
)
from tests.test_daily_briefing import _scanner_df  # noqa: E402
from tests.test_grow_today_golden import _TODAY, _bundle, _PCT  # noqa: E402

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
HIGH_BOOK = PORTFOLIO_BETA_CEILING + 0.2
HIGH_TICK = TICKER_BETA_CRITICAL + 0.2          # the "beta 2.0" pick
MID_TICK = TICKER_BETA_CRITICAL - 0.3           # the "beta 1.5" pick (under the critical line)
_NOW = datetime(2026, 10, 15, 10, 30, tzinfo=ZoneInfo("America/New_York"))
_H = "stock_analyzer.headless_alert_engine."
_COV0 = {"state": "full", "unmeasured_pct": 0.0}


# ── fixtures: a 100,000 book of two priced names plus one unpriced holding ────
def _priced_df(priced_value):
    """Two priced names worth `priced_value` together (no unpriced name in the frame)."""
    half = priced_value / 2.0
    return make_port_df([
        {"ticker": "AAA", "weight": 50.0, "sector": "Tech", "shares": half / 100.0, "price": 100.0},
        {"ticker": "BBB", "weight": 50.0, "sector": "Tech", "shares": half / 100.0, "price": 100.0},
    ])


def _hold_rows(priced_value, unpriced_cost, *, name="NVDA", shares=100.0):
    """The holdings rows (journal shape): two priced names and one the frame left out,
    worth `unpriced_cost` at cost. NVDA is curated (Semiconductors), a different sector from
    the Energy / Healthcare picks the Grow Today fixtures use."""
    half = priced_value / 2.0
    return [
        {"Ticker": "AAA", "Shares": half / 100.0, "Avg Cost ($)": 80.0},
        {"Ticker": "BBB", "Shares": half / 100.0, "Avg Cost ($)": 80.0},
        {"Ticker": name, "Shares": shares, "Avg Cost ($)": unpriced_cost / shares},
    ]


def _book(unpriced_cost):
    """(rows, port_df) for a 100,000-at-cost book whose unpriced holding is `unpriced_cost`."""
    p = 100_000.0 - unpriced_cost
    return _hold_rows(p, unpriced_cost), _priced_df(p)


def _risk(beta=1.2, young=0.0):
    return {"beta": beta, "coverage": {"state": "full", "unmeasured_pct": young}}


# ═════════════════════════════ estimate ═════════════════════════════════════
def test_estimate_fifteen_percent_unpriced():
    rows = _hold_rows(85_000.0, 15_000.0)
    est = unpriced_share.estimate(rows, {"NVDA": "Semiconductors"}, 85_000.0)
    assert est == {"pct": 15.0, "names": ["NVDA"], "unknown": []}


def test_estimate_reads_a_frame_and_lowercase_keys_alike():
    rows = _hold_rows(85_000.0, 15_000.0)
    as_frame = unpriced_share.estimate(pd.DataFrame(rows), {"NVDA": "S"}, 85_000.0)
    lower = [{"ticker": r["Ticker"], "shares": r["Shares"], "avg_cost": r["Avg Cost ($)"]}
             for r in rows]
    assert as_frame["pct"] == 15.0
    assert unpriced_share.estimate(lower, {"NVDA": "S"}, 85_000.0)["pct"] == 15.0


def test_estimate_two_names_sum_their_costs():
    rows = _hold_rows(80_000.0, 12_000.0) + [
        {"Ticker": "AMD", "Shares": 50.0, "Avg Cost ($)": 160.0}]          # 8,000 at cost
    est = unpriced_share.estimate(rows, {"NVDA": "S", "AMD": "S"}, 80_000.0)
    assert est["pct"] == pytest.approx(20.0) and est["names"] == ["AMD", "NVDA"]


@pytest.mark.parametrize("rows", [
    ["NVDA"],                                                          # a bare ticker string
    [{"Ticker": "NVDA", "Shares": 100.0, "Avg Cost ($)": 0}],          # cost 0
    [{"Ticker": "NVDA", "Shares": 100.0, "Avg Cost ($)": -5.0}],      # cost negative
    [{"Ticker": "NVDA", "Shares": 100.0, "Avg Cost ($)": float("nan")}],
    [{"Ticker": "NVDA", "Shares": 100.0, "Avg Cost ($)": None}],
    [{"Ticker": "NVDA", "Shares": 100.0}],                             # cost missing
    [{"Ticker": "NVDA", "Shares": None, "Avg Cost ($)": 150.0}],       # shares unreadable
    [{"Ticker": "NVDA", "Shares": 0, "Avg Cost ($)": 150.0}],
    [{"Ticker": "NVDA", "Shares": "x", "Avg Cost ($)": 150.0}],
    [{"Ticker": "OTHER", "Shares": 100.0, "Avg Cost ($)": 150.0}],     # no row for the name
    None,
])
def test_estimate_unknown_cases_fail_closed(rows):
    est = unpriced_share.estimate(rows, {"NVDA": "Semiconductors"}, 85_000.0)
    assert est == {"pct": None, "names": ["NVDA"], "unknown": ["NVDA"]}


@pytest.mark.parametrize("pv", [None, 0, -1.0, float("nan"), float("inf"), "x", True])
def test_estimate_priced_value_not_usable_makes_every_name_unknown(pv):
    est = unpriced_share.estimate(_hold_rows(85_000.0, 15_000.0), {"NVDA": "S"}, pv)
    assert est["pct"] is None and est["unknown"] == ["NVDA"]


def test_estimate_one_unusable_name_among_usable_ones_reads_the_whole_estimate_unknown():
    rows = _hold_rows(80_000.0, 12_000.0) + [{"Ticker": "AMD", "Shares": 50.0}]
    est = unpriced_share.estimate(rows, {"NVDA": "S", "AMD": "S"}, 80_000.0)
    assert est["pct"] is None and est["unknown"] == ["AMD"] and est["names"] == ["AMD", "NVDA"]


def test_estimate_none_unpriced_is_none_and_empty_is_zero():
    rows = _hold_rows(85_000.0, 15_000.0)
    assert unpriced_share.estimate(rows, None, 85_000.0) is None
    assert unpriced_share.estimate(rows, "NVDA", 85_000.0) is None
    assert unpriced_share.estimate(rows, {}, 85_000.0) == {"pct": 0.0, "names": [], "unknown": []}


def test_estimate_never_mutates_and_never_raises():
    rows = _hold_rows(85_000.0, 15_000.0)
    before = copy.deepcopy(rows)
    unpriced_share.estimate(rows, {"NVDA": "S"}, 85_000.0)
    assert rows == before
    for bad in (object(), 7, [object()], [None], [{"Ticker": object()}]):
        unpriced_share.estimate(bad, {"NVDA": "S"}, 85_000.0)   # must not raise
    assert unpriced_share.estimate([], {object(): "S"}, 85_000.0) is not None


# ═════════════════════════════ priced_value ═════════════════════════════════
def test_priced_value_sums_market_value_and_reads_unusable_as_none():
    assert unpriced_share.priced_value(_priced_df(85_000.0)) == pytest.approx(85_000.0)
    assert unpriced_share.priced_value(None) is None
    assert unpriced_share.priced_value(pd.DataFrame()) is None
    assert unpriced_share.priced_value(pd.DataFrame({"Ticker": ["A"]})) is None
    assert unpriced_share.priced_value(pd.DataFrame({"Market Value": [0.0, 0.0]})) is None
    assert unpriced_share.priced_value(pd.DataFrame({"Market Value": [float("nan")]})) is None
    nan_row = pd.DataFrame({"Market Value": [50.0, float("nan")]})
    assert unpriced_share.priced_value(nan_row) == 50.0     # a NaN row adds nothing


# ═════════════════════════════ combined / over_cap ══════════════════════════
def test_combined_unmeasured_rescales_the_young_share_onto_the_whole_book():
    est = {"pct": 5.0, "names": ["X"], "unknown": []}
    assert unpriced_share.combined_unmeasured({"unmeasured_pct": 5.2}, est) == pytest.approx(9.94)
    assert unpriced_share.combined_unmeasured({"unmeasured_pct": 6.0}, est) == pytest.approx(10.7)
    assert unpriced_share.combined_unmeasured({"unmeasured_pct": 0.0}, est) == pytest.approx(5.0)


@pytest.mark.parametrize("cov,est", [
    (None, {"pct": 5.0}), ({}, {"pct": 5.0}), ({"unmeasured_pct": None}, {"pct": 5.0}),
    ({"unmeasured_pct": float("nan")}, {"pct": 5.0}), ({"unmeasured_pct": True}, {"pct": 5.0}),
    ({"unmeasured_pct": 1.0}, {"pct": None}), ({"unmeasured_pct": 1.0}, None),
    ("x", {"pct": 5.0}), ({"unmeasured_pct": 1.0}, "x"),
])
def test_combined_unmeasured_none_when_either_side_is_unknown(cov, est):
    assert unpriced_share.combined_unmeasured(cov, est) is None


def test_young_plus_unpriced_is_rescaled_not_summed():
    # young 5.2% + 5% unpriced: a plain sum is 10.2 (over), the rescaled share is 9.94 (not)
    est = {"pct": 5.0, "names": ["X"], "unknown": []}
    young_ok, young_over = {"unmeasured_pct": 5.2}, {"unmeasured_pct": 6.0}
    assert 5.2 + 5.0 > CAP
    assert unpriced_share.over_cap(young_ok, est) is False
    assert unpriced_share.over_cap(young_over, est) is True


def test_over_cap_boundary_is_inclusive_at_the_cap():
    at = {"pct": CAP, "names": ["X"], "unknown": []}
    over = {"pct": CAP + 0.001, "names": ["X"], "unknown": []}
    assert unpriced_share.over_cap(_COV0, at) is False
    assert unpriced_share.over_cap(_COV0, over) is True


def test_over_cap_float_sum_that_lands_on_the_cap_is_not_over():
    # young + unpriced rescaled comes out a hair above 10.0 in floating point
    est = {"pct": 0.01, "names": ["X"], "unknown": []}
    cov = {"unmeasured_pct": 9.990999099909994}
    combined = unpriced_share.combined_unmeasured(cov, est)
    assert combined > CAP and combined - CAP < 1e-9      # the premise: a float artefact
    assert unpriced_share.over_cap(cov, est) is False


def test_over_cap_false_without_names_or_est_and_true_when_unreadable():
    assert unpriced_share.over_cap(_COV0, None) is False
    assert unpriced_share.over_cap(_COV0, {"pct": 0.0, "names": [], "unknown": []}) is False
    assert unpriced_share.over_cap(_COV0, {"pct": None, "names": ["X"], "unknown": ["X"]}) is True
    assert unpriced_share.over_cap(None, {"pct": 1.0, "names": ["X"], "unknown": []}) is True
    assert unpriced_share.over_cap({}, {"pct": 1.0, "names": ["X"], "unknown": []}) is True
    assert unpriced_share.over_cap(_COV0, "garbage") is False


# ═════════════════════════════ beta_fit (the one G-06 producer) ═════════════
def _gt(rows, port_df, port_risk, *, newx_beta=HIGH_TICK, cost_rows=None):
    """Grow Today for the ZNEWX / ZCTRL fixture with the pair beta_fit builds."""
    bf = unpriced_share.beta_fit(port_risk, rows, port_df, cost_rows=cost_rows)
    return bf, _run(_pick_scn(newx_beta), bf)


def test_beta_fit_passes_through_when_nothing_is_unpriced():
    rows = _hold_rows(100_000.0, 1.0)[:2]
    pdf = _priced_df(100_000.0)
    out = unpriced_share.beta_fit(_risk(1.2), rows, pdf)
    assert out["portfolio_beta"] == 1.2 and out["beta_unpriced"] is None
    assert out["fit_state"] == buy_check_state.fit_state(rows, pdf)
    assert unpriced_share.beta_fit(_risk(None), rows, pdf)["portfolio_beta"] is None
    assert unpriced_share.beta_fit(None, rows, pdf)["portfolio_beta"] is None
    assert unpriced_share.beta_fit({"beta": float("nan")}, rows, pdf)["portfolio_beta"] is None


def test_unpriced_15_percent_holds_a_beta_2_pick_as_beta_unknown_and_passes_a_beta_1_5_pick():
    rows, pdf = _book(15_000.0)
    bf, grow = _gt(rows, pdf, _risk(1.2))
    assert bf["portfolio_beta"] is None
    assert bf["beta_unpriced"] == {"names": ["NVDA"], "unknown": [], "pct": 15.0,
                                   "combined_pct": 15.0}
    assert "ZNEWX" not in _tickers(grow["new_picks"])
    held = next(i for i in grow["beta_unknown_picks"] if i["ticker"] == "ZNEWX")
    assert held["gate_id"] is None and held["kind"] == "beta_unknown"
    assert grow["beta_blocked_picks"] == []
    _, grow15 = _gt(rows, pdf, _risk(1.2), newx_beta=MID_TICK)
    assert "ZNEWX" in _tickers(grow15["new_picks"])
    assert grow15["beta_unknown_picks"] == []
    assert "ZCTRL" in _tickers(grow["new_picks"])        # the control name is untouched


def test_ten_percent_boundary_through_grow_today():
    for cost, held in ((10_000.0, False), (10_001.0, True)):
        rows, pdf = _book(cost)
        bf, grow = _gt(rows, pdf, _risk(1.2))
        assert (bf["portfolio_beta"] is None) is held, cost
        assert ("ZNEWX" in _tickers(grow["beta_unknown_picks"])) is held, cost
        assert ("ZNEWX" in _tickers(grow["new_picks"])) is (not held), cost


def test_young_plus_unpriced_through_beta_fit_is_rescaled():
    rows, pdf = _book(5_000.0)                       # 5.0% unpriced
    assert unpriced_share.beta_fit(_risk(1.2, young=5.2), rows, pdf)["portfolio_beta"] == 1.2
    masked = unpriced_share.beta_fit(_risk(1.2, young=6.0), rows, pdf)
    assert masked["portfolio_beta"] is None
    assert masked["beta_unpriced"]["combined_pct"] == pytest.approx(10.7)


@pytest.mark.parametrize("shape", ["string_rows", "missing_cost", "zero_cost", "nan_cost"])
def test_unknown_cost_is_held(shape):
    rows, pdf = _book(5_000.0)                       # well under the cap IF the cost were read
    if shape == "string_rows":
        rows = [r["Ticker"] for r in rows]
    else:
        bad = {"missing_cost": None, "zero_cost": 0, "nan_cost": float("nan")}[shape]
        for r in rows:
            if r["Ticker"] == "NVDA":
                if bad is None:
                    del r["Avg Cost ($)"]
                else:
                    r["Avg Cost ($)"] = bad
    bf, grow = _gt(rows, pdf, _risk(1.2))
    assert bf["portfolio_beta"] is None and bf["beta_unpriced"]["unknown"] == ["NVDA"]
    assert "ZNEWX" in _tickers(grow["beta_unknown_picks"])


@pytest.mark.parametrize("cov", [None, {}, {"state": "full"}, {"unmeasured_pct": None}])
def test_coverage_missing_with_an_unpriced_name_is_held(cov):
    rows, pdf = _book(5_000.0)
    out = unpriced_share.beta_fit({"beta": 1.2, "coverage": cov}, rows, pdf)
    assert out["portfolio_beta"] is None and out["beta_unpriced"] is not None
    nokey = unpriced_share.beta_fit({"beta": 1.2}, rows, pdf)
    assert nokey["portfolio_beta"] is None


def test_priced_book_below_the_cap_is_unchanged_and_a_real_breach_still_ledgers():
    rows, pdf = _book(5_000.0)                       # 5% unpriced, under the cap
    ok = unpriced_share.beta_fit(_risk(1.2), rows, pdf)
    assert ok["portfolio_beta"] == 1.2 and ok["beta_unpriced"] is None
    grow_ok = _run(_pick_scn(HIGH_TICK), ok)
    assert "ZNEWX" in _tickers(grow_ok["new_picks"])
    # a measured breach (book over the ceiling, pick over the critical line) is still G-06
    breach = unpriced_share.beta_fit(_risk(HIGH_BOOK), rows, pdf)
    assert breach["portfolio_beta"] == HIGH_BOOK
    grow_b = _run(_pick_scn(HIGH_TICK), breach)
    assert "ZNEWX" in _tickers(grow_b["beta_blocked_picks"])
    g06 = [r for r in gate_ledger.build_suppression_rows(
        grow_b, rec_date=_TODAY, source="app", tone="bull", sp500_pct=0.8)
        if r["gate_id"] == "G-06g"]
    assert [r["ticker"] for r in g06] == ["ZNEWX"]


def test_masking_a_survivor_breach_writes_no_ledger_row():
    rows, pdf = _book(15_000.0)
    bf, grow = _gt(rows, pdf, _risk(HIGH_BOOK))       # survivor beta over the ceiling
    assert bf["portfolio_beta"] is None
    assert "ZNEWX" in _tickers(grow["beta_unknown_picks"])
    assert grow["beta_blocked_picks"] == []
    rows_l = gate_ledger.build_suppression_rows(
        grow, rec_date=_TODAY, source="app", tone="bull", sp500_pct=0.8)
    assert [r for r in rows_l if r["gate_id"] in ("G-06", "G-06g")] == []


def test_beta_fit_never_mutates_port_risk_or_the_fit_state():
    rows, pdf = _book(15_000.0)
    pr = _risk(1.2)
    before_pr, before_rows = copy.deepcopy(pr), copy.deepcopy(rows)
    out = unpriced_share.beta_fit(pr, rows, pdf)
    assert pr == before_pr and rows == before_rows
    assert out["fit_state"] == buy_check_state.fit_state(rows, pdf)      # never modified
    assert out["fit_state"]["state"] == "ready"


def test_cost_rows_with_string_held_rows_gives_the_same_verdict_as_full_rows():
    rows, pdf = _book(15_000.0)
    strings = [r["Ticker"] for r in rows]
    full = unpriced_share.beta_fit(_risk(1.2), rows, pdf)
    via_cost = unpriced_share.beta_fit(_risk(1.2), strings, pdf, cost_rows=rows)
    assert via_cost["portfolio_beta"] == full["portfolio_beta"] is None
    assert via_cost["beta_unpriced"] == full["beta_unpriced"]
    assert via_cost["fit_state"] == full["fit_state"]
    # and a book under the cap passes through cost_rows too (the case where string rows
    # without cost_rows would have fail-closed)
    rows5, pdf5 = _book(5_000.0)
    s5 = [r["Ticker"] for r in rows5]
    assert unpriced_share.beta_fit(_risk(1.2), s5, pdf5, cost_rows=rows5)["portfolio_beta"] == 1.2
    assert unpriced_share.beta_fit(_risk(1.2), s5, pdf5)["portfolio_beta"] is None   # no cost


def test_cost_rows_may_be_a_frame():
    rows, pdf = _book(15_000.0)
    out = unpriced_share.beta_fit(_risk(1.2), [r["Ticker"] for r in rows], pdf,
                                  cost_rows=pd.DataFrame(rows))
    assert out["beta_unpriced"]["pct"] == 15.0


def test_weekend_visit_with_one_provider_failing_matches_the_weekday_result():
    # No clock: the same last-close frame and cost give the same answer on any day.
    rows, pdf = _book(15_000.0)
    weekday = pdf.assign(AsOf="2026-12-09")
    weekend = pdf.assign(AsOf="2026-12-12")
    a = unpriced_share.beta_fit(_risk(1.2), rows, weekday)
    b = unpriced_share.beta_fit(_risk(1.2), rows, weekend)
    assert a["portfolio_beta"] is b["portfolio_beta"] is None
    assert a["beta_unpriced"] == b["beta_unpriced"]


def test_unpriced_share_imports_no_clock():
    tree = ast.parse((ROOT / "stock_analyzer" / "unpriced_share.py").read_text(encoding="utf-8"))
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            mods.add((n.module or "").split(".")[-1] if n.level else (n.module or ""))
            mods |= {a.name for a in n.names}
    assert not mods & {"datetime", "time", "market_time", "zoneinfo", "pytz", "now_et",
                       "today_et", "streamlit", "db"}, mods


def test_an_exception_inside_beta_fit_blanks_the_beta():
    rows, pdf = _book(15_000.0)
    with patch.object(unpriced_share, "estimate", side_effect=RuntimeError("boom")):
        out = unpriced_share.beta_fit(_risk(1.2), rows, pdf)
    assert out["portfolio_beta"] is None
    assert out["fit_state"] == buy_check_state.fit_state(rows, pdf)      # still the real fit
    with patch.object(unpriced_share.buy_check_state, "fit_state", side_effect=RuntimeError("x")):
        out2 = unpriced_share.beta_fit(_risk(1.2), rows, pdf)
    assert out2["portfolio_beta"] is None
    assert out2["fit_state"]["state"] == buy_check_state.FIT_UNKNOWN
    assert unpriced_share.beta_fit(object(), object(), object())["portfolio_beta"] is None


def test_an_estimate_that_comes_back_none_for_a_ready_unpriced_book_fails_closed():
    rows, pdf = _book(5_000.0)
    with patch.object(unpriced_share, "_estimate_for", return_value=None):
        out = unpriced_share.beta_fit(_risk(1.2), rows, pdf)
    assert out["portfolio_beta"] is None and out["beta_unpriced"]["names"] == ["NVDA"]


@pytest.mark.parametrize("state_rows,state_df", [(None, None), ([], None)])
def test_unready_fit_states_leave_the_beta_alone(state_rows, state_df):
    # unknown / flat: `fit_state` already speaks (fit_unknown hold / flat pass); the beta is
    # read as before and nothing is estimated
    out = unpriced_share.beta_fit(_risk(1.2), state_rows, state_df)
    assert out["portfolio_beta"] == 1.2 and out["beta_unpriced"] is None


# ═════════════════════════════ the owner's 12-09 test, at Brief level ════════
def _brief(bf, *, newx_beta=HIGH_TICK, derisk=True):
    s = _pick_scn(newx_beta)
    ctx = {"tone": s["tone"], "sp500_pct": s["pct"], "nasdaq_pct": s["pct"] * 1.2,
           "leading_sectors": [], "tone_available": True}
    card = {"ticker": "AAA", "action": "TRIM - Risk-Off", "directive": "d", "why": "w",
            "trigger": "t", "weight": 10.0, "pnl_pct": 1.0, "trim_shares": 1}
    with patch.object(dbr.exit_advisor, "assess_risk_off_derisk",
                      lambda *a, **k: [dict(card)] if derisk else []):
        return dbr.build_daily_briefing(
            port_df=_priced_df(100_000.0), alert_list=[], risk_recs=[], news_items=[],
            macro_events=[], held_data={}, scanner_results=_scanner_df(s["rows"]),
            portfolio_value=100_000.0, today=_TODAY, market_context=ctx,
            grow_composites=s["composites"], beta_fit=bf, now_et=_NOW)


def test_owner_12_09_unpriced_15_percent_holds_the_pick_and_leaves_the_sell_side_untouched():
    rows15, pdf15 = _book(15_000.0)
    rows0, pdf0 = _hold_rows(100_000.0, 1.0)[:2], _priced_df(100_000.0)
    pr = _risk(1.2)
    pr_before = copy.deepcopy(pr)
    priced = _brief(unpriced_share.beta_fit(pr, rows0, pdf0))
    partly = _brief(unpriced_share.beta_fit(pr, rows15, pdf15))
    assert pr == pr_before                                  # port_risk deep-equal, not mutated
    # the G-06 hold: the beta-2.0 pick is held as beta_unknown, the beta-1.5 pick passes
    assert "ZNEWX" in _tickers(priced["grow_today"]["new_picks"])
    assert "ZNEWX" not in _tickers(partly["grow_today"]["new_picks"])
    assert "ZNEWX" in _tickers(partly["grow_today"]["beta_unknown_picks"])
    mid = _brief(unpriced_share.beta_fit(pr, rows15, pdf15), newx_beta=MID_TICK)
    assert "ZNEWX" in _tickers(mid["grow_today"]["new_picks"])
    # risk-off cards, risk_off_armed and every card size are identical to the priced build
    assert priced["risk_off_armed"] is True and partly["risk_off_armed"] is True
    assert partly["act_today"] == priced["act_today"]
    assert partly["review_list"] == priced["review_list"]
    differing = {k for k in priced if priced[k] != partly[k]}
    assert differing == {"grow_today"}
    # Grow Today itself differs only in the held pick (the control name's size is identical)
    gp, gq = priced["grow_today"], partly["grow_today"]
    assert [i for i in gp["new_picks"] if i["ticker"] == "ZCTRL"] == \
           [i for i in gq["new_picks"] if i["ticker"] == "ZCTRL"]


def test_owner_12_09_unarmed_book_is_also_untouched():
    rows15, pdf15 = _book(15_000.0)
    rows0, pdf0 = _hold_rows(100_000.0, 1.0)[:2], _priced_df(100_000.0)
    a = _brief(unpriced_share.beta_fit(_risk(1.2), rows0, pdf0), derisk=False)
    b = _brief(unpriced_share.beta_fit(_risk(1.2), rows15, pdf15), derisk=False)
    assert a["risk_off_armed"] is False and b["risk_off_armed"] is False
    assert {k for k in a if a[k] != b[k]} == {"grow_today"}


# ═════════════════════════════ Watchlist: portfolio_ctx -> the gate ══════════
def test_watchlist_gate_through_analysis_portfolio_ctx_gives_beta_unknown_hard():
    rows, pdf = _book(15_000.0)
    bf = unpriced_share.beta_fit(_risk(1.2), rows, pdf)
    sctx = {"classified": True, "sector": "Healthcare", "weight_pct": 1.0}
    ctx = analysis_fit_hold.portfolio_ctx(sctx, bf)
    assert ctx["portfolio_beta"] is None and ctx["fit_state"]["state"] == "ready"
    gate = _portfolio_risk_gate(HIGH_TICK, ctx)
    assert gate["kind"] == "beta_unknown" and gate["severity"] == "hard"
    ok = _portfolio_risk_gate(MID_TICK, ctx)
    assert ok is None or ok.get("kind") != "beta_unknown"


# ═════════════════════════════ redeploy_buy_check delegate ═══════════════════
def test_beta_fit_inputs_is_the_unpriced_share_producer():
    rows, pdf = _book(15_000.0)
    strings = [r["Ticker"] for r in rows]
    out = redeploy_buy_check.beta_fit_inputs(_risk(1.2), strings, pdf, cost_rows=rows)
    assert out == unpriced_share.beta_fit(_risk(1.2), strings, pdf, cost_rows=rows)
    assert out["portfolio_beta"] is None
    # the old two-argument-free calls keep working (no cost_rows, nothing unpriced)
    rows0, pdf0 = _hold_rows(100_000.0, 1.0)[:2], _priced_df(100_000.0)
    assert redeploy_buy_check.beta_fit_inputs({"beta": 1.2}, rows0, pdf0)["portfolio_beta"] == 1.2
    assert redeploy_buy_check.beta_fit_inputs({}, None, None)["fit_state"]["state"] == \
        buy_check_state.FIT_UNKNOWN


def test_redeploy_headline_holds_a_high_beta_candidate_on_the_masked_beta():
    rows, pdf = _book(15_000.0)
    strings = [r["Ticker"] for r in rows]
    fit = redeploy_buy_check.beta_fit_inputs(_risk(1.2), strings, pdf, cost_rows=rows)
    res = redeploy_buy_check.decide(
        ticker="ZNEWX", bundle={"risk_metrics": {"beta": HIGH_TICK}}, port_df=pdf,
        macro_map={"sectors": set(), "reasons": {}}, trades_read=True, sold_today=set(),
        held={"AAA", "BBB", "NVDA"}, beta_fit=fit,
        news_items=[{"title": "calm", "compound": 0.2}], today=_TODAY, grow_item=None,
        lane="pick")
    checks = [h["check"] for h in res["holds"]]
    assert res["state"] == "held" and "beta_unknown" in checks and "beta" not in checks
    # the same book with the cost unread on the Signals / Analysis path (no cost_rows) is
    # held too (fail closed), never passed on a guess
    nocost = redeploy_buy_check.beta_fit_inputs(_risk(1.2), strings, pdf)
    assert nocost["portfolio_beta"] is None


# ═════════════════════════════ cron: picks + Watchlist lanes ═════════════════
def _cron_ctx(port_risk, rows, pdf):
    return {
        "ok": True, "errors": [], "port_df": pdf, "held_data": {"AAA": {}, "BBB": {}},
        "fragility": None, "spy_6mo": None, "spy_1y": None, "vix": None,
        "holdings_df": pd.DataFrame(rows), "trades_df": pd.DataFrame(), "trades_read": True,
        "port_risk": port_risk,
    }


def _run_picks(ctx, pick_beta):
    bundle = _with_beta(_bundle(80.0), pick_beta)
    scanner = _scanner_df([{"ticker": "ZNEWX", "score": 90.0, "sector": "Healthcare",
                            "price": 100.0}])
    with patch.object(hae, "_build_context", return_value=ctx), \
         patch.object(hae, "datetime", _OpenClock), \
         patch("stock_analyzer.data.fetch_market_indices",
               return_value=[{"short": "S&P 500", "change_pct": 1.5},
                             {"short": "NASDAQ", "change_pct": 1.5}]), \
         patch.object(hae, "load_bundle", return_value=bundle), \
         patch.object(hae, "fetch_risk_free_rate", return_value=0.04), \
         patch("stock_analyzer.data.curate_news_items", return_value=[]), \
         patch("stock_analyzer.macro_calendar.build_macro_calendar", return_value=[]):
        return hae.compute_morning_picks(_TODAY, scanner_results=scanner)


def _run_watchlist(ctx, rows, name_beta):
    seen = {}

    def _rec(ticker, data, portfolio_ctx=None, entry_ctx=None, group_read=None):   # C3: accepts group_read
        seen["ctx"] = portfolio_ctx
        gate = _portfolio_risk_gate(name_beta, portfolio_ctx)
        held = gate is not None and gate.get("severity") == "hard"
        return {"ticker": ticker, "action": "NEAR_ENTRY" if held else "ENTER_NOW",
                "suppression_kind": gate["kind"] if held else None,
                "score": 70.0, "price": 100.0, "entry_lo": 95.0, "entry_hi": 105.0,
                "stop": 90.0, "rr": 2.5, "summary": "s"}

    with patch(_H + "db.load_watchlist_or_none", return_value=["ZNEWX"]), \
         patch(_H + "db.load_holdings_or_none", return_value=pd.DataFrame(rows)), \
         patch(_H + "fetch_risk_free_rate", return_value=0.045), \
         patch(_H + "fetch_spy", return_value=None), \
         patch(_H + "load_bundle", return_value={"sector": "Healthcare"}), \
         patch("stock_analyzer.watchlist_card.build_watchlist_recommendation", side_effect=_rec), \
         patch(_H + "db.load_exit_signals_or_none", return_value=pd.DataFrame()), \
         patch(_H + "db.save_recommendations",
               side_effect=lambda r: {"attempted": len(r), "saved": len(r), "error": None}), \
         patch(_H + "is_trading_day", return_value=True), \
         patch(_H + "_live_entry_context",
               return_value={"market_context": {"tone": "flat", "sp500_pct": -0.2,
                                                "tone_available": True},
                             "macro_events": []}), \
         patch(_H + "db.load_gate_holds_on_day_or_none", return_value={}), \
         patch(_H + "db.load_trades_or_none", return_value=pd.DataFrame()), \
         patch(_H + "db.load_recommendations_or_none", return_value=pd.DataFrame()), \
         patch(_H + "db.load_budget_allocations_or_none", side_effect=lambda day: {}), \
         patch("stock_analyzer.data.fetch_market_indices", side_effect=RuntimeError("no net")), \
         patch("stock_analyzer.macro_calendar.build_macro_calendar",
               side_effect=RuntimeError("no net")):
        return hae.compute_watchlist_entries(_TODAY, ctx=ctx), seen


def test_cron_and_home_hold_the_same_beta_2_name_with_beta_read_false(caplog):
    rows, pdf = _book(15_000.0)
    ctx = _cron_ctx(_risk(1.2), rows, pdf)
    with caplog.at_level(logging.INFO):
        picks = _run_picks(ctx, HIGH_TICK)
        wl, seen = _run_watchlist(ctx, rows, HIGH_TICK)
    # picks lane: held as beta_unknown (as Home's Grow Today does for the same book)
    assert "ZNEWX" not in _tickers(picks["picks"])
    assert picks["diag"]["beta_unknown"] == 1 and picks["diag"]["beta_blocked"] == 0
    # Watchlist lane: the masked beta reads as not read
    assert wl["beta_read"] is False and seen["ctx"]["portfolio_beta"] is None
    assert wl["checks_held"]["beta_unknown"] == ["ZNEWX"]
    # Home's Grow Today holds the same name for the same reason
    home = _run(_pick_scn(HIGH_TICK), unpriced_share.beta_fit(_risk(1.2), rows, pdf))
    assert "ZNEWX" in _tickers(home["beta_unknown_picks"])
    # logged at info, never as an error line
    msgs = [r.getMessage() for r in caplog.records if "beta_unpriced" in r.getMessage()]
    assert len(msgs) >= 2 and all(r.levelno == logging.INFO for r in caplog.records
                                  if "beta_unpriced" in r.getMessage())
    assert not any("beta_unpriced" in e for e in picks.get("errors", []))
    assert not any("beta_unpriced" in e for e in wl.get("errors", []))


def test_cron_below_the_cap_is_unchanged():
    rows, pdf = _book(5_000.0)
    ctx = _cron_ctx(_risk(1.2), rows, pdf)
    picks = _run_picks(ctx, HIGH_TICK)
    assert picks["diag"]["beta_unknown"] == 0
    wl, seen = _run_watchlist(ctx, rows, HIGH_TICK)
    assert wl["beta_read"] is True and seen["ctx"]["portfolio_beta"] == 1.2


def test_cron_unknown_cost_holds_even_on_a_small_unpriced_name():
    rows, pdf = _book(5_000.0)
    for r in rows:
        if r["Ticker"] == "NVDA":
            r["Avg Cost ($)"] = float("nan")
    ctx = _cron_ctx(_risk(1.2), rows, pdf)
    wl, _seen = _run_watchlist(ctx, rows, HIGH_TICK)
    assert wl["beta_read"] is False


# ═════════════════════════════ disclosure / sell_note wording ════════════════
def _est(pct, names=("NVDA",), unknown=()):
    return {"pct": pct, "names": list(names), "unknown": list(unknown)}


def test_disclosure_over_the_limit_no_young_holding_exact_text():
    # young share 0: no "too new to measure" claim (review truth gap)
    text = unpriced_share.disclosure(_COV0, _est(15.0))
    assert text == (
        "Portfolio risk is measured on the priced part of the book (about 85%). "
        "NVDA couldn't be priced; its weight, estimated from cost, is about 15.0%. "
        f"That is more of the book than the {CAP:.0f}% limit allows to go unmeasured, "
        "so treat beta and volatility as incomplete.")
    assert "too new" not in text


def test_disclosure_over_the_limit_with_a_young_holding_exact_text():
    text = unpriced_share.disclosure({"unmeasured_pct": 6.0}, _est(5.0))
    assert text == (
        "Portfolio risk is measured on the priced part of the book (about 95%). "
        "NVDA couldn't be priced; its weight, estimated from cost, is about 5.0%. "
        f"Together with holdings too new to measure, more of the book is unmeasured than the "
        f"{CAP:.0f}% limit, so treat beta and volatility as incomplete.")


@pytest.mark.parametrize("cov", [None, {}, "x", {"unmeasured_pct": None},
                                 {"unmeasured_pct": float("nan")}])
def test_disclosure_over_the_limit_unreadable_young_share_says_so(cov):
    text = unpriced_share.disclosure(cov, _est(15.0))
    assert text == (
        "Portfolio risk is measured on the priced part of the book (about 85%). "
        "NVDA couldn't be priced; its weight, estimated from cost, is about 15.0%. "
        "The share of holdings too new to measure couldn't be read, so treat beta and "
        "volatility as incomplete.")


def test_disclosure_under_the_limit_has_no_limit_sentence():
    text = unpriced_share.disclosure(_COV0, _est(5.0))
    assert text == ("Portfolio risk is measured on the priced part of the book (about 95%). "
                    "NVDA couldn't be priced; its weight, estimated from cost, is about 5.0%.")
    assert "limit" not in text


def test_disclosure_counts_young_holdings_into_the_limit_sentence():
    young = {"unmeasured_pct": 6.0}
    assert "more of the book is unmeasured than the" in unpriced_share.disclosure(young, _est(5.0))
    ok = {"unmeasured_pct": 5.2}
    assert "unmeasured than" not in unpriced_share.disclosure(ok, _est(5.0))


def test_disclosure_at_exactly_the_limit_is_not_over():
    assert "unmeasured than" not in unpriced_share.disclosure(_COV0, _est(CAP))


def test_disclosure_plural_names_and_unknown_cost():
    two = unpriced_share.disclosure(_COV0, _est(12.0, names=("AMD", "NVDA")))
    assert "AMD and NVDA couldn't be priced; their weight, estimated from cost, is about 12.0%." in two
    unk = unpriced_share.disclosure(_COV0, _est(None, unknown=("NVDA",)))
    assert "NVDA couldn't be priced, and its cost couldn't be read" in unk
    assert "can't be estimated" in unk and "%" not in unk.split("estimated")[0].split("(")[-1]
    all_unk = unpriced_share.disclosure(
        _COV0, _est(None, names=("AMD", "NVDA"), unknown=("AMD", "NVDA")))
    assert "AMD and NVDA couldn't be priced, and their costs couldn't be read" in all_unk
    assert "so their weight can't be estimated; treat beta and volatility as incomplete." in all_unk


def test_disclosure_names_only_the_cost_unreadable_names():
    one_of_two = unpriced_share.disclosure(
        _COV0, _est(None, names=("AMD", "NVDA"), unknown=("AMD",)))
    assert one_of_two == (
        "Portfolio risk is measured on the priced part of the book. AMD and NVDA couldn't be "
        "priced, and the cost of AMD couldn't be read, so their weight can't be estimated; "
        "treat beta and volatility as incomplete.")
    two_of_three = unpriced_share.disclosure(
        _COV0, _est(None, names=("AMD", "NVDA", "TSM"), unknown=("AMD", "TSM")), measured=False)
    assert two_of_three == (
        "AMD, NVDA and TSM couldn't be priced, and the costs of AMD and TSM couldn't be read, "
        "so their weight can't be estimated.")


def test_disclosure_pct_none_with_no_unknown_name_says_the_priced_value_was_unreadable():
    measured = unpriced_share.disclosure(_COV0, _est(None))
    assert measured == (
        "Portfolio risk is measured on the priced part of the book. NVDA couldn't be priced, "
        "and the priced part's value couldn't be read, so the unpriced weight can't be "
        "estimated; treat beta and volatility as incomplete.")
    assert "cost" not in measured
    unmeasured = unpriced_share.disclosure(_COV0, _est(None, names=("AMD", "NVDA")), measured=False)
    assert unmeasured == (
        "AMD and NVDA couldn't be priced, and the priced part's value couldn't be read, "
        "so the unpriced weight can't be estimated.")


def test_disclosure_measured_false_pluralises():
    got = unpriced_share.disclosure(
        _COV0, _est(None, names=("AMD", "NVDA"), unknown=("AMD", "NVDA")), measured=False)
    assert got == ("AMD and NVDA couldn't be priced, and their costs couldn't be read, "
                   "so their weight can't be estimated.")


def test_disclosure_when_the_risk_build_itself_is_unmeasured_keeps_only_the_weight():
    text = unpriced_share.disclosure(_COV0, _est(15.0), measured=False)
    assert text == "NVDA couldn't be priced; its weight, estimated from cost, is about 15.0%."
    assert unpriced_share.disclosure(_COV0, _est(None, unknown=("NVDA",)), measured=False) == (
        "NVDA couldn't be priced, and its cost couldn't be read, so its weight can't be estimated.")


def test_disclosure_none_without_an_unpriced_name():
    assert unpriced_share.disclosure(_COV0, None) is None
    assert unpriced_share.disclosure(_COV0, _est(0.0, names=())) is None
    assert unpriced_share.disclosure(_COV0, "x") is None


def test_sell_note_text():
    assert unpriced_share.sell_note(_est(15.0)) == "Measured on about 85% of the book; NVDA couldn't be priced."
    assert unpriced_share.sell_note(_est(12.0, names=("AMD", "NVDA"))) == (
        "Measured on about 88% of the book; AMD and NVDA couldn't be priced.")
    assert unpriced_share.sell_note(_est(None, unknown=("NVDA",))) == (
        "Measured on the priced part of the book; NVDA couldn't be priced.")
    assert unpriced_share.sell_note(None) is None
    assert unpriced_share.sell_note(_est(0.0, names=())) is None


def test_sell_note_with_coverage_counts_the_young_holdings():
    # combined = 6 * (1 - 0.15) + 15 = 20.1 -> measured on about 80%; young > 0 says so
    got = unpriced_share.sell_note(_est(15.0), {"unmeasured_pct": 6.0})
    assert got == ("Measured on about 80% of the book; NVDA couldn't be priced, and holdings "
                   "too new to measure are left out.")
    # young 0: same X as no coverage, no young clause
    assert unpriced_share.sell_note(_est(15.0), _COV0) == (
        "Measured on about 85% of the book; NVDA couldn't be priced.")
    assert unpriced_share.sell_note(_est(15.0), None) == unpriced_share.sell_note(_est(15.0))


@pytest.mark.parametrize("cov", [{}, "x", {"unmeasured_pct": None},
                                 {"unmeasured_pct": float("nan")}])
def test_sell_note_with_unreadable_coverage_has_no_percentage(cov):
    assert unpriced_share.sell_note(_est(15.0), cov) == (
        "Measured on the priced part of the book; NVDA couldn't be priced.")


def test_sell_note_with_coverage_and_unknown_pct_has_no_percentage():
    assert unpriced_share.sell_note(_est(None, unknown=("NVDA",)), {"unmeasured_pct": 6.0}) == (
        "Measured on the priced part of the book; NVDA couldn't be priced.")


def test_no_dollar_or_bold_in_any_string_the_module_builds():
    for text in (
        unpriced_share.disclosure(_COV0, _est(15.0)),
        unpriced_share.disclosure(_COV0, _est(None, unknown=("NVDA",))),
        unpriced_share.disclosure(_COV0, _est(15.0), measured=False),
        unpriced_share.sell_note(_est(15.0)),
        unpriced_share.sell_note(_est(None, unknown=("NVDA",))),
    ):
        assert text and "$" not in text and "**" not in text


def test_book_estimate_reads_the_book_and_none_when_nothing_is_unpriced():
    rows, pdf = _book(15_000.0)
    est = unpriced_share.book_estimate([r["Ticker"] for r in rows], pdf, cost_rows=rows)
    assert est["pct"] == 15.0 and est["names"] == ["NVDA"]
    assert unpriced_share.book_estimate(rows[:2], _priced_df(100_000.0)) is None
    assert unpriced_share.book_estimate(None, None) is None


# ═════════════════════════════ sector_unpriced.sell_card_note ═════════════════
_SAME = ("This sector's weight leaves out {n}, which couldn't be priced, so its real weight "
         "is likely higher than shown; the trim is sized on the priced part.")
_MAY = ("This sector's weight may leave out {n}, which couldn't be priced, so its real weight "
        "is likely higher than shown; the trim is sized on the priced part.")
_BOTH = ("This sector's weight leaves out {a} and may leave out {b}, which couldn't be priced, "
         "so its real weight is likely higher than shown; the trim is sized on the priced part.")
_OTHER = ("{n} couldn't be priced, so this weight is measured on the priced part of the book "
          "and can read slightly high.")


def test_sell_card_note_same_sector_wording():
    got = sector_unpriced.sell_card_note("Semiconductors", {"NVDA": "Semiconductors"})
    assert got == _SAME.format(n="NVDA")


def test_sell_card_note_unpriced_all_wording_applies_to_any_sector():
    got = sector_unpriced.sell_card_note("Energy", {"ZZZ": UNPRICED_ALL})
    assert got == _MAY.format(n="ZZZ")


def test_sell_card_note_other_sector_wording():
    got = sector_unpriced.sell_card_note("Energy", {"NVDA": "Semiconductors"})
    assert got == _OTHER.format(n="NVDA")


def test_sell_card_note_names_join_and_same_sector_wins():
    got = sector_unpriced.sell_card_note(
        "Semiconductors", {"AMD": "Semiconductors", "XOM": "Energy", "ZZZ": UNPRICED_ALL})
    # AMD is in the card's sector (certain); ZZZ's sector is unknown (maybe); XOM: not named
    assert got == _BOTH.format(a="AMD", b="ZZZ")
    assert "XOM" not in got
    assert sector_unpriced.sell_card_note(
        "Semiconductors", {"AMD": "Semiconductors", "NVDA": "Semiconductors"}
    ) == _SAME.format(n="AMD and NVDA")
    assert sector_unpriced.sell_card_note(
        "Energy", {"AAA": UNPRICED_ALL, "ZZZ": UNPRICED_ALL}) == _MAY.format(n="AAA and ZZZ")
    other = sector_unpriced.sell_card_note("Utilities", {"XOM": "Energy", "NVDA": "Semiconductors"})
    assert other == _OTHER.format(n="NVDA and XOM")


@pytest.mark.parametrize("unpriced", [None, {}, "x", [], 5])
def test_sell_card_note_none_when_nothing_is_unpriced_or_unreadable(unpriced):
    assert sector_unpriced.sell_card_note("Energy", unpriced) is None


def test_sell_card_note_has_no_dollar_or_bold_and_never_raises():
    for sector in ("Energy", "Semiconductors", None, "", UNCLASSIFIED_SECTOR, 7):
        for un in ({"NVDA": "Semiconductors"}, {"ZZZ": UNPRICED_ALL}, {None: object()}):
            t = sector_unpriced.sell_card_note(sector, un)
            assert t is None or ("$" not in t and "**" not in t)


def test_sell_card_note_leaves_decide_and_the_tile_alone():
    un = {"NVDA": "Semiconductors"}
    assert sector_unpriced.decide("Energy", un) is None
    assert sector_unpriced.decide("Semiconductors", un)["tickers"] == ["NVDA"]
    assert sector_unpriced.analysis_tile("Semiconductors", un) == (
        None, "Weight incomplete (NVDA unpriced)")


# ═════════════════════════════ MacroGap leg 2: resolve_sector ═════════════════
@pytest.mark.parametrize("label", ["nan", "NaN", "Unknown", "unknown", " None ", "none",
                                   "Watchlist", "Other", "", None, float("nan")])
def test_resolve_sector_sends_a_placeholder_label_to_the_unclassified_bucket(label):
    assert portfolio.resolve_sector("ZZQ", label) == UNCLASSIFIED_SECTOR


def test_resolve_sector_x_nan_is_other():
    assert portfolio.resolve_sector("X", "nan") == "Other"


def test_resolve_sector_curated_translated_and_raw_labels_are_unchanged():
    assert portfolio.resolve_sector("NVDA", "nan") == "Semiconductors"        # curated wins
    assert portfolio.resolve_sector("NVDA") == "Semiconductors"
    assert portfolio.resolve_sector("ZZQ", "Financial Services") == "Financials"   # translated
    assert portfolio.resolve_sector("ZZQ", "Health Care") == "Healthcare"
    assert portfolio.resolve_sector("ZZQ", "Technology") == "Technology"      # untranslatable
    assert portfolio.resolve_sector("ZZQ", " Technology ") == "Technology"
    assert portfolio.resolve_sector("ZZQ") == UNCLASSIFIED_SECTOR


def test_two_held_names_labelled_unknown_do_not_form_a_hard_cap_sector():
    names = ("ZZQ1", "ZZQ2")
    each = SECTOR_CEILING / 2.0 + 2.5                 # together over the cap (40% > 35%)
    assert each * 2 > SECTOR_CEILING
    rest = (100.0 - 2 * each) / 4.0                   # four other real sectors, each under it
    assert rest < SECTOR_CEILING

    def _book_with(label_fn):
        rows = [{"ticker": t, "weight": each, "sector": label_fn(t), "shares": 100,
                 "price": 100.0, "market_value": each * 1000.0} for t in names]
        for t, sec in (("AAA", "Tech"), ("BBB", "Energy"), ("CCC", "Healthcare"),
                       ("DDD", "Utilities")):
            rows.append({"ticker": t, "weight": rest, "sector": sec, "shares": 100,
                         "price": 100.0, "market_value": rest * 1000.0})
        return make_port_df(rows)

    def _sector_recs(pdf):
        recs = concentration_recs.build(pdf, {}, 100_000.0)
        # the advisor now always emits a sector rec when a real sector exists (an OK card when
        # nothing is at the cap); a breach is a rec that is not OK
        return [r for r in (recs or []) if r.get("type") == "sector_concentration"
                and r.get("priority") != "OK"]

    # the old behaviour: the raw label "Unknown" is a one-sector bucket that trips the cap
    assert _sector_recs(_book_with(lambda t: "Unknown"))
    # now: the label goes through resolve_sector and lands in the cap-excluded bucket
    fixed = _book_with(lambda t: portfolio.resolve_sector(t, "Unknown"))
    assert set(fixed.loc[fixed["Ticker"].isin(names), "Sector"]) == {UNCLASSIFIED_SECTOR}
    assert _sector_recs(fixed) == []


def test_build_portfolio_df_still_routes_the_sector_through_resolve_sector():
    src = (ROOT / "stock_analyzer" / "portfolio.py").read_text(encoding="utf-8")
    assert '"Sector": resolve_sector(ticker, r.get("sector"))' in src
    assert "is_not_a_sector" in src


# ═════════════════════════════ wiring: both ends ═════════════════════════════
def _fn(tree, name):
    return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)


def _calls(node, dotted):
    out = []
    for n in ast.walk(node):
        if isinstance(n, ast.Call) and ast.unparse(n.func) == dotted:
            out.append(n)
    return out


def _kw(call):
    return {k.arg: k.value for k in call.keywords}


def _hand_built_beta_pairs(tree):
    """Dict literals with a "portfolio_beta" key whose value calls beta_or_none."""
    hits = []
    for n in ast.walk(tree):
        if not isinstance(n, ast.Dict):
            continue
        for k, v in zip(n.keys, n.values):
            if isinstance(k, ast.Constant) and k.value == "portfolio_beta":
                if any(isinstance(c, ast.Call) and ast.unparse(c.func).endswith("beta_or_none")
                       for c in ast.walk(v)):
                    hits.append(ast.unparse(n)[:80])
    return hits


def test_every_g06_producer_goes_through_beta_fit_and_none_is_hand_built():
    app = shared_tree(ROOT / "app.py")
    hl = shared_tree(ROOT / "stock_analyzer" / "headless_alert_engine.py")
    # no hand-built {"portfolio_beta": ...beta_or_none(...)} pair remains anywhere
    assert _hand_built_beta_pairs(app) == []
    assert _hand_built_beta_pairs(hl) == []
    # app: Home's helper, the Watchlist's inputs (C4c-0: the page block moved into `_watchlist_card_inputs`)
    assert _calls(_fn(app, "_brief_beta_fit"), "unpriced_share.beta_fit")
    inputs_fn = _fn(app, "_watchlist_card_inputs")
    wl = [n for n in ast.walk(inputs_fn) if isinstance(n, ast.Assign)
          and any(isinstance(t, ast.Name) and t.id == "_beta_fit" for t in n.targets)]
    assert len(wl) == 1 and ast.unparse(wl[0].value).startswith("unpriced_share.beta_fit(")
    for name in ("_port_beta", "_fit_state"):
        assigns = [n for n in ast.walk(inputs_fn) if isinstance(n, ast.Assign)
                   and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)]
        assert len(assigns) == 1, name
        assert ast.unparse(assigns[0].value).startswith("_beta_fit["), name
    # app: every beta_fit_inputs call either passes cost_rows or only reads ["fit_state"]
    subscripted = {id(n.value) for n in ast.walk(app) if isinstance(n, ast.Subscript)
                   and isinstance(n.value, ast.Call)}
    calls = _calls(app, "redeploy_buy_check.beta_fit_inputs")
    assert len(calls) == 4
    for c in calls:
        assert "cost_rows" in _kw(c) or id(c) in subscripted, ast.unparse(c)[:90]
    assert "cost_rows" in _kw(_calls(_fn(app, "_redeploy_buy_check"),
                                    "redeploy_buy_check.beta_fit_inputs")[0])
    # headless: both lanes call the producer
    assert _calls(_fn(hl, "compute_morning_picks"), "_unpriced_share.beta_fit")
    assert _calls(_fn(hl, "compute_watchlist_entries"), "_unpriced_share.beta_fit")
    # the delegate
    rbc = shared_tree(ROOT / "stock_analyzer" / "redeploy_buy_check.py")
    body = [n for n in _fn(rbc, "beta_fit_inputs").body
            if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    assert len(body) == 1 and isinstance(body[0], ast.Return)
    assert ast.unparse(body[0].value).startswith("unpriced_share.beta_fit(")
    # the consumer ends keep reading the pair
    db_src = (ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    assert '_bf.get("portfolio_beta")' in db_src
    assert 'beta_fit.get("portfolio_beta")' in (
        ROOT / "stock_analyzer" / "analysis_fit_hold.py").read_text(encoding="utf-8")


def test_the_g06_machinery_files_are_not_edited():
    # beta_fit_gate / buy_check_state / watchlist_advisor / analysis_fit_hold / risk_window
    # must not import unpriced_share (it stands beside them, not inside them)
    for name in ("beta_fit_gate", "buy_check_state", "watchlist_advisor", "analysis_fit_hold",
                 "risk_window"):
        src = (ROOT / "stock_analyzer" / f"{name}.py").read_text(encoding="utf-8")
        assert "unpriced_share" not in src, name


def test_render_sites_are_wired_and_compare_nothing_to_a_constant():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    assert src.count("unpriced_share.disclosure(") == 4
    assert src.count("sector_unpriced.sell_card_note(") == 2
    assert src.count("_home_unpriced_sell_note") >= 3
    assert "_ra_unpriced_sell_note" in src
    assert 'sector_unpriced.decide(_qr_sector, _synth_unpriced, lane="analysis")' in src
    assert "_SYNTH_SCHEMA_VER = 89" in src                # no bump here: the notes are render-time (81 = RiskAdvisorElevatedVsRoom C3)
    for forbidden in ("PORTFOLIO_RISK_UNMEASURED_MAX_PCT", "unpriced_share.over_cap"):
        assert forbidden not in src

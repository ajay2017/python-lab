"""A4 C3b-1 integration: the >18% Act Today single-name trim wired into the Brief
(docs/plans/tuneup-sell.md "C3 build spec"; module tests in tests/test_concentration_trim.py).

Owner rules pinned here: T2 2026-12-21 (no gain condition), Q1 2026-12-22 (fires on a pace-held
name and beside a trim done today; sized from current holdings so it nets a logged sale itself).
Written BEFORE the `_review_list` section 2b wiring (they fail without it).
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from stock_analyzer import act_name_collapse, act_sell_cover, act_trim_fold, brief_trim_merge
from stock_analyzer import concentration_trim, trim_sizing
from stock_analyzer import daily_briefing as db
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer.constants import (
    ADD_WINNER_MIN_GAP_PCT,
    COMPOSITE_BUY,
    MACRO_AFFECTED_TRIM_REDUCTION_PP,
    SINGLE_NAME_CEILING,
    SINGLE_NAME_TRIM_TRIGGER,
    TOLERANCE_WATCH,
    WEAK_LARGE_TRIM_TO_PCT,
)
from tests.conftest import make_port_df_with_book as make_port_df   # RiskAdvisorElevatedVsRoom: G-16 reads the raw share
from tests.test_brief_consolidation_c2 import _SPY_DOWN, _held as _ro_held
from tests.test_risk_off_pace import _OKTA_ROW_MON, _OKTA_SOLD_MON, _TUE, _TUE_EVENING
from tests.test_risk_off_pace import _spy as _ro_spy

ROOT = Path(__file__).resolve().parent.parent
_ET = ZoneInfo("America/New_York")
_MON = date(2026, 12, 21)
_MON_MIDDAY = datetime(2026, 12, 21, 11, 0, tzinfo=_ET)
TRIG, CEIL = SINGLE_NAME_TRIM_TRIGGER, SINGLE_NAME_CEILING
_HEAD = f"over the {TRIG:.0f}% single-name trim trigger"
_STRONG = 70.0          # not a weak name (WEAK_CONVICTION_SCORE is below it)
_WEAK = 40.0


def _book(aaa_w=20.0, aaa_shares=100, score=_STRONG, extra=()):
    rows = [{"ticker": "AAA", "weight": aaa_w, "shares": aaa_shares, "price": 100.0,
             "score": score, "pnl_pct": 5.0},
            {"ticker": "ZZZ", "weight": 5.0, "shares": 10, "price": 100.0, "score": _STRONG}]
    rows += list(extra)
    return make_port_df(rows)


def _brief(port, *, held_data=None, det=None, today=_MON, now=_MON_MIDDAY, **kw):
    with patch("stock_analyzer.daily_briefing.deterioration_signals", return_value=det or []):
        return db.build_daily_briefing(
            port_df=port, alert_list=[], risk_recs=[], news_items=[], macro_events=[],
            held_data=held_data or {}, scanner_results=None, portfolio_value=100_000.0,
            today=today, market_context={"tone": "bull"}, now_et=now, **kw)


def _conc(res, t="AAA"):
    """The Review items on `t` that are the concentration card (sized or Watch)."""
    return [i for i in res["review_list"]
            if str(i.get("ticker", "")).upper() == t and _HEAD in str(i.get("headline", ""))]


def _det(shares, tier="TRIM", weight=24.0):
    return {"tier": tier, "ticker": "AAA", "shares": shares, "dd_from_peak_pct": -12.0,
            "peak": 120.0, "trend_ma": 50, "below_ma_count": 3, "rel_strength": -2.0,
            "trim_floor": 10.0, "exit_floor": 20.0, "pnl_pct": 5.0, "weight_pct": weight,
            "price": 100.0}


def _sells(*rows):
    return pd.DataFrame([{"ticker": t, "action": "SELL", "shares": sh, "price": 100.0,
                          "traded_at": ts} for t, sh, ts in rows])


# -- outside / inside the earnings window ------------------------------------------------------

def test_above_the_trigger_outside_the_window_makes_one_concentration_card():
    res = _brief(_book())
    cards = _conc(res)
    assert len(cards) == 1
    a = cards[0]["action"]
    n = trim_sizing.shares_to_trim(100, 20.0, CEIL)
    assert a["type"] == "TRIM_TO_TARGET" and a["reason_key"] == "concentration"
    assert a["trim_shares"] == n and a["target_weight"] == CEIL
    assert "Sell before close." in cards[0]["trigger"]
    assert not any(str(k).startswith("_u6_") or str(k).startswith("_fold_") for k in cards[0])


def test_inside_earnings_week_the_earnings_card_owns_the_name():
    res = _brief(_book(), held_data={"AAA": {"earnings": "2026-12-24"}})
    assert _conc(res) == []
    earn = [i for i in res["review_list"] if i.get("ticker") == "AAA"
            and (i.get("action") or {}).get("reason_key") == "earnings"]
    assert len(earn) == 1


def test_at_the_trigger_there_is_no_card():
    assert _conc(_brief(_book(aaa_w=TRIG))) == []


# -- the U6 merge --------------------------------------------------------------------------------

def test_a_weak_name_above_the_trigger_keeps_one_sale_and_the_concentration_card_is_covered():
    res = _brief(_book(score=_WEAK))
    aaa = [i for i in res["review_list"] if i.get("ticker") == "AAA"]
    sales = [i for i in aaa if (i.get("action") or {}).get("type") == "TRIM_TO_TARGET"]
    assert len(sales) == 1 and sales[0]["action"]["reason_key"] == "weak_large"
    m = trim_sizing.shares_to_trim(100, 20.0, WEAK_LARGE_TRIM_TO_PCT)
    n = trim_sizing.shares_to_trim(100, 20.0, CEIL)
    assert m > n
    cov = _conc(res)
    assert len(cov) == 1
    assert cov[0]["action"] == {"type": "WATCH", "covered_by": "AAA"}
    assert cov[0]["why"] == (
        f"Weight 20.0% is over the {TRIG:.0f}% single-name trim trigger. Today's Act Today trim "
        f"of AAA sells {m} shares, no fewer than the {n} shares a trim to {CEIL:.1f}% would "
        "sell, so no separate trim.")
    assert cov[0]["trigger"] == "Covered by today's Act Today trim of AAA."
    assert f"the single-name trim to {CEIL:.1f}% ({n} shares)" in sales[0]["why"]


# -- the Act fold --------------------------------------------------------------------------------

def test_a_larger_concentration_trim_grows_the_deterioration_trim():
    res = _brief(_book(aaa_w=24.0), det=[_det(100.0)])
    act, = [i for i in res["act_today"] if i.get("kind") == "deterioration_trim"]
    n_conc = trim_sizing.shares_to_trim(100, 24.0, CEIL)
    assert n_conc > act["trim_shares"]
    assert act["min_trim"]["trim_shares"] == n_conc
    assert act["min_trim"]["reason_key"] == "concentration"
    assert f"At minimum, trim 24.0% → " in act["directive"] and f"{CEIL:.1f}%" in act["directive"]
    assert f"({n_conc} shares)" in act["directive"]
    assert _conc(res) == []                       # folded into the Act card, no second card


# -- full exits ---------------------------------------------------------------------------------

def test_a_full_exit_gets_no_concentration_card():
    res = _brief(_book(aaa_w=24.0), det=[_det(100.0, tier="EXIT")])
    assert _conc(res) == []


# -- risk-off ------------------------------------------------------------------------------------

def _ro_book(aaa_shares=10.0, score=_STRONG):
    rows = [("AAA", 20.0), ("BBB", 18.0), ("CCC", 15.0), ("DDD", 12.0), ("EEE", 10.0), ("FFF", 8.0)]
    return make_port_df([{"ticker": t, "weight": w, "price": 100.0, "score": score,
                          "shares": aaa_shares if t == "AAA" else 10.0 + i * 7}
                         for i, (t, w) in enumerate(rows)])


def _ro_brief(port, **kw):
    with patch("stock_analyzer.daily_briefing.deterioration_signals", return_value=[]):
        return db.build_daily_briefing(
            port, [], [], [], [], _ro_held(), None, 10000.0, _MON,
            fragility={"severity": "fragile"}, spy_trend_df=_SPY_DOWN, vix_level=14.0,
            now_et=_MON_MIDDAY, **kw)


def test_a_same_build_risk_off_card_and_concentration_card_are_one_sale():
    res = _ro_brief(_ro_book())
    ro, = [i for i in res["act_today"]
           if i.get("kind") == "risk_off_derisk" and i["ticker"] == "AAA"]
    conc, = _conc(res)
    assert conc["action"]["trim_shares"] >= ro["trim_shares"]
    assert act_sell_cover.beside_note("covered", "AAA", "trim") in ro["why"]
    view = act_name_collapse.collapse(list(res["act_today"]) + list(res["review_list"]))
    assert [c["ticker"] for c in view["collapsed"]] == ["AAA"]
    assert not [i for i in view["active"]
                if i.get("kind") == "risk_off_derisk" and i["ticker"] == "AAA"]


def test_a_pace_held_risk_off_name_still_gets_the_concentration_card():
    port = _ro_book(aaa_shares=5.0)
    with patch("stock_analyzer.daily_briefing.deterioration_signals", return_value=[]):
        res = db.build_daily_briefing(
            port, [], [], [], [], _ro_held(), None, 10000.0, _TUE,
            fragility={"severity": "fragile"},
            spy_trend_df=_ro_spy(overrides={_MON: 600.0, _TUE: 590.0}), vix_level=14.0,
            now_et=_TUE_EVENING, trades_df=_OKTA_SOLD_MON, risk_off_signals=_OKTA_ROW_MON,
            risk_off_signals_unread=False)
    assert res["risk_off_held_tickers"] == ["AAA"]
    cards = _conc(res)
    assert len(cards) == 1 and cards[0]["action"]["type"] == "TRIM_TO_TARGET"
    assert cards[0]["action"]["trim_shares"] == trim_sizing.shares_to_trim(5.0, 20.0, CEIL)


# -- a trim done today ---------------------------------------------------------------------------

def test_a_done_deterioration_trim_leaves_the_concentration_card_standing():
    # 9 held after selling 3 (base 12, 25% = 3, all sold); 24% of the book: 3 more to 15%.
    res = _brief(_book(aaa_w=24.0, aaa_shares=9.0), det=[_det(9.0)],
                 trades_df=_sells(("AAA", 3.0, "2026-12-21T15:05:00+00:00")))
    assert res["fixed_trim_done_tickers"] == ["AAA"]
    assert "The other sale of AAA on today's Brief stands." in res["fixed_trim_done"]
    cards = _conc(res)
    assert len(cards) == 1
    assert cards[0]["action"]["trim_shares"] == trim_sizing.shares_to_trim(9.0, 24.0, CEIL)


def test_an_unread_journal_leaves_the_concentration_card_unchanged_with_no_rider():
    plain = _conc(_brief(_book()))
    unread = _conc(_brief(_book(), trades_df=None, trades_unread=True))
    assert len(unread) == 1 and unread == plain
    for k in ("why", "trigger", "headline"):
        assert "already sold" not in unread[0][k]


# -- fail-safe -----------------------------------------------------------------------------------

def test_a_raising_review_items_still_builds_the_brief_without_the_card(caplog):
    extra = [{"ticker": "WEAK", "weight": 12.0, "shares": 10, "price": 100.0, "score": _WEAK}]

    def _boom(*a, **k):
        raise RuntimeError("boom")

    with patch.object(concentration_trim, "review_items", _boom), caplog.at_level("WARNING"):
        res = _brief(_book(extra=extra))
    assert _conc(res) == []
    assert [i for i in res["review_list"] if i.get("ticker") == "WEAK"]   # other items intact
    assert any("concentration" in r.getMessage().lower() for r in caplog.records)


# -- Grow Today ----------------------------------------------------------------------------------

def _winner(w, n_fill=0, **kw):
    rows = [{"ticker": "AAA", "weight": w, "shares": 100, "price": 100.0, "score": COMPOSITE_BUY + 5,
             "signal": "Strong Buy", "gap_to_stop": ADD_WINNER_MIN_GAP_PCT + 2, **kw}]
    rows += [{"ticker": f"Z{i:02d}", "weight": 4.0, "shares": 10, "price": 100.0, "score": _STRONG,
             "sector": f"S{i}"} for i in range(n_fill)]    # own sector each: no sector cap
    return make_port_df(rows)


def _grow(port, review):
    return db._grow_today(port, None, [], {}, _MON, 100_000.0, {"tone": "bull"},
                          review_list=review)


def test_a_held_add_above_the_trigger_is_a_card_not_a_g04_ledger_row():
    port = _winner(TRIG + 2.0)
    review = concentration_trim.review_items(
        port, {}, full_exit=set(), fold_tickers=set(), now_et=_MON_MIDDAY)
    assert review
    grow = _grow(port, review)
    assert not [i for i in grow["concentration_blocked_adds"] if i["ticker"] == "AAA"]
    assert not [i for i in grow["add_positions"] if i["ticker"] == "AAA"]


def test_a_held_add_between_ceiling_and_trigger_keeps_its_g04_row_with_the_new_text():
    w = (CEIL + TRIG) / 2
    port = _winner(w)
    assert concentration_trim.review_items(
        port, {}, full_exit=set(), fold_tickers=set(), now_et=_MON_MIDDAY) == []
    row, = [i for i in _grow(port, [])["concentration_blocked_adds"] if i["ticker"] == "AAA"]
    assert row["gate_id"] == "G-04"
    assert row["reason"] == (
        f"Adds held: position at {w:.1f}% of portfolio (≥ {CEIL:.0f}% single-name ceiling).")


def test_the_g09_text_no_longer_promises_a_trim():
    # 20 names: equal weight 5%, drift floor 5% + TOLERANCE_WATCH; AAA at 12% is over it, under 15%.
    port = _winner(12.0, n_fill=19)
    row, = [i for i in _grow(port, [])["concentration_blocked_adds"] if i["ticker"] == "AAA"]
    assert row["gate_id"] == "G-09"
    assert row["reason"] == (
        f"Adds held: position at 12.0% is more than {TOLERANCE_WATCH:.0f}pp over its equal weight.")
    assert "trim" not in row["reason"].lower()


def test_the_drift_floor_reads_the_constant_not_a_literal():
    src = (ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    assert "_eq_target + 5.0" not in src
    assert "_trim_floor = _eq_target + TOLERANCE_WATCH" in src
    assert "Trim to target before adding" not in src
    assert "Don't add to a position you'd trim" not in src


# -- cron parity ---------------------------------------------------------------------------------

def test_the_cron_brief_carries_the_concentration_card(monkeypatch):
    from tests.test_beta_gate_grow_today import _bundle, _scanner_df
    from tests.test_grow_today_golden import _TODAY

    class _OpenClock(datetime):
        @classmethod
        def now(cls, tz=None):
            naive = datetime.combine(_TODAY, time(10, 30))
            return tz.localize(naive) if tz is not None else naive

    monkeypatch.setattr(hae.group_cap_surfaces, "read_for_ctx",
                        lambda ctx, today: {"state": "not_applicable"})
    ctx = {"ok": True, "errors": [], "port_df": _book(), "held_data": {"AAA": {}},
           "fragility": None, "spy_6mo": None, "spy_1y": None, "vix": None,
           "holdings_df": pd.DataFrame({"Ticker": ["AAA", "ZZZ"]}), "trades_df": None,
           "port_risk": {"beta": 1.0}}
    seen = {}
    real = hae.build_daily_briefing

    def spy(*a, **k):
        seen["brief"] = real(*a, **k)
        return seen["brief"]

    scanner = _scanner_df([{"ticker": "NVDA", "score": 90.0, "sector": "Healthcare",
                            "price": 100.0}])
    with patch.object(hae, "_build_context", return_value=ctx), \
         patch.object(hae, "datetime", _OpenClock), \
         patch.object(hae, "build_daily_briefing", spy), \
         patch("stock_analyzer.data.fetch_market_indices",
               return_value=[{"short": "S&P 500", "change_pct": 1.5},
                             {"short": "NASDAQ", "change_pct": 1.5}]), \
         patch.object(hae, "load_bundle", return_value=_bundle(80.0)), \
         patch.object(hae, "fetch_risk_free_rate", return_value=0.04), \
         patch("stock_analyzer.data.curate_news_items", return_value=[]), \
         patch("stock_analyzer.macro_calendar.build_macro_calendar", return_value=[]):
        hae.compute_morning_picks(_TODAY, scanner_results=scanner)
    cards = _conc(seen["brief"])
    assert len(cards) == 1 and cards[0]["action"]["reason_key"] == "concentration"


def test_the_protective_alert_engine_gains_no_concentration_kind():
    src = (ROOT / "stock_analyzer" / "headless_alert_engine.py").read_text(encoding="utf-8")
    assert "concentration_trim" not in src
    assert not re.search(r'"kind":\s*"[a-z_]*concentration', src)


# -- the rank orders -----------------------------------------------------------------------------

def test_rank_orders_put_concentration_after_earnings():
    assert act_trim_fold._RANK == {"lock": 0, "weak_large": 1, "earnings": 2,
                                   "concentration": 3, "deterioration_floor": 4}
    assert brief_trim_merge._RANK == {"lock": 0, "weak_large": 1, "earnings": 2,
                                      "concentration": 3, "macro": 4}


def test_the_rest_carriers_are_still_there():
    from stock_analyzer import fixed_trim_session
    assert hasattr(fixed_trim_session, "keep_riders") or hasattr(fixed_trim_session, "net")
    src = (ROOT / "stock_analyzer" / "act_trim_fold.py").read_text(encoding="utf-8")
    assert "_fold_rest_sold" in src and "_fold_rest_when" in src
    src = (ROOT / "stock_analyzer" / "brief_trim_merge.py").read_text(encoding="utf-8")
    assert "_u6_lock_rest_when" in src


# -- the module is a gate file --------------------------------------------------------------------

def test_the_module_is_a_registered_gate_file():
    import sys
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/concentration_trim.py" in p._GATE_FILES


# -- macro trim beside the concentration trim ----------------------------------------------------

def test_a_larger_concentration_trim_wins_over_a_one_share_macro_trim(monkeypatch):
    # AAA is a Tech name at 40% (6 of 10 shares to the 15% ceiling); at a high price the CPI
    # pre-event trim sizes one share, so the concentration trim stays and the macro card is covered.
    monkeypatch.setattr("stock_analyzer.macro_calendar.affected_sectors", lambda _c: ["Tech"])
    ev = {"date": (_MON + timedelta(days=1)).isoformat(), "impact": "HIGH",
          "category": "Inflation", "event": "CPI"}

    def _build(price):
        df = pd.DataFrame([
            {"Ticker": "AAA", "Sector": "Tech", "Weight (%)": 40.0, "Score": 60.0,
             "Score Available": True, "Shares": 10.0, "Price": price},
            {"Ticker": "CCC", "Sector": "Energy", "Weight (%)": 60.0, "Score": 70.0,
             "Score Available": True, "Shares": 1.0, "Price": 10.0}])
        return [i for i in db._review_list(df, [], [ev], {}, _MON, portfolio_value=10_000.0,
                                           act_today=[], now_et=_MON_MIDDAY)
                if i.get("ticker") in ("AAA", None)]

    n_conc = trim_sizing.shares_to_trim(10.0, 40.0, CEIL)
    big_price = round(10_000.0 * MACRO_AFFECTED_TRIM_REDUCTION_PP / 100, 0)   # macro sizes exactly 1 share
    items = _build(big_price)
    conc = [i for i in items if (i.get("action") or {}).get("reason_key") == "concentration"]
    assert len(conc) == 1 and conc[0]["action"]["trim_shares"] == n_conc
    macro = [i for i in items if i.get("icon") == "🌐"]
    assert macro and macro[0]["action"].get("covered_by") == "AAA"
    assert "single-name trim" not in macro[0]["why"]

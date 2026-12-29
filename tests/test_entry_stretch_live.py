"""B3 / entry timing C1 (docs/plans/entry-timing.md; lane B spec T1-T13, T17-T19): the live
price-stretch entry check.

A not-held new entry OUTSIDE 🏠 Grow Today's lane is HELD while (price - SMA20) / ATR14, both
from COMPLETED daily bars (as of the last close), is strictly ABOVE `ENTRY_STRETCH_MAX_ATR`.
Covers the pure measure (`entry_stretch.measure` / `entry_result`), the shared check
(`entry_eligibility.check_stretch`, `entry_check`'s `as_of` / `grow_lane`), the binding order,
the Watchlist card and its G-40 / G-37 ledger rule, the gate registry / held-buys maps, the
Analysis decision (`buy_decision.decide`), the Stretch tile, the redeploy leg and the time
matrix. T14-T16 (cron / app wiring) live in test_entry_stretch_live_wiring.py; T19 guards that
Grow Today's own explicit check tuple never gains the leg.

The threshold is read from `stock_analyzer.constants` with a 3.5 fallback so collection never
crashes before the constant exists; the spec pins 3.5. No network, no DB, no live clock.
"""
from __future__ import annotations

import ast
import math
import pathlib
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from stock_analyzer import buy_decision as bd
from stock_analyzer import constants as C
from stock_analyzer import entry_eligibility as ee
from stock_analyzer import entry_rr_hold as erh
from stock_analyzer import entry_stretch as es
from stock_analyzer import gate_held_buys as ghb
from stock_analyzer import gate_ledger
from stock_analyzer import redeploy_buy_check as rbc
from stock_analyzer import self_track_record as stv
from stock_analyzer import watchlist_advisor as wa
from stock_analyzer.gate_registry import GATE_IDS
from stock_analyzer.rr_readout import fmt_ratio_vs
from tests._ast_cache import shared_tree
from tests.test_buy_decision import (
    TICKER as BD_TICKER, TODAY as BD_TODAY, _book, _bundle as _bd_bundle,
    _etf_bundle as _bd_etf_bundle, _run, _run_for, _sctx,
)
from tests.test_redeploy_buy_check import (
    SEC as RB_SEC, TODAY as RB_TODAY, _bundle as _rb_bundle, _decide as _rb_decide,
)
from tests.test_trend_hold_a1 import HOLD_S

pytestmark = pytest.mark.fast

ET = ZoneInfo("America/New_York")
ROOT = pathlib.Path(__file__).resolve().parent.parent
MAX = getattr(C, "ENTRY_STRETCH_MAX_ATR", 3.5)          # spec pins 3.5 (C0 pick)
AS_OF = date(2026, 12, 23)                              # a Wednesday
LAST_BAR = date(2026, 12, 22)                           # the last completed session

_FLAT = {"tone": "flat", "sp500_pct": -0.1, "available": True, "source": "live", "as_of": None}
_CLEAR_MAP = {"sectors": set(), "reasons": {}}
_NEWS_OK = {"compound": 0.1, "n": 3, "headline": "fine"}


# ═════════════════════════ fixtures ═════════════════════════════════════════════════
def calm_df(price=100.0, n=60, end=LAST_BAR, tz=None, hi=1.0, lo=1.0):
    """n business-day bars ending `end`: Close = price, High / Low = Close +/- 1. SMA20 =
    price and ATR14 = 2 exactly, so a price of 100 + 2 * k reads stretch k."""
    idx = pd.bdate_range(end=end, periods=n)
    df = pd.DataFrame({"Open": price, "High": price + hi, "Low": price - lo,
                       "Close": price}, index=idx)
    if tz:
        df.index = df.index.tz_localize(tz)
    return df


def ramp_df(n=60, end=LAST_BAR):
    """Close = 100 + 0.5 * i, High = Close + 1.5, Low = Close - 0.5: every true range is 2 (so
    ATR14 = 2) and the SMA20 of the last 20 closes is 124.75."""
    idx = pd.bdate_range(end=end, periods=n)
    close = pd.Series([100.0 + 0.5 * i for i in range(n)], index=idx)
    return pd.DataFrame({"Open": close, "High": close + 1.5, "Low": close - 0.5,
                         "Close": close})


def _price_for(stretch, sma=100.0, atr=2.0):
    return sma + stretch * atr


def _bundle(price, df, **over):
    b = {"current_price": price, "df": df}
    b.update(over)
    return b


def _ctx(bundle, grow_lane=None, as_of=AS_OF, **over):
    c = {"as_of": as_of, "bundle": bundle, "grow_lane": grow_lane,
         "gate_ids": {"stretch": "G-40"}}
    c.update(over)
    return c


def _expected_hold_texts(price, sma=100.0, atr=2.0):
    """The reason / clears_when strings spec C.2 pins for a stretched `price`."""
    s = (price - sma) / atr
    p_star = sma + MAX * atr
    pct = (p_star / price - 1) * 100
    reason = (f"the price is {fmt_ratio_vs(s, MAX)} ATRs above its 20-day average, "
              f"past the {MAX:g} ATR entry limit")
    inside = "(less than 0.1% below today's price)" if pct > -0.05 else f"({pct:+.1f}%)"
    clears = (f"the price is at or below about {p_star:.2f} {inside}, where it is {MAX:g} ATRs "
              "above its 20-day average; the level moves with each session's close")
    return reason, clears


def _no_markup(*texts):
    for t in texts:
        assert "$" not in t and "**" not in t, t


# ═════════════════════════ T1: the measure ══════════════════════════════════════════
def test_t1_measure_ok_carries_the_numbers():
    m = es.measure(calm_df(), AS_OF, 106.0)
    assert m["state"] == "ok"
    assert m["stretch"] == 3.0
    assert math.isclose(m["sma"], 100.0) and math.isclose(m["atr"], 2.0)


def test_t1_measure_unread_why_codes():
    flat = calm_df()
    cases = {
        "no_history": [
            es.measure(None, AS_OF, 106.0),
            es.measure("not a frame", AS_OF, 106.0),
            es.measure(flat.drop(columns=["High"]), AS_OF, 106.0),
            es.measure(flat.drop(columns=["Low"]), AS_OF, 106.0),
            es.measure(flat.drop(columns=["Close"]), AS_OF, 106.0),
        ],
        "short_history": [es.measure(calm_df(n=19), AS_OF, 106.0)],       # 19 completed bars
        "no_price": [es.measure(flat, AS_OF, float("nan")), es.measure(flat, AS_OF, None),
                     es.measure(flat, AS_OF, 0.0), es.measure(flat, AS_OF, -5.0)],
        "no_average": [es.measure(calm_df(hi=0.0, lo=0.0), AS_OF, 106.0)],  # ATR 0
    }
    for why, results in cases.items():
        for m in results:
            assert m["state"] == "unread" and m["why"] == why, (why, m)


def test_t1_twenty_completed_bars_is_enough_nineteen_is_not():
    assert es.measure(calm_df(n=20), AS_OF, 106.0)["state"] == "ok"
    assert es.measure(calm_df(n=19), AS_OF, 106.0)["why"] == "short_history"


def test_t1_stretch_atr_is_the_measures_stretch_on_the_c0_fixtures():
    for df, price in ((calm_df(), 106.0), (calm_df(), 94.0), (ramp_df(), 130.0),
                      (ramp_df(), 124.75)):
        m = es.measure(df, AS_OF, price)
        assert m["state"] == "ok"
        assert es.stretch_atr(df, AS_OF, price) == m["stretch"]
    ramp = es.measure(ramp_df(), AS_OF, 130.0)
    assert math.isclose(ramp["sma"], 124.75) and math.isclose(ramp["atr"], 2.0)
    assert math.isclose(ramp["stretch"], (130.0 - 124.75) / 2.0)
    # an unreadable measure is None on the old function, exactly as before
    assert es.stretch_atr(None, AS_OF, 106.0) is None
    assert es.stretch_atr(calm_df(n=19), AS_OF, 106.0) is None


# ═════════════════════════ T2: the strict boundary ═════════════════════════════════
def test_t2_strict_boundary_at_the_threshold_is_clear_just_above_holds():
    df = calm_df()
    price = es.measure(df, AS_OF, 100.0)["sma"] + MAX * es.measure(df, AS_OF, 100.0)["atr"]
    assert es.measure(df, AS_OF, price)["stretch"] == MAX      # fixture sanity: exactly at it
    at = ee.check_stretch(_ctx(_bundle(price, df)))
    assert at is not None and at["kind"] == "passed" and at["check"] == "stretch"
    above = ee.check_stretch(_ctx(_bundle(math.nextafter(price, math.inf), df)))
    assert above["kind"] == "hold" and above["check"] == "stretch"
    # through entry_check too
    ok = ee.entry_check(bundle=_bundle(price, df), as_of=AS_OF, tone_state=_FLAT,
                        macro_map=_CLEAR_MAP, news=_NEWS_OK)
    assert ok["eligible"] is True and ok["holds"] == []
    held = ee.entry_check(bundle=_bundle(math.nextafter(price, math.inf), df), as_of=AS_OF,
                          tone_state=_FLAT, macro_map=_CLEAR_MAP, news=_NEWS_OK)
    assert [h["check"] for h in held["holds"]] == ["stretch"] and held["eligible"] is False


# ═════════════════════════ T3: unread holds, never a pass ══════════════════════════
_UNREAD_WHY_TEXT = {
    "no_history": "no daily price history",
    "short_history": "fewer than 20 completed daily bars",
    "no_price": "no current price",
    "no_average": "its 20-day average or ATR couldn't be computed",
}


@pytest.mark.parametrize("bundle,why", [
    (None, "no_history"),
    ("not a dict", "no_history"),
    ({"current_price": 106.0}, "no_history"),
    ({"current_price": 106.0, "df": None}, "no_history"),
    (_bundle(106.0, calm_df().drop(columns=["High"])), "no_history"),
    (_bundle(106.0, calm_df(n=19)), "short_history"),
    (_bundle(float("nan"), calm_df()), "no_price"),
    (_bundle(None, calm_df()), "no_price"),
    (_bundle(106.0, calm_df(hi=0.0, lo=0.0)), "no_average"),
])
def test_t3_every_unread_case_holds_stretch_unread_never_a_pass(bundle, why):
    h = ee.check_stretch(_ctx(bundle))
    assert h is not None and h["kind"] == "hold" and h["check"] == "stretch_unread"
    assert h["gate_id"] is None and h["gate_value"] is None
    assert h["gate_threshold"] == MAX
    assert h["reason"] == f"the price stretch couldn't be measured ({_UNREAD_WHY_TEXT[why]})"
    assert h["clears_when"] == ("its daily price history and price can be read — re-checked "
                                "every time you open this page")
    _no_markup(h["reason"], h["clears_when"])
    r = ee.entry_check(bundle=bundle if isinstance(bundle, dict) else None, as_of=AS_OF,
                       tone_state=_FLAT, macro_map=_CLEAR_MAP, news=_NEWS_OK)
    assert r["eligible"] is False
    # D1 C2: the own-chart check reads the same frame and price, so where those are unreadable it
    # holds as its own abstention beside this one (a short frame is a young pass, a zero-range frame
    # above its average a clear read: neither holds); the stretch one binds first (check order)
    assert [h["check"] for h in r["holds"]] == (
        ["stretch_unread", "deterioration_unread"] if why in ("no_history", "no_price")
        else ["stretch_unread"])
    assert r["binding"]["check"] == "stretch_unread"


def test_t3_as_of_none_is_not_wired_it_holds_nothing_and_leaves_no_note():
    assert ee.check_stretch({}) is None
    assert ee.check_stretch({"as_of": None, "bundle": _bundle(130.0, calm_df())}) is None
    assert ee.check_stretch({"bundle": None}) is None
    r = ee.entry_check(bundle=_bundle(130.0, calm_df()), tone_state=_FLAT,
                       macro_map=_CLEAR_MAP, news=_NEWS_OK)
    assert r["eligible"] is True
    assert not [h for h in r["holds"] if str(h.get("check", "")).startswith("stretch")]
    assert not [p for p in r["passed"] if p.get("check") == "stretch"]


def test_t3_a_hold_carries_the_surfaces_gate_id_unread_never_does():
    df = calm_df()
    h = ee.check_stretch(_ctx(_bundle(108.0, df)))
    assert h["check"] == "stretch" and h["gate_id"] == "G-40"
    assert ee.check_stretch({"as_of": AS_OF, "bundle": _bundle(108.0, df)})["gate_id"] is None
    u = ee.check_stretch(_ctx(None))
    assert u["check"] == "stretch_unread" and u["gate_id"] is None


def test_t3_hold_shape_and_exact_wording():
    price = 108.0                                   # stretch 4.0 over the calm frame
    h = ee.check_stretch(_ctx(_bundle(price, calm_df())))
    reason, clears = _expected_hold_texts(price)
    assert h["kind"] == "hold" and h["check"] == "stretch"
    assert h["reason"] == reason and h["clears_when"] == clears
    assert h["gate_value"] == pytest.approx(4.0) and h["gate_threshold"] == MAX
    _no_markup(h["reason"], h["clears_when"])


def test_t3_clear_pass_note_wording_above_and_below_the_average():
    above = ee.check_stretch(_ctx(_bundle(103.0, calm_df())))
    assert above == {"kind": "passed", "check": "stretch", "stretch": pytest.approx(1.5),
                     "detail": f"1.5 ATRs above its 20-day average — inside the {MAX:g} ATR entry limit"}
    below = ee.check_stretch(_ctx(_bundle(97.0, calm_df())))
    assert below["kind"] == "passed" and below["stretch"] == pytest.approx(-1.5)
    assert below["detail"] == (
        f"1.5 ATRs below its 20-day average — inside the {MAX:g} ATR entry limit")
    # the entry_check pass note keeps the stretch key (and the lane key)
    r = ee.entry_check(bundle=_bundle(103.0, calm_df()), as_of=AS_OF, tone_state=_FLAT,
                       macro_map=_CLEAR_MAP, news=_NEWS_OK)
    note = next(p for p in r["passed"] if p["check"] == "stretch")
    assert note["stretch"] == pytest.approx(1.5) and note["detail"] == above["detail"]


# ═════════════════════════ T4: the order ═══════════════════════════════════════════
def test_t4_check_stretch_is_appended_last_after_check_trend():
    assert getattr(ee, "check_stretch", None) is not None
    # XcheckBuyHold C1 appended `check_price_dispute` after it: stretch is now second-to-last
    # D1 C2: check_deterioration sits between the stretch and the dispute (one more index shift)
    assert ee.DEFAULT_CHECKS[-1] is ee.check_price_dispute
    assert ee.DEFAULT_CHECKS[-2] is ee.check_deterioration
    assert ee.DEFAULT_CHECKS[-3] is ee.check_stretch
    assert ee.DEFAULT_CHECKS[-4] is ee.check_trend
    assert ee.DEFAULT_CHECKS.index(ee.check_journal) < ee.DEFAULT_CHECKS.index(ee.check_trend)


# ═════════════════════════ T5: the lane ════════════════════════════════════════════
def test_t5_grow_lane_true_passes_with_a_lane_note_false_and_none_apply_the_check():
    df = calm_df()
    lane = ee.check_stretch(_ctx(_bundle(108.0, df), grow_lane=True))
    assert lane == {"kind": "passed", "check": "stretch", "lane": True,
                    "detail": "🏠 Grow Today decides this name's entry"}
    for gl in (False, None):
        h = ee.check_stretch(_ctx(_bundle(108.0, df), grow_lane=gl))
        assert h["kind"] == "hold" and h["check"] == "stretch", gl
    r = ee.entry_check(bundle=_bundle(108.0, df), as_of=AS_OF, grow_lane=True,
                       tone_state=_FLAT, macro_map=_CLEAR_MAP, news=_NEWS_OK)
    assert r["eligible"] is True and r["holds"] == []
    note = next(p for p in r["passed"] if p["check"] == "stretch")
    assert note["lane"] is True and note["detail"] == "🏠 Grow Today decides this name's entry"
    for gl in (False, None):
        r = ee.entry_check(bundle=_bundle(108.0, df), as_of=AS_OF, grow_lane=gl,
                           tone_state=_FLAT, macro_map=_CLEAR_MAP, news=_NEWS_OK)
        assert [h["check"] for h in r["holds"]] == ["stretch"], gl


def test_t5_entry_check_accepts_the_two_kwargs_with_none_defaults():
    import inspect
    p = inspect.signature(ee.entry_check).parameters
    assert p["as_of"].default is None and p["grow_lane"].default is None


# ═════════════════════════ T6: the binding order ═══════════════════════════════════
def test_t6_stretch_unread_never_binds_over_a_policy_hold():
    neg = {"compound": -0.9, "n": 3, "headline": "probe widens"}
    r = ee.entry_check(bundle={"asset_type": None}, as_of=AS_OF, tone_state=_FLAT,
                       macro_map=_CLEAR_MAP, news=neg)
    assert {h["check"] for h in r["holds"]} == {"news", "stretch_unread", "deterioration_unread"}
    assert r["binding"]["check"] == "news"
    # and the helper, with the unread hold FIRST in the list
    assert ee._binding_hold([{"check": "stretch_unread"}, {"check": "news"}])["check"] == "news"
    # alone it still binds
    assert ee._binding_hold([{"check": "stretch_unread"}])["check"] == "stretch_unread"


def test_t6_stretch_unread_is_an_abstention_stretch_is_a_policy_hold():
    assert "stretch_unread" in ee._ABSTENTION_CHECKS
    assert "stretch_unread" in rbc._ABSTENTIONS
    assert "stretch" not in ee._ABSTENTION_CHECKS
    assert es.CHECK_STRETCH == "stretch" and es.CHECK_UNREAD == "stretch_unread"


def test_t6_a_real_stretch_hold_binds_over_an_unread_trend():
    from tests.test_trend_hold_a1 import UNKNOWN_S
    r = ee.entry_check(bundle=_bundle(108.0, calm_df()), as_of=AS_OF, tone_state=_FLAT,
                       macro_map=_CLEAR_MAP, news=_NEWS_OK, trend_state=UNKNOWN_S)
    assert {h["check"] for h in r["holds"]} == {"trend_unread", "stretch"}
    assert r["binding"]["check"] == "stretch"


# ═════════════════════════ T7: the ledger-kind matrix ══════════════════════════════
def _hs(kind, *checks):
    return wa._hold_suppression_kind(kind, [{"check": c} for c in checks])


@pytest.mark.parametrize("kind,checks,want", [
    ("trend", ("trend",), "entry_trend"),
    ("trend", ("trend", "stretch"), "entry_trend"),
    ("trend", ("trend", "stretch_unread"), "entry_trend"),
    ("stretch", ("stretch",), "entry_stretch"),
    ("stretch_unread", ("stretch_unread",), None),
    ("stretch", ("trend_unread", "stretch"), None),
    ("stretch", ("tone_unread", "stretch"), None),
    ("stretch", ("stretch", "earnings_unknown"), None),
    ("trend", ("trend", "news"), None),
    ("tone", ("tone",), "entry_tone"),
])
def test_t7_hold_suppression_kind_matrix(kind, checks, want):
    assert _hs(kind, *checks) == want


def test_t7_the_kind_map_carries_the_stretch_kind():
    assert wa._HOLD_SUPPRESSION_KIND["stretch"] == "entry_stretch"


# ═════════════════════════ T8: the ledger ══════════════════════════════════════════
def _card_data(price, df, **over):
    d = {"total": 70.0, "rec": {"label": "Buy"}, "current_price": price,
         "entry_lo": price - 4.0, "entry_hi": price + 2.0, "stop": price - 8.0,
         "targets": {"base": price + 32.0}, "earnings": None, "df": df}
    d.update(over)
    return d


def _entry_ctx(**over):
    c = {"tone_state": _FLAT, "macro_map": _CLEAR_MAP, "sector": "Technology",
         "news": _NEWS_OK, "as_of": AS_OF, "grow_lane": None}
    c.update(over)
    return c


def _card(price=108.0, df=None, ctx=None):
    return wa.build_watchlist_recommendation(
        "XYZ", _card_data(price, calm_df() if df is None else df),
        entry_ctx=_entry_ctx() if ctx is None else ctx)


def test_t8_the_ledger_maps_carry_g40():
    assert gate_ledger._WATCHLIST_KIND["entry_stretch"] == "G-40"
    assert gate_ledger._WATCHLIST_ACTION["entry_stretch"] == "ENTRY_HELD"
    assert gate_ledger._WATCHLIST_REASON["entry_stretch"] == (
        f"Price more than {MAX:g} ATRs above its 20-day average — Watchlist ENTER_NOW "
        "held today.")
    assert "entry_stretch" in gate_ledger._ENTRY_HOLD_KINDS
    assert "entry_trend" not in gate_ledger._ENTRY_HOLD_KINDS      # unchanged on purpose
    assert gate_ledger.WATCHLIST_HOLD_LABELS["G-40"] == "price stretched"


def test_t8_a_stretch_card_writes_a_g40_downgrade_row():
    card = _card()
    assert card["action"] == "ENTRY_HELD" and card["suppression_kind"] == "entry_stretch"
    rows = gate_ledger.build_watchlist_suppression_rows(
        [card], rec_date=AS_OF, source="cron")
    assert [r["gate_id"] for r in rows] == ["G-40"]
    row = rows[0]
    assert row["lane"] == "downgrade" and row["counterfactual"] is True
    assert row["gate_value"] == pytest.approx(4.0) and row["gate_threshold"] == MAX
    assert row["tone"] is None and row["price_at_suppress"] == 108.0
    assert row["reason"] == gate_ledger._WATCHLIST_REASON["entry_stretch"]


def test_t8_a_held_ticker_writes_no_g40_row_a_pre_open_clock_writes_none():
    card = _card()
    held = gate_ledger.build_watchlist_suppression_rows(
        [card], rec_date=AS_OF, source="cron", held_tickers={"xyz"})
    assert held == []
    pre = gate_ledger.build_watchlist_suppression_rows(
        [card], rec_date=AS_OF, source="app", now_et=datetime(2026, 12, 23, 8, 0, tzinfo=ET))
    assert pre == []
    after = gate_ledger.build_watchlist_suppression_rows(
        [card], rec_date=AS_OF, source="app", now_et=datetime(2026, 12, 23, 10, 0, tzinfo=ET))
    assert [r["gate_id"] for r in after] == ["G-40"]


def test_t8_stretch_unread_writes_no_row():
    unread = wa.build_watchlist_recommendation(
        "XYZ", _card_data(108.0, None), entry_ctx=_entry_ctx())
    assert unread["hold_kind"] == "stretch_unread" and unread["suppression_kind"] is None
    assert gate_ledger.build_watchlist_suppression_rows(
        [unread], rec_date=AS_OF, source="cron") == []


def test_t8_trend_plus_stretch_still_writes_g37_only():
    card = _card(ctx=_entry_ctx(trend_state=HOLD_S))
    assert card["hold_kind"] == "trend" and card["suppression_kind"] == "entry_trend"
    assert {h["check"] for h in card["holds"]} == {"trend", "stretch"}
    rows = gate_ledger.build_watchlist_suppression_rows([card], rec_date=AS_OF, source="cron")
    assert [r["gate_id"] for r in rows] == ["G-37"]


# ═════════════════════════ T9: the registry and held-buys maps ═════════════════════
def test_t9_g40_is_registered_classified_and_phrased():
    assert "G-40" in GATE_IDS
    assert "G-40" in ghb.HELD_CALL_GATES["downgrade"]
    assert "G-40" not in ghb.HELD_CALL_GATES["new_pick"]
    assert "G-40" not in ghb.HELD_CALL_GATES["add_winner"]
    assert ghb.GATE_PHRASES["G-40"] == "the price-stretch hold"
    assert ghb.gate_phrase("G-40") == "the price-stretch hold"
    # the pre-registered regime populations are deliberately unchanged
    assert "G-40" not in ghb.TREND_HOLD_GATES
    from stock_analyzer import enter_now_readout as eno
    assert "G-40" not in eno._HELD_GATES


def test_t9_pick_order_names_g13_before_g40_before_the_later_gates():
    order = ghb._PICK_ORDER
    assert order.index("G-40") == order.index("G-13") + 1
    assert order.index("G-40") < order.index("G-25")


def _g40_row(rec_date="2026-12-22", **over):
    r = {"ticker": "CPA", "gate_id": "G-40", "lane": "downgrade", "rec_date": rec_date,
         "counterfactual": True, "composite_score": None, "source": "cron"}
    r.update(over)
    return r


def _flat_trades():
    return pd.DataFrame(
        [{"ticker": "OTHER", "action": "BUY", "shares": 1, "traded_at": "2026-12-10T10:00:00-05:00"}],
        columns=["ticker", "action", "shares", "traded_at"])


def test_t9_a_buy_the_day_after_a_g40_row_on_a_flat_name_is_bought_while_held():
    prepared = ghb.prepare_holds([_g40_row()])
    assert "CPA" in prepared
    out = ghb.holds_for(prepared, "CPA", date(2026, 12, 23),
                        date(2026, 12, 23) - timedelta(days=C.SELF_TRACK_MATCH_LOOKBACK_DAYS),
                        _flat_trades())
    assert ghb.held_by_ids(out) == ["G-40"]
    cap = ghb.log_trade_caption([_g40_row(rec_date="2026-12-23")], "CPA", date(2026, 12, 23),
                                _flat_trades())
    assert cap is not None and "the price-stretch hold" in cap
    # a held name's row is not counted (the Watchlist held-name rule applies to G-40 too)
    held = pd.DataFrame(
        [{"ticker": "CPA", "action": "BUY", "shares": 5, "traded_at": "2026-12-10T10:00:00-05:00"}])
    assert ghb.log_trade_caption([_g40_row(rec_date="2026-12-23")], "CPA", date(2026, 12, 23),
                                 held) is None


def test_t9_a_tie_between_g13_and_g40_names_g13_and_g40_outranks_the_later_gates():
    rows = ghb.holds_for(ghb.prepare_holds([_g40_row(), _g40_row(gate_id="G-13")]),
                         "CPA", date(2026, 12, 22), date(2026, 12, 22), _flat_trades())
    assert ghb.pick_hold(rows)["gate_id"] == "G-13"
    assert ghb._pick_rank("G-13") > ghb._pick_rank("G-40") > ghb._pick_rank("G-25")


def test_t9_the_bought_while_held_caption_names_the_price_stretch():
    assert "price stretch" in stv.gate_held_caption(3)


# ═════════════════════════ T10: the Watchlist card ═════════════════════════════════
def test_t10_a_stretched_not_held_buy_is_entry_held_with_the_exact_strings():
    card = _card(price=108.0)
    reason, clears = _expected_hold_texts(108.0)
    assert card["action"] == "ENTRY_HELD" and card["hold_kind"] == "stretch"
    assert card["hold_reason"] == reason and card["clears_when"] == clears
    assert card["holds"][0]["check"] == "stretch" and card["holds"][0]["gate_id"] == "G-40"
    assert card["suppression_kind"] == "entry_stretch"
    assert card["gate_value"] == pytest.approx(4.0) and card["gate_threshold"] == MAX
    assert reason in card["summary"] and clears in card["detail"]
    assert "size" not in card and "shares" not in card
    _no_markup(reason, clears)
    assert "how far its price has run is deferred, not rejected" in card["institutional_lens"]
    assert ee.held_label(card) == "Held: price stretched"


def test_t10_in_lane_the_same_name_is_enter_now_and_not_wired_is_too():
    lane = _card(ctx=_entry_ctx(grow_lane=True))
    assert lane["action"] == "ENTER_NOW"
    unwired = _card(ctx={k: v for k, v in _entry_ctx().items() if k not in ("as_of", "grow_lane")})
    assert unwired["action"] == "ENTER_NOW"
    clean = _card(price=100.0)
    assert clean["action"] == "ENTER_NOW"


def test_t10_a_card_with_no_frame_is_held_as_the_abstention_with_no_row():
    unread = wa.build_watchlist_recommendation(
        "XYZ", _card_data(108.0, None), entry_ctx=_entry_ctx())
    assert unread["action"] == "ENTRY_HELD" and unread["hold_kind"] == "stretch_unread"
    assert unread["hold_reason"].startswith("the price stretch couldn't be measured (")
    assert ee.held_label(unread) == "Held: price stretch couldn't be measured"


def test_t10_the_labels_and_the_run_and_ticker_contexts_carry_the_wiring():
    assert ee.HELD_KIND_LABELS["stretch"] == "price stretched"
    assert ee.HELD_KIND_LABELS["stretch_unread"] == "price stretch couldn't be measured"
    rc = ee.watchlist_run_ctx(_FLAT, [], AS_OF, datetime(2026, 12, 23, 10, 0, tzinfo=ET))
    assert rc["as_of"] == AS_OF
    tc = ee.watchlist_ticker_ctx(rc, sector="Technology", classified=True, news_items=[])
    assert tc["as_of"] == AS_OF and tc["grow_lane"] is None
    tc2 = ee.watchlist_ticker_ctx(rc, sector="Technology", classified=True, news_items=[],
                                  grow_lane=True)
    assert tc2["grow_lane"] is True and tc2["as_of"] == AS_OF


# ═════════════════════════ T11: the Analysis / Research decision ═══════════════════
def _bd_stretched(price=108.0, df=None, etf=False):
    base = _bd_etf_bundle() if etf else _bd_bundle()
    return {**base, "current_price": price, "stop": price - 8.0,
            "targets": {"base": price + 32.0, "base_source": "analyst"},
            "df": calm_df(end=date(2026, 12, 18)) if df is None else df}


def _bd_run(bundle=None):
    r = _run_for(bundle)
    r["run_ctx"] = {**r["run_ctx"], "as_of": BD_TODAY}
    return r


def _budget(grow_tickers=()):
    return {"day": BD_TODAY.isoformat(), "grow_tickers": list(grow_tickers), "per_ticker": {}}


def _bd_decide(bundle, book=None, **kw):
    return bd.decide(ticker=BD_TICKER, bundle=bundle, sctx=_sctx(), news_items=[
        {"title": "Fine quarter", "compound": 0.3}],
        book=book or _book(budget=_budget(), allocs={}), run=_bd_run(bundle), today=BD_TODAY,
        now_et=datetime(2026, 12, 21, 10, 5, tzinfo=ET), epoch=7, **kw)


def test_t11_stretched_outside_the_lane_is_withheld_and_in_lane_is_offered(monkeypatch):
    calls = []
    real = erh.in_lane

    def _counted(*a, **k):
        calls.append((a, k))
        return real(*a, **k)
    monkeypatch.setattr(erh, "in_lane", _counted)
    d = _bd_decide(_bd_stretched())
    assert d["offer_size"] is False and d["entry_checked"] is True
    assert d["hold"]["check"] == "stretch"
    assert d["reason_if_no_size"] == d["hold"]["reason"]
    # R:R and stretch read ONE lane: the price_held read (XcheckGrowTodaySize C3a). The one other
    # read carries no price_held and only picks the dispute's "Clears when" wording.
    assert sum(1 for _a, _k in calls if "price_held" in _k) == 1
    assert len(calls) <= 2 and all(set(_k) <= {"price_held"} for _a, _k in calls)
    banner = ee.analysis_hold_banner(d, tone_state=_FLAT)
    assert banner["title"].startswith("Not an entry today — held: the price is 4.0 ATRs above")
    assert "📋 Watchlist applies the same check." in banner["body"]
    assert f"Clears when: {d['hold']['clears_when']}." in banner["body"]
    assert ee.analysis_shares_label(d) == "— (on hold: price stretched)"
    # the lane read from the book's budget: Grow Today's own name is offered
    calls.clear()
    lane = _bd_decide(_bd_stretched(), book=_book(budget=_budget([BD_TICKER]), allocs={}))
    assert lane["offer_size"] is True and lane["hold"] is None
    assert sum(1 for _a, _k in calls if "price_held" in _k) == 1 and len(calls) <= 2
    note = next(p for p in lane["passed"] if p["check"] == "stretch")
    assert note["lane"] is True


def test_t11_an_unread_frame_withholds_the_size_as_the_abstention():
    b = _bd_stretched()
    b.pop("df")
    d = _bd_decide(b)
    assert d["offer_size"] is False and d["hold"]["check"] == "stretch_unread"
    assert ee.analysis_shares_label(d) == "— (on hold: price stretch couldn't be measured)"


def test_t11_a_clean_name_is_still_sized_and_a_stretch_note_is_recorded():
    d = _bd_decide(_bd_stretched(price=100.0))
    assert d["offer_size"] is True and d["hold"] is None
    assert any(p["check"] == "stretch" for p in d["passed"])


def test_t11_an_etf_hold_carries_same_check_none_and_no_watchlist_sentence():
    d = _bd_decide(_bd_stretched(etf=True))
    assert d["offer_size"] is False and d["hold"]["check"] == "stretch"
    assert "same_check" in d["hold"] and d["hold"]["same_check"] is None
    banner = ee.analysis_hold_banner(d, tone_state=_FLAT)
    assert "Watchlist" not in banner["body"]


def test_t11_the_decision_signature_passes_the_lane_through_buy_decision():
    import inspect
    assert "grow_lane" in inspect.signature(ee.analysis_entry_decision).parameters
    tree = shared_tree(ROOT / "stock_analyzer" / "buy_decision.py")
    lane_reads = [c for c in ast.walk(tree) if isinstance(c, ast.Call)
                  and getattr(c.func, "attr", None) == "in_lane"]
    # ONE lane read decides (the one with price_held, XcheckGrowTodaySize C3a); the other read
    # (no price_held) only picks the dispute's "Clears when" wording (`_dispute_clears`)
    deciding = [c for c in lane_reads if any(k.arg == "price_held" for k in c.keywords)]
    assert len(deciding) == 1 and len(lane_reads) == 2


# ═════════════════════════ T12: the Stretch tile ═══════════════════════════════════
def _tile(tiles):
    found = [t for t in tiles if t["label"] == "Stretch"]
    assert len(found) <= 1
    return found[0] if found else None


_HOLD = {"check": "stretch", "reason": "the price is 4.0 ATRs above its 20-day average, "
         f"past the {MAX:g} ATR entry limit", "gate_id": "G-40"}
_UNREAD = {"check": "stretch_unread",
           "reason": "the price stretch couldn't be measured (no daily price history)"}


def _dec(holds=(), passed=(), crashed=False):
    return {"entry_checked": True, "offer_size": False, "hold": holds[0] if holds else None,
            "holds": list(holds), "unchecked": [], "passed": list(passed), "crashed": crashed}


def test_t12_stretch_hold_tile_is_false_with_its_reason():
    t = _tile(ee.analysis_gate_tiles(_dec([_HOLD])))
    assert t == {"label": "Stretch", "state": False, "detail": _HOLD["reason"]}


def test_t12_stretch_unread_tile_is_false_could_not_be_measured():
    t = _tile(ee.analysis_gate_tiles(_dec([_UNREAD])))
    assert t == {"label": "Stretch", "state": False, "detail": "couldn't be measured"}


def test_t12_in_lane_tile_is_not_checked_grow_today_decides():
    note = {"check": "stretch", "lane": True, "detail": "🏠 Grow Today decides this name's entry"}
    t = _tile(ee.analysis_gate_tiles(_dec(passed=[note])))
    assert t == {"label": "Stretch", "state": None,
                 "detail": "🏠 Grow Today decides this name's entry"}


def test_t12_clear_tile_is_true_with_its_detail():
    note = {"check": "stretch", "stretch": 1.5,
            "detail": f"1.5 ATRs above its 20-day average — inside the {MAX:g} ATR entry limit"}
    t = _tile(ee.analysis_gate_tiles(_dec(passed=[note])))
    assert t == {"label": "Stretch", "state": True, "detail": note["detail"]}


def test_t12_crashed_tile_reads_not_checked_even_with_no_stretch_hold():
    # C2 review N5: a crashed entry check leaves NO stretch hold or note on the decision, so the
    # tile used to vanish before its `crashed` branch; like the other tiles it reads "not checked"
    t = _tile(ee.analysis_gate_tiles(_dec(crashed=True)))
    assert t == {"label": "Stretch", "state": None, "detail": "not checked"}
    # and a stray hold on a crashed decision still reads "not checked", never a false verdict
    t2 = _tile(ee.analysis_gate_tiles(_dec([_HOLD], crashed=True)))
    assert t2 == {"label": "Stretch", "state": None, "detail": "not checked"}
    # placed last, after the other (all "not checked") tiles
    labels = [x["label"] for x in ee.analysis_gate_tiles(_dec(crashed=True))]
    # D1 C2: the "Own chart" tile follows (also "not checked" on a crash); the Stretch tile keeps
    # its index and the first four tiles theirs
    assert labels[-2:] == ["Stretch", "Own chart"]
    assert labels[:4] == ["Market tone", "Macro", "News", "Data fresh"]


def test_t12_the_tile_is_placed_last_after_the_journal_and_trend_tiles():
    journal = {"check": "trades_unread", "reason": "your trade journal couldn't be read"}
    tiles = ee.analysis_gate_tiles(_dec([journal, _HOLD]), trend_state=HOLD_S)
    labels = [t["label"] for t in tiles]
    assert labels[-1] == "Stretch" and "Journal" in labels and "Market trend" in labels
    sold = {"check": "sold_today", "reason": "you sold it today"}
    labels = [t["label"] for t in ee.analysis_gate_tiles(_dec([sold, _HOLD]))]
    assert labels[-2:] == ["Sold today", "Stretch"]
    # the existing tiles keep their indices
    assert labels[:4] == ["Market tone", "Macro", "News", "Data fresh"]


def test_t12_no_tile_when_the_check_is_not_wired():
    d = ee.analysis_entry_decision(
        bundle={"asset_type": None}, basis="equity", label="Buy", held=False,
        run_ctx=ee.watchlist_run_ctx(_FLAT, [], AS_OF, datetime(2026, 12, 23, 10, 0, tzinfo=ET)) | {"as_of": None},
        sector="Technology", classified=True, news_items=[], earnings=None, today=AS_OF,
        ticker="AAA")
    assert _tile(ee.analysis_gate_tiles(d)) is None
    # wired, a real decision gets the tile
    run = ee.watchlist_run_ctx(_FLAT, [], AS_OF, datetime(2026, 12, 23, 10, 0, tzinfo=ET))
    wired = ee.analysis_entry_decision(
        bundle=_bundle(108.0, calm_df()), basis="equity", label="Buy", held=False,
        run_ctx=run, sector="Technology", classified=True, news_items=[], earnings=None,
        today=AS_OF, ticker="AAA", grow_lane=False)
    assert wired["hold"]["check"] == "stretch"
    assert _tile(ee.analysis_gate_tiles(wired))["state"] is False


def test_t12_no_tile_when_the_entry_check_did_not_run():
    assert _tile(ee.analysis_gate_tiles({"entry_checked": False, "holds": [], "passed": []})) is None
    assert ee.analysis_gate_tiles(None) == []


# ═════════════════════════ T13: the redeploy leg ═══════════════════════════════════
def _rb_df():
    return calm_df(end=date(2026, 12, 7))             # the session before RB_TODAY (Tue 12-08)


def _rb_stretched(price=108.0, df=None):
    return _rb_bundle(current_price=price, df=_rb_df() if df is None else df)


def test_t13_a_stretched_candidate_is_held_with_the_stretch_sentence():
    r = _rb_decide(bundle=_rb_stretched(), as_of=RB_TODAY, grow_lane=False)
    assert r["state"] == "held"
    legs = {h["check"]: h for h in r["holds"]}
    assert "stretch" in legs
    reason, clears = _expected_hold_texts(108.0)
    assert legs["stretch"]["sentence"] == f"Its price is stretched: {reason}."
    # redeploy legs read after "It returns " (entry_posture.py), so a bare condition gets
    # "when " from redeploy_buy_check._clears, like every other leg.
    assert legs["stretch"]["clears_when"] == "when " + clears
    assert r["binding"]["check"] == "stretch"
    _no_markup(legs["stretch"]["sentence"], legs["stretch"]["clears_when"])


def test_t13_grow_lane_true_passes_and_not_wired_passes():
    assert _rb_decide(bundle=_rb_stretched(), as_of=RB_TODAY, grow_lane=True)["state"] == "pass"
    assert _rb_decide(bundle=_rb_stretched())["state"] == "pass"           # as_of None: unwired
    assert _rb_decide(bundle=_rb_stretched(price=100.0), as_of=RB_TODAY,
                      grow_lane=False)["state"] == "pass"


def test_t13_an_unread_frame_is_the_abstention_a_policy_hold_outranks_it():
    b = _rb_bundle(current_price=108.0)
    r = _rb_decide(bundle=b, as_of=RB_TODAY, grow_lane=False)
    assert r["state"] == "held" and r["binding"]["check"] == "stretch_unread"
    leg = next(h for h in r["holds"] if h["check"] == "stretch_unread")
    assert leg["sentence"].startswith("Its price stretch couldn't be measured (")
    macro = {"sectors": {RB_SEC}, "reasons": {RB_SEC: "CPI (2026-12-10) — 2d away"}}
    both = _rb_decide(bundle=b, as_of=RB_TODAY, grow_lane=False, macro_map=macro)
    assert both["binding"]["check"] == "macro"


def test_t13_check_stretch_follows_trend_in_the_redeploy_checks_tuple_and_the_kwargs_pass():
    tree = shared_tree(ROOT / "stock_analyzer" / "redeploy_buy_check.py")
    decide = next(n for n in ast.walk(tree)
                  if isinstance(n, ast.FunctionDef) and n.name == "decide")
    call = next(c for c in ast.walk(decide) if isinstance(c, ast.Call)
                and getattr(c.func, "attr", getattr(c.func, "id", None)) == "entry_check")
    kw = {k.arg: k.value for k in call.keywords}
    names = [getattr(e, "attr", getattr(e, "id", None)) for e in kw["checks"].elts]
    # the price-dispute abstention is last (XcheckGrowTodaySize C3a, as in DEFAULT_CHECKS)
    # D1 C2: the own-chart check sits between the stretch and the dispute
    assert names[-4:] == ["check_trend", "check_stretch", "check_deterioration",
                          "check_price_dispute"]
    assert "as_of" in kw and "grow_lane" in kw
    import inspect
    p = inspect.signature(rbc.decide).parameters
    assert p["as_of"].default is None and p["grow_lane"].default is None


# ═════════════════════════ T17: the time-context matrix ════════════════════════════
def _frame_on(dates, closes, tz=None, hi=1.0, lo=1.0):
    idx = pd.DatetimeIndex(dates)
    if tz:
        idx = idx.tz_localize(tz)
    c = pd.Series(closes, index=idx, dtype=float)
    return pd.DataFrame({"Open": c, "High": c + hi, "Low": c - lo, "Close": c})


def _holiday_frame():
    days = pd.bdate_range(end="2026-12-24", periods=60)        # no 12-25: Christmas
    closes = [100.0] * 59 + [120.0]                            # the half day 12-24 is distinct
    return _frame_on(days, closes)


def test_t17_weekend_and_holiday_visits_read_thursdays_half_day_as_the_last_bar():
    df = _holiday_frame()
    for as_of in (date(2026, 12, 25), date(2026, 12, 26), date(2026, 12, 27),
                  date(2026, 12, 28)):
        m = es.measure(df, as_of, 110.0)
        assert m["state"] == "ok" and math.isclose(m["sma"], 101.0), as_of    # (19*100+120)/20
    assert math.isclose(es.measure(df, date(2026, 12, 24), 110.0)["sma"], 100.0)   # excluded


def test_t17_pre_open_a_premarket_row_dated_today_never_enters():
    plain = calm_df(tz="America/New_York")
    pre = pd.concat([plain, _frame_on(
        [pd.Timestamp("2026-12-23 08:00")], [900.0], tz="America/New_York")])
    a, b = es.measure(plain, AS_OF, 106.0), es.measure(pre, AS_OF, 106.0)
    assert a["state"] == b["state"] == "ok"
    assert a["sma"] == b["sma"] and a["atr"] == b["atr"] and a["stretch"] == b["stretch"]


def test_t17_after_hours_the_completed_bar_set_is_the_same_at_10am_and_6pm():
    base = list(pd.bdate_range(end="2026-12-22", periods=59))
    closes = [100.0] * 59
    today = [pd.Timestamp("2026-12-23")]
    at_ten = _frame_on(base + today, closes + [105.0], hi=1.0, lo=1.0)     # partial bar
    at_six = _frame_on(base + today, closes + [110.0])                     # the full bar
    at_six.loc[today[0], "High"] = 112.0                                   # only today's bar
    at_six.loc[today[0], "Low"] = 107.0                                    # differs in range
    a, b = es.measure(at_ten, AS_OF, 106.0), es.measure(at_six, AS_OF, 106.0)
    assert a["state"] == b["state"] == "ok"
    assert a["sma"] == b["sma"] and a["atr"] == b["atr"]


def test_t17_dst_spring_forward_monday_with_a_tz_aware_index():
    days = pd.bdate_range(end="2027-03-15", periods=60)
    closes = [100.0] * 58 + [120.0, 900.0]                      # Fri 03-12 = 120, Mon 03-15 = 900
    df = _frame_on(days, closes, tz="America/New_York")
    mon = es.measure(df, date(2027, 3, 15), 110.0)
    assert mon["state"] == "ok" and math.isclose(mon["sma"], 101.0)      # Mon's bar is excluded
    tue = es.measure(df, date(2027, 3, 16), 110.0)
    assert math.isclose(tue["sma"], (18 * 100.0 + 120.0 + 900.0) / 20)   # now it is completed


def test_t17_a_utc_stamped_index_reads_the_et_session_date_on_both_sides_of_the_dst_change():
    # each daily bar stamped 21:00 UTC (16:00 / 17:00 ET): the ET session date is the same day
    days = pd.bdate_range(end="2027-03-15", periods=60)
    stamps = [d + pd.Timedelta(hours=21) for d in days]
    closes = [100.0] * 58 + [120.0, 900.0]
    df = _frame_on(stamps, closes, tz="UTC")
    mon = es.measure(df, date(2027, 3, 15), 110.0)
    assert math.isclose(mon["sma"], 101.0)


# ═════════════════════════ T18: rounding ═══════════════════════════════════════════
def test_t18_a_hold_just_past_the_limit_never_prints_the_limit_as_its_stretch():
    price = _price_for(3.52)
    h = ee.check_stretch(_ctx(_bundle(price, calm_df())))
    assert h["kind"] == "hold"
    assert "3.52 ATRs above" in h["reason"]
    assert f"{MAX:g} ATRs above" not in h["reason"]          # never "3.5 ... past the 3.5"
    assert h["reason"].endswith(f"past the {MAX:g} ATR entry limit")


@pytest.mark.parametrize("stretch,want", [
    (3.52, "3.52"), (3.56, "3.6"), (4.0, "4.0"), (3.501, "3.501"), (3.5001, "just over 3.5"),
    (3.5000001, "just over 3.5"), (3.55, "3.55"), (3.96, "4.0"), (12.34, "12.3"),
])
def test_t18b_fmt_over_never_prints_the_limit_for_a_stretch_past_it(stretch, want):
    assert es.fmt_over(stretch, 3.5) == want
    assert float(es.fmt_over(stretch, 3.5).replace("just over ", "")) >= 3.5
    if not want.startswith("just over"):
        assert float(want) > 3.5                             # strictly past, never equal


def test_t18b_the_hold_reason_uses_fmt_over_so_3_56_reads_3_6():
    h = ee.check_stretch(_ctx(_bundle(_price_for(3.56), calm_df())))
    assert "3.6 ATRs above" in h["reason"]
    h2 = ee.check_stretch(_ctx(_bundle(_price_for(3.5 + 1e-6), calm_df())))
    assert "just over 3.5 ATRs above" in h2["reason"]


def test_t18_a_clear_just_inside_the_limit_shows_two_decimals():
    c = ee.check_stretch(_ctx(_bundle(_price_for(3.46), calm_df())))
    assert c["kind"] == "passed"
    assert c["detail"] == (
        f"3.46 ATRs above its 20-day average — inside the {MAX:g} ATR entry limit")


def test_t18_a_clear_price_that_is_less_than_a_tenth_of_a_percent_away_says_so():
    price = _price_for(3.5 + 1e-4)                            # a hair above the limit
    h = ee.check_stretch(_ctx(_bundle(price, calm_df())))
    assert h["kind"] == "hold"
    assert "(less than 0.1% below today's price)" in h["clears_when"]


# ═════════════════════════ T19: Grow Today's own tuple (guard, passes at HEAD) ══════
def test_t19_grow_todays_explicit_check_tuple_excludes_check_stretch():
    src = (ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    assert "check_stretch" not in src
    tree = shared_tree(ROOT / "stock_analyzer" / "daily_briefing.py")
    calls = [c for c in ast.walk(tree) if isinstance(c, ast.Call)
             and getattr(c.func, "attr", getattr(c.func, "id", None)) == "entry_check"]
    assert calls, "Grow Today's entry_check call moved: re-pin this guard"
    for c in calls:
        kw = {k.arg: k.value for k in c.keywords}
        assert "checks" in kw, "an entry_check call without checks= would run DEFAULT_CHECKS"
        checks = kw["checks"]
        if isinstance(checks, ast.Name):
            # XcheckGrowTodaySize C1: `_checks`, the base tuple (the first assignment); the only
            # other assignment appends the price-dispute check, never the stretch check
            base = next(n.value for n in ast.walk(tree) if isinstance(n, ast.Assign)
                        and any(isinstance(t, ast.Name) and t.id == checks.id for t in n.targets))
            assert isinstance(base, ast.Tuple)
            checks = base
        names = [getattr(e, "attr", getattr(e, "id", None)) for e in checks.elts]
        assert names == ["check_stale", "check_news", "check_earnings"]
        assert "as_of" not in kw and "grow_lane" not in kw

"""1b C3a (owner Q7): the shared composite lookup reads a withheld or ETF verdict right.

`signal_reconciliation.lookup_composite` used to read a bundle's equity `rec` / `total`
whatever `pillar_availability.verdict_basis` said. A withheld bundle (a pillar unmeasured)
therefore classed by its fabricated-neutral number and could read "go" / "Signals Agree";
an ETF bundle's verdict lives in `etf_rec` / `etf_total`, not `rec` / `total`.
"""
import itertools
from datetime import date

import pandas as pd
import pytest

from stock_analyzer.constants import COMPOSITE_BUY
from stock_analyzer.daily_briefing import _cross_reference
from stock_analyzer.portfolio import WITHHELD_SIGNAL
from stock_analyzer.signal_reconciliation import (
    _composite_class,
    classify_composite_direction,
    effective_verdict_bucket,
    lookup_composite,
    reconcile_signals,
)

_TODAY = date(2026, 7, 27)
_LABEL = "🔍 No decision — verdict withheld"


def _withheld_bundle(**o):
    b = {"rec": {"label": "Strong Buy"}, "total": 90.0,
         "fundamentals_available": False, "val_available": True, "t_available": True}
    b.update(o)
    return b


def _etf_bundle(**o):
    b = {"asset_type": "etf", "fundamentals_available": False, "val_available": False,
         "t_available": True, "etf_available": True,
         "rec": {"label": "Sell"}, "total": 20.0,
         "etf_rec": {"label": "Buy"}, "etf_total": 77.0}
    b.update(o)
    return b


def _equity_bundle():
    return {"rec": {"label": "Strong Buy"}, "total": 85.0,
            "fundamentals_available": True, "val_available": True, "t_available": True}


# ── lookup_composite ─────────────────────────────────────────────────────────

def test_withheld_bundle_reads_withheld_not_its_number():
    assert lookup_composite("AAA", None, {"AAA": _withheld_bundle()}) == (WITHHELD_SIGNAL, None)


def test_technical_unmeasured_bundle_reads_withheld():
    b = _equity_bundle()
    b["t_available"] = False
    assert lookup_composite("AAA", None, {"AAA": b}) == (WITHHELD_SIGNAL, None)


def test_etf_bundle_reads_etf_rec_and_total_never_rec_total():
    sig, scr = lookup_composite("QQQ", None, {"QQQ": _etf_bundle()})
    assert (sig, scr) == ("Buy", 77.0)


def test_equity_bundle_reads_as_today():
    assert lookup_composite("AAA", None, {"AAA": _equity_bundle()}) == ("Strong Buy", 85.0)


def test_empty_and_none_bundle_read_none_none_not_withheld():
    assert lookup_composite("AAA", None, {"AAA": {}}) == (None, None)
    assert lookup_composite("AAA", None, {"AAA": None}) == (None, None)
    assert lookup_composite("AAA", None, None) == (None, None)
    assert lookup_composite("AAA", None, {}) == (None, None)


def test_port_df_withheld_signal_reads_withheld():
    df = pd.DataFrame([{"Ticker": "AAA", "Signal": WITHHELD_SIGNAL, "Score": 90.0}])
    assert lookup_composite("AAA", df, None) == (WITHHELD_SIGNAL, None)


def test_port_df_nan_score_reads_withheld():
    df = pd.DataFrame([{"Ticker": "AAA", "Signal": "🟢 Buy", "Score": float("nan")}])
    assert lookup_composite("AAA", df, None) == (WITHHELD_SIGNAL, None)


def test_port_df_normal_row_as_today():
    df = pd.DataFrame([{"Ticker": "AAA", "Signal": "Hold", "Score": 55.0}])
    assert lookup_composite("AAA", df, None) == ("Hold", 55.0)


def test_port_df_withheld_wins_over_a_buy_bundle():
    df = pd.DataFrame([{"Ticker": "AAA", "Signal": WITHHELD_SIGNAL, "Score": None}])
    sig, scr = lookup_composite("AAA", df, {"AAA": _equity_bundle()})
    assert (sig, scr) == (WITHHELD_SIGNAL, None)


# ── _composite_class / classify_composite_direction ──────────────────────────

def test_withheld_class_is_withheld_never_buy_even_with_a_high_score():
    assert _composite_class(WITHHELD_SIGNAL, 90.0) == "withheld"
    assert classify_composite_direction(WITHHELD_SIGNAL, 90.0) == "withheld"
    assert classify_composite_direction(WITHHELD_SIGNAL, None) == "withheld"
    assert 90.0 >= COMPOSITE_BUY


# ── reconcile_signals ────────────────────────────────────────────────────────

def test_reconcile_withheld_is_verify_with_the_exact_label():
    r = reconcile_signals("AAA", 85, composite_score=None, composite_signal=WITHHELD_SIGNAL)
    assert r["verdict"] == "verify"
    assert r["label"] == _LABEL
    assert r["composite_available"] is False
    assert "withheld" in r["one_liner"]
    assert "no buy decision" in r["one_liner"]


def test_reconcile_withheld_never_go_across_the_matrix():
    for held, mover, earn, known, avail in itertools.product(
        (True, False), (True, False), (None, 3, 30), (None, True, False), (True, False)
    ):
        for score in (None, 90.0):
            r = reconcile_signals(
                "AAA", 85, composite_score=score, composite_signal=WITHHELD_SIGNAL,
                is_held=held, is_mover=mover, earnings_days=earn, earnings_known=known,
                momentum_available=avail,
            )
            assert r["verdict"] != "go"
            assert r["composite_available"] is False


def test_reconcile_withheld_negative_news_skip_may_still_win():
    r = reconcile_signals("AAA", 85, composite_signal=WITHHELD_SIGNAL, news_sentiment=-0.9)
    assert r["verdict"] == "skip"


def test_withheld_reconciled_verify_buckets_unverified():
    r = reconcile_signals("AAA", 85, composite_signal=WITHHELD_SIGNAL)
    assert effective_verdict_bucket({"verdict_reconciled": r}) == "unverified"


# ── daily_briefing._cross_reference ──────────────────────────────────────────

def _scanner_row():
    return dict(Signal="Buy", Score=80.0, RSI=60.0, Trend="Up")


def test_cross_reference_withheld_composite_is_unverified_never_confirmed():
    res = _cross_reference("AAA", _scanner_row(), None, [], {}, _TODAY,
                           composites={"AAA": _withheld_bundle()})
    assert res["verdict"] == "unverified"
    assert res["verdict"] != "confirmed"
    assert res["composite_available"] is False
    assert any(c.startswith("Composite signal: verdict withheld") for c in res["conflicts"])
    assert res["verdict_reconciled"]["verdict"] == "verify"
    assert res["verdict_reconciled"]["label"] == _LABEL


def test_cross_reference_withheld_held_name_is_unverified():
    df = pd.DataFrame([{"Ticker": "AAA", "Signal": WITHHELD_SIGNAL, "Score": None}])
    res = _cross_reference("AAA", _scanner_row(), df, [], {}, _TODAY)
    assert res["verdict"] == "unverified"
    assert res["is_held"] is True


def test_cross_reference_withheld_with_other_conflict_is_never_confirmed():
    news = [{"ticker": "AAA", "compound": -0.5, "headline": "bad news"}]
    res = _cross_reference("AAA", _scanner_row(), None, news, {}, _TODAY,
                           composites={"AAA": _withheld_bundle()})
    assert res["verdict"] != "confirmed"


def test_cross_reference_equity_buy_composite_still_confirmed():
    res = _cross_reference("AAA", _scanner_row(), None, [], {}, _TODAY,
                           composites={"AAA": _equity_bundle()})
    assert res["verdict"] == "confirmed"
    assert res["composite_available"] is True
    assert not any("withheld" in c for c in res["conflicts"])


def test_cross_reference_etf_bundle_reads_etf_verdict():
    res = _cross_reference("QQQ", _scanner_row(), None, [], {}, _TODAY,
                           composites={"QQQ": _etf_bundle()})
    assert res["verdict"] == "confirmed"   # etf_rec "Buy" (77), not rec "Sell" (20)
    assert any("Buy" in a and "77" in a for a in res["agreed"])


def test_withheld_beats_the_earnings_unconfirmed_verify():
    # C3a review 2026-12-26: a withheld name with an unconfirmed earnings date has no
    # decision at all, never "Verify — earnings date unconfirmed"
    from stock_analyzer.portfolio import WITHHELD_SIGNAL
    from stock_analyzer.signal_reconciliation import reconcile_signals
    r = reconcile_signals("AAA", 85.0, composite_score=None, composite_signal=WITHHELD_SIGNAL,
                          earnings_known=False)
    assert r["verdict"] == "verify" and r["label"] == "🔍 No decision — verdict withheld"

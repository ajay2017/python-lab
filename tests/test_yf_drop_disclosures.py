"""YfBatchDropsTicker C2 (owner D2 + D3, 2026-12-19): name the unread inputs on four readouts.

A yfinance batch download can drop one ticker without raising, so four market readouts used
to read a missing input as a calm / flat / complete one:

  (3) Nasdaq     tone card said "Nasdaq +0.00%" for a missing NASDAQ row.
  (2) Regime     the macro regime scored on fewer than its seven signals without saying so.
  (4) Cross-asset the Brief said nothing when unread signals could have reached the notice.
  (5) Factor     "Your portfolio leans X" among the factors that happened to come back.

The decisions live in `tone_freshness`, `macro_regime_inputs`, `cross_asset_view` and
`factor_tilt_view` (pure); app.py is render-only wiring, pinned here by AST at both ends.
"""
from __future__ import annotations

import ast
import copy
import inspect
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
import yfinance

from stock_analyzer import cross_asset as ca_mod
from stock_analyzer import cross_asset_view as cav
from stock_analyzer import factor_tilt_view as ftv
from stock_analyzer import macro_calendar as mc
from stock_analyzer import macro_regime_inputs as mri
from stock_analyzer import tone_freshness as tf
from stock_analyzer.constants import (
    CROSS_ASSET_HYG_TREND_DAYS,
    CROSS_ASSET_STRESS_BRIEF_SCORE,
    FACTOR_ETF_TICKERS,
)
from stock_analyzer.util import factor_tilt_evidence_line
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

_REPO = Path(__file__).resolve().parent.parent
_ET = ZoneInfo("America/New_York")


# ═════════════════════════ (3) Nasdaq: tone_card_view ═════════════════════════════
def _mc(**kw):
    c = {"tone": "bull", "sp500_pct": 0.8, "nasdaq_pct": 1.0, "leading_sectors": [],
         "tone_available": True}
    c.update(kw)
    return c


_NOW = datetime(2026, 11, 25, 11, 0, tzinfo=_ET)


def test_nasdaq_row_read_shows_the_percent():
    v = tf.tone_card_view(_mc(nasdaq_available=True), _NOW)
    assert v["nq_line"] == "Nasdaq +1.00%"


def test_nasdaq_flag_absent_on_an_old_bundle_reads_as_available():
    v = tf.tone_card_view(_mc(), _NOW)
    assert v["nq_line"] == "Nasdaq +1.00%"


def test_nasdaq_available_false_says_not_read_never_a_flat_zero():
    v = tf.tone_card_view(_mc(nasdaq_available=False, nasdaq_pct=0.0), _NOW)
    assert v["nq_line"] == "Nasdaq — not read"
    assert "0.00" not in v["nq_line"]


@pytest.mark.parametrize("pct", [None, float("nan"), float("inf"), "1.0", True])
def test_nasdaq_non_finite_or_non_number_says_not_read(pct):
    v = tf.tone_card_view(_mc(nasdaq_pct=pct), _NOW)
    assert v["nq_line"] == "Nasdaq — not read"


def test_nasdaq_pct_key_missing_says_not_read():
    ctx = _mc()
    del ctx["nasdaq_pct"]
    assert tf.tone_card_view(ctx, _NOW)["nq_line"] == "Nasdaq — not read"


def test_nasdaq_flag_none_is_not_the_explicit_false():
    # Only an explicit False means "row not read"; a None flag falls to the value check.
    assert tf.tone_card_view(_mc(nasdaq_available=None), _NOW)["nq_line"] == "Nasdaq +1.00%"


def test_negative_nasdaq_keeps_its_sign():
    assert tf.tone_card_view(_mc(nasdaq_pct=-0.5), _NOW)["nq_line"] == "Nasdaq -0.50%"


def test_unread_tone_still_gives_no_nasdaq_line():
    v = tf.tone_card_view({"tone": "flat", "sp500_pct": 0.0, "nasdaq_pct": 0.0,
                           "tone_available": False}, _NOW)
    assert v["tone_key"] == "unread" and v["nq_line"] is None


def test_headless_read_market_context_flags_a_missing_nasdaq_row(monkeypatch):
    from stock_analyzer import headless_alert_engine as hae
    rows = [{"short": "S&P 500", "change_pct": 0.4}]
    monkeypatch.setattr("stock_analyzer.data.fetch_market_indices", lambda: rows)
    ctx = hae._read_market_context()
    assert ctx["nasdaq_available"] is False and ctx["nasdaq_pct"] == 0.0
    assert ctx["tone_available"] is True

    rows.append({"short": "NASDAQ", "change_pct": -1.25})
    ctx = hae._read_market_context()
    assert ctx["nasdaq_available"] is True and ctx["nasdaq_pct"] == pytest.approx(-1.25)


def _dicts_with_key(tree: ast.AST, key: str) -> list:
    return [n for n in ast.walk(tree) if isinstance(n, ast.Dict)
            and any(isinstance(k, ast.Constant) and k.value == key for k in n.keys)]


def _val(d: ast.Dict, key: str):
    for k, v in zip(d.keys, d.values):
        if isinstance(k, ast.Constant) and k.value == key:
            return v
    return None


def test_app_market_context_dicts_all_carry_nasdaq_available():
    tree = shared_tree(_REPO / "app.py")
    dicts = _dicts_with_key(tree, "nasdaq_pct")
    mc_dicts = [d for d in dicts if _val(d, "tone") is not None]     # the market_context dicts
    assert len(mc_dicts) == 3, "success dict + the two flat fallbacks"
    for d in mc_dicts:
        assert _val(d, "nasdaq_available") is not None, ast.unparse(d)[:120]
    flags = sorted(ast.unparse(_val(d, "nasdaq_available")) for d in mc_dicts)
    assert flags == ["False", "False", "_nq_row is not None"]


def test_headless_market_context_dicts_all_carry_nasdaq_available():
    tree = ast.parse((_REPO / "stock_analyzer" / "headless_alert_engine.py")
                     .read_text(encoding="utf-8"))
    dicts = [d for d in _dicts_with_key(tree, "nasdaq_pct") if _val(d, "tone") is not None]
    assert len(dicts) == 2, "the producer (_read_market_context) + the fallback"
    flags = sorted(ast.unparse(_val(d, "nasdaq_available")) for d in dicts
                   if _val(d, "nasdaq_available") is not None)
    assert flags == ["False", "_nq is not None"]


# ═════════════════════════ (2) Regime: macro_regime_inputs ════════════════════════
def test_regime_signal_labels_are_the_seven_macro_calendar_literals():
    src = (_REPO / "stock_analyzer" / "macro_calendar.py").read_text(encoding="utf-8")
    fn = next(n for n in ast.walk(ast.parse(src))
              if isinstance(n, ast.FunctionDef) and n.name == "detect_macro_regime")
    seen = []
    for n in ast.walk(fn):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr == "append" and ast.unparse(n.func.value) == "signals"
                and n.args and isinstance(n.args[0], ast.Tuple)
                and isinstance(n.args[0].elts[0], ast.Constant)):
            seen.append((n.lineno, n.args[0].elts[0].value))
    labels = list(dict.fromkeys(v for _, v in sorted(seen)))
    assert labels == list(mri.REGIME_SIGNAL_LABELS)
    assert len(mri.REGIME_SIGNAL_LABELS) == 7


def test_unread_labels_basic_and_canonical_order():
    sigs = [("VIX", "14.0", "🟢", "rate_cut"), ("Fed Funds", "3.5% (holding)", "→", None)]
    assert mri.unread_labels(sigs) == ["CPI YoY", "2s10s Spread", "Unemployment Δ3m",
                                       "HY Spread", "SPY 20d Return"]


def test_unread_labels_all_and_none():
    assert mri.unread_labels([]) == list(mri.REGIME_SIGNAL_LABELS)
    full = [(lbl, "x", "→", None) for lbl in mri.REGIME_SIGNAL_LABELS]
    assert mri.unread_labels(full) == []


def test_not_computable_and_unavailable_readings_count_as_present():
    sigs = [("Unemployment Δ3m", "not computable: FRED has no Oct 2025 value", "⚠️", None),
            ("CPI YoY", "unavailable (Rate-Cut Optimism can't be selected)", "⚠️", None)]
    out = mri.unread_labels(sigs)
    assert "Unemployment Δ3m" not in out and "CPI YoY" not in out


@pytest.mark.parametrize("junk", [None, "abc", 42, {}, [None], [()], [1, 2]])
def test_unread_labels_never_raises_on_junk(junk):
    assert isinstance(mri.unread_labels(junk), list)
    assert isinstance(mri.with_unread_entries(junk), list)


def test_with_unread_entries_appends_neutral_not_read_tuples_without_mutating():
    sigs = [("VIX", "14.0", "🟢", "rate_cut")]
    before = list(sigs)
    out = mri.with_unread_entries(sigs)
    assert sigs == before and out is not sigs
    assert out[0] == before[0]
    appended = out[1:]
    assert [t[0] for t in appended] == [lbl for lbl in mri.REGIME_SIGNAL_LABELS if lbl != "VIX"]
    assert all(t[1:] == ("not read", "⚠️", None) for t in appended)


def test_coverage_tag_exact_and_quiet_cases():
    assert mri.coverage_tag({"unread_signals": ["VIX"]}) == "  ·  1 of 7 inputs not read"
    assert mri.coverage_tag({"unread_signals": ["VIX", "HY Spread", "Fed Funds"]}) == \
        "  ·  3 of 7 inputs not read"
    for quiet in ({}, {"unread_signals": []}, {"unread_signals": None}, None, "x", 3,
                  {"label": "no key"}):
        assert mri.coverage_tag(quiet) == ""


def _mk_df(spy, vix):
    return pd.DataFrame(
        list(zip(spy, vix)),
        columns=pd.MultiIndex.from_tuples([("Close", "SPY"), ("Close", "^VIX")]),
    )


def _regime_setup(monkeypatch, fred_map, download):
    # FRED: only the undated HY series answers; every dated series is down, so Fed Funds,
    # 2s10s and Unemployment are unread and CPI is present as an "unavailable" pill.
    monkeypatch.setattr(mc, "_fred_obs", lambda sid, limit, key: fred_map.get(sid, []))
    monkeypatch.setattr(mc, "_fred_obs_dated", lambda sid, limit, key: [])
    monkeypatch.setattr(yfinance, "download", download)


def _raise(*a, **k):
    raise RuntimeError("no network in tests")


_FRED_HY = {"BAMLH0A0HYM2": [2.5]}          # 250 bps: calm, rate_cut +2 / recession_fear -2

_SCENARIOS = {
    "vix_all_nan": (lambda *a, **k: _mk_df([100.0, 105.5], [float("nan"), float("nan")]),
                    ["Fed Funds", "2s10s Spread", "Unemployment Δ3m", "VIX"]),
    "download_raises": (_raise,
                        ["Fed Funds", "2s10s Spread", "Unemployment Δ3m", "SPY 20d Return", "VIX"]),
    "both_columns_missing": (lambda *a, **k: pd.DataFrame(
        {("Close", "QQQ"): [1.0, 2.0]}), ["Fed Funds", "2s10s Spread", "Unemployment Δ3m",
                                          "SPY 20d Return", "VIX"]),
    "all_market_read": (lambda *a, **k: _mk_df([100.0, 105.5], [14.0, 14.0]),
                        ["Fed Funds", "2s10s Spread", "Unemployment Δ3m"]),
}


@pytest.mark.parametrize("name", sorted(_SCENARIOS))
def test_detect_regime_names_unread_inputs_exactly(monkeypatch, name):
    download, expected_unread = _SCENARIOS[name]
    _regime_setup(monkeypatch, _FRED_HY, download)
    r = mc.detect_macro_regime("key")
    assert r["unread_signals"] == expected_unread
    pills = [s for s in r["signals"] if s[1] == "not read"]
    assert [p[0] for p in pills] == expected_unread
    assert all(p[2:] == ("⚠️", None) for p in pills)
    # CPI had no usable value but its "unavailable" pill exists: present, not unread.
    assert "CPI YoY" not in r["unread_signals"]
    assert any(s[0] == "CPI YoY" for s in r["signals"])
    assert r["source"] == "fred+market"


@pytest.mark.parametrize("name", sorted(_SCENARIOS))
def test_detect_regime_scores_and_label_identical_to_the_run_without_the_disclosure(
        monkeypatch, name):
    download, _ = _SCENARIOS[name]
    _regime_setup(monkeypatch, _FRED_HY, download)
    with_disclosure = mc.detect_macro_regime("key")

    # The same inputs with the disclosure switched off: scores / label must not move.
    monkeypatch.setattr(mri, "with_unread_entries", lambda s: list(s))
    monkeypatch.setattr(mri, "unread_labels", lambda s: [])
    without = mc.detect_macro_regime("key")

    for k in ("scores", "regime", "label", "icon", "color", "bg", "confidence",
              "fed_trend", "cpi_yoy", "cpi_yoy_month", "cpi_yoy_basis", "rationale", "source"):
        assert with_disclosure[k] == without[k], k
    read_only = [s for s in with_disclosure["signals"] if s[1] != "not read"]
    assert read_only == without["signals"]
    assert without["unread_signals"] == []


def test_detect_regime_vix_nan_scores_hand_computed(monkeypatch):
    """HY 250bp calm (+2 rate_cut, -2 recession) and SPY +5.5% (+2 / -2); the unread VIX
    adds nothing, so the totals are 4 / -4 (not 5 / -5)."""
    _regime_setup(monkeypatch, _FRED_HY, _SCENARIOS["vix_all_nan"][0])
    r = mc.detect_macro_regime("key")
    assert r["scores"]["rate_cut"] == 4 and r["scores"]["recession_fear"] == -4


def test_detect_regime_all_signals_unread_returns_the_untouched_neutral_constant(monkeypatch):
    before = copy.deepcopy(mc._NEUTRAL_REGIME)
    _regime_setup(monkeypatch, {}, _raise)
    r = mc.detect_macro_regime("key")
    assert r is mc._NEUTRAL_REGIME
    assert mc._NEUTRAL_REGIME == before
    assert "unread_signals" not in r and r["signals"] == []


def test_detect_regime_never_mutates_neutral_regime_across_partial_runs(monkeypatch):
    before = copy.deepcopy(mc._NEUTRAL_REGIME)
    for name in sorted(_SCENARIOS):
        _regime_setup(monkeypatch, _FRED_HY, _SCENARIOS[name][0])
        mc.detect_macro_regime("key")
    assert mc._NEUTRAL_REGIME == before


def test_app_regime_banners_append_the_coverage_tag():
    src = (_REPO / "app.py").read_text(encoding="utf-8")
    assert "macro_regime_inputs.coverage_tag(_regime)" in src
    assert "macro_regime_inputs.coverage_tag(_rgt_regime)" in src


# ═════════════════════════ (4) Cross-asset: cross_asset_view ══════════════════════
_KEYS = list(cav.SIGNAL_DISPLAY_NAMES)


def _ca(stressed=(), unread=(), summary="2 of 5 cross-asset signals showing stress (x).",
        score=None):
    d = {}
    for k in _KEYS:
        if k in unread:
            d[k] = {"stressed": False, "label": "—", "detail": "data unavailable",
                    "available": False}
        else:
            d[k] = {"stressed": k in stressed, "label": "l", "detail": "d", "available": True}
    d["score"] = len(stressed) if score is None else score
    d["label"] = "Calm"
    d["summary"] = summary
    return d


_OFFLINE = ("📡 Cross-asset macro signals are offline (market data unavailable) — "
            "no stress read this run.")
_STRESS_OLD = ("📡 **Cross-asset:** {summary} "
               "Check the **🔗 Risk Analysis** page for the full breakdown.")


def test_display_names_are_the_seven_risk_analysis_names_in_order():
    assert list(cav.SIGNAL_DISPLAY_NAMES.items()) == [
        ("credit", "Credit spreads (HYG)"), ("vix_term", "VIX term structure"),
        ("dollar", "Dollar (DXY)"), ("copper", "Copper"), ("curve", "Yield curve (3m10y)"),
        ("oil", "Oil (WTI, 5d move)"), ("yield_shock", "10Y yield (5d move)")]
    assert set(cav.SIGNAL_DISPLAY_NAMES) == set(ca_mod._SIGNAL_NAMES)


def test_min_score_default_is_the_constant():
    assert inspect.signature(cav.brief_notice).parameters["min_score"].default \
        == CROSS_ASSET_STRESS_BRIEF_SCORE


def test_unread_keys_missing_key_and_false_flag_are_unread():
    ca = _ca(unread=("copper",))
    del ca["oil"]
    assert cav.unread_keys(ca) == ["copper", "oil"]
    assert cav.unread_keys(None) == _KEYS and cav.unread_keys({}) == _KEYS
    assert cav.unread_keys(_ca()) == []


@pytest.mark.parametrize("ca", [None, "x", [], {}, 3,
                                {k: {"available": False} for k in _KEYS}])
def test_brief_notice_offline_is_the_existing_string_verbatim(ca):
    n = cav.brief_notice(ca)
    assert n == {"kind": "offline", "text": _OFFLINE}


def test_brief_notice_real_total_outage_is_offline():
    assert cav.brief_notice(ca_mod.compute_cross_asset_signals({}))["kind"] == "offline"


def test_brief_notice_calm_and_below_min_with_everything_read_is_none():
    assert cav.brief_notice(_ca()) is None
    assert cav.brief_notice(_ca(stressed=("credit",))) is None      # 1 < 2


def test_brief_notice_stress_all_read_is_the_existing_text_verbatim():
    ca = _ca(stressed=("credit", "copper"))
    n = cav.brief_notice(ca)
    assert n["kind"] == "stress"
    assert n["text"] == _STRESS_OLD.format(summary=ca["summary"])
    assert cav.brief_notice(_ca(stressed=("credit", "copper", "oil")))["kind"] == "stress"


def test_brief_notice_stress_with_unread_names_them_before_the_check_pointer():
    ca = _ca(stressed=("credit", "copper"), unread=("dollar", "oil"))
    n = cav.brief_notice(ca)
    assert n["kind"] == "stress"
    assert n["text"] == (
        f"📡 **Cross-asset:** {ca['summary']} Dollar (DXY), Oil (WTI, 5d move) couldn't be read. "
        "Check the **🔗 Risk Analysis** page for the full breakdown.")


def test_brief_notice_partial_exact_text():
    ca = _ca(stressed=("credit",), unread=("dollar", "oil"))      # 1 + 2 = 3 >= 2, 1 < 2
    n = cav.brief_notice(ca)
    assert n == {"kind": "partial", "text": (
        "📡 Cross-asset: 1 of 5 signals read show stress; Dollar (DXY), Oil (WTI, 5d move) "
        "couldn't be read, so this is not a calm read.")}


@pytest.mark.parametrize("min_score", [1, 2, 3, 4, 5])
@pytest.mark.parametrize("n_stressed", [0, 1, 2, 3])
@pytest.mark.parametrize("n_unread", [0, 1, 2, 3, 4])
def test_brief_notice_table_boundaries(min_score, n_stressed, n_unread):
    read_keys = _KEYS[n_unread:]                 # the first n_unread keys are unread
    stressed = tuple(read_keys[:n_stressed])
    if len(stressed) < n_stressed:
        pytest.skip("not enough read signals to stress")
    ca = _ca(stressed=stressed, unread=tuple(_KEYS[:n_unread]))
    n = cav.brief_notice(ca, min_score=min_score)
    if n_stressed >= min_score:
        assert n["kind"] == "stress"
    elif n_stressed + n_unread >= min_score:
        assert n["kind"] == "partial"
    else:
        assert n is None, (n_stressed, n_unread, min_score)


def test_partial_boundary_score_plus_unread_is_min_minus_one_versus_min():
    m = 3
    # score 1, unread 1 -> 2 == min - 1: quiet.  score 1, unread 2 -> 3 == min: caption.
    assert cav.brief_notice(_ca(stressed=("credit",), unread=("oil",)), min_score=m) is None
    assert cav.brief_notice(
        _ca(stressed=("credit",), unread=("oil", "copper")), min_score=m)["kind"] == "partial"


def test_brief_notice_never_raises_on_a_bad_score():
    ca = _ca(unread=("oil",))
    ca["score"] = "n/a"
    assert cav.brief_notice(ca) is None        # score reads as 0; 0 + 1 < 2
    ca["score"] = None
    assert cav.brief_notice(ca) is None


def test_brief_notice_partial_from_the_real_scorer():
    n_days = CROSS_ASSET_HYG_TREND_DAYS
    idx = pd.date_range("2024-01-01", periods=n_days, freq="D")
    hyg = pd.DataFrame({"Close": [80 - i * 0.2 for i in range(n_days)]}, index=idx)
    ca = ca_mod.compute_cross_asset_signals({"HYG": hyg})
    assert ca["score"] == 1                                  # credit stressed, the other six unread
    n = cav.brief_notice(ca)
    assert n["kind"] == "partial" and n["text"].startswith("📡 Cross-asset: 1 of 1 signals read")


def test_notice_texts_have_no_dollar_or_html():
    for ca in (_ca(stressed=("credit", "copper"), unread=("dollar",)),
               _ca(stressed=("credit",), unread=("dollar", "oil"))):
        text = cav.brief_notice(ca)["text"]
        assert "$" not in text and "<" not in text


def test_overall_suffix():
    assert cav.overall_suffix(_ca()) == ""
    assert cav.overall_suffix(_ca(unread=("dollar", "oil"))) == " · 2 not read"
    assert cav.overall_suffix(None) == f" · {len(_KEYS)} not read"


def test_app_cross_asset_wiring_has_no_threshold_comparison():
    src = (_REPO / "app.py").read_text(encoding="utf-8")
    assert "_CA_BRIEF_MIN" not in src
    assert "cross_asset_view.brief_notice(_cached_cross_asset())" in src
    assert "cross_asset_view.SIGNAL_DISPLAY_NAMES" in src
    assert "cross_asset_view.overall_suffix(_ca)" in src
    # the stress notice is an info box, the other two kinds captions
    tree = shared_tree(_REPO / "app.py")
    fn_src = [ast.unparse(n) for n in ast.walk(tree) if isinstance(n, ast.If)
              and "_ca_notice['kind'] == 'stress'" in ast.unparse(n.test)]
    assert fn_src and "st.info(_ca_notice['text']" in fn_src[0]
    assert "st.caption(_ca_notice['text'])" in fn_src[0]


# ═════════════════════════ (5) Factor: factor_tilt_view ═══════════════════════════
_LABELS = list(FACTOR_ETF_TICKERS)


def _tilt(skip=(), none=(), value=0.3):
    return {"positions": [{"ticker": "A"}], "n_included": 1, "portfolio_tilt": {
        lbl: (None if lbl in none else round(value + 0.1 * i, 2))
        for i, lbl in enumerate(_LABELS) if lbl not in skip}}


def test_factor_labels_are_the_five_the_app_expects():
    assert _LABELS == ["Momentum", "Value", "Quality", "Low Volatility", "Growth"]


def test_missing_factors_names_absent_labels_only_when_measured():
    assert ftv.missing_factors(_tilt()) == []
    assert ftv.missing_factors(_tilt(skip=("Value",))) == ["Value"]
    assert ftv.missing_factors(_tilt(skip=("Growth", "Value"))) == ["Value", "Growth"]
    assert ftv.missing_factors(None) == []                                   # not measured
    assert ftv.missing_factors({"positions": [], "portfolio_tilt": {}, "n_included": 0}) == []
    assert ftv.missing_factors({"portfolio_tilt": {"Value": None}}) == []    # unusable


def test_a_present_factor_with_no_value_is_not_missing():
    assert ftv.missing_factors(_tilt(none=("Value",))) == []


def test_a_foreign_key_namespace_says_nothing():
    assert ftv.missing_factors({"portfolio_tilt": {"MTUM": 0.81, "VLUE": -0.2}}) == []
    assert ftv.missing_factors({"portfolio_tilt": {"growth": 0.3, "value": -0.6}}) == []


def test_missing_factors_accepts_an_expected_list():
    assert ftv.missing_factors({"portfolio_tilt": {"A": 0.1}}, expected=["A", "B"]) == ["B"]


def test_lean_text_is_todays_sentence_or_none():
    assert ftv.lean_text({"portfolio_tilt": {"Growth": 0.5, "Value": -0.6}}) == (
        "Your portfolio leans **Value**-tilted (weighted correlation **-0.60**).")
    assert ftv.lean_text(None) is None
    assert ftv.lean_text({"portfolio_tilt": {"Growth": None}}) is None
    assert ftv.lean_text({"positions": [], "portfolio_tilt": {}, "n_included": 0}) is None


def test_missing_note_singular_and_plural_exact():
    one = ftv.missing_note(_tilt(skip=("Value",)))
    assert one == ("Value wasn't measured: its fund price couldn't be read this time, "
                   "so the lean is among the 4 factors read.")
    two = ftv.missing_note(_tilt(skip=("Value", "Growth")))
    assert two == ("Value and Growth weren't measured: their fund prices couldn't be read this "
                   "time, so the lean is among the 3 factors read.")
    three = ftv.missing_note(_tilt(skip=("Momentum", "Value", "Growth")))
    assert three.startswith("Momentum, Value and Growth weren't measured: ")
    assert ftv.missing_note(_tilt()) is None
    assert ftv.missing_note(None) is None


def test_evidence_line_complete_read_is_todays_exact_line():
    line = factor_tilt_evidence_line(_tilt())
    assert line == "Factor tilt: portfolio leans Growth-tilted (weighted correlation +0.70)"
    assert "not measured" not in line


def test_evidence_line_with_missing_factor_appends_the_suffix_only():
    base = factor_tilt_evidence_line(_tilt())
    line = factor_tilt_evidence_line(_tilt(skip=("Value",)))
    assert line == ("Factor tilt: portfolio leans Growth-tilted (weighted correlation +0.70)"
                    "; not measured: Value (fund price not read)")
    assert line.startswith(base)
    two = factor_tilt_evidence_line(_tilt(skip=("Value", "Quality")))
    assert two.endswith("; not measured: Value, Quality (fund price not read)")


def test_evidence_line_other_states_are_unchanged():
    assert "NOT MEASURED" in factor_tilt_evidence_line(None)
    assert "no usable per-factor correlation" in factor_tilt_evidence_line(
        {"portfolio_tilt": {"Value": None}})
    assert factor_tilt_evidence_line(
        {"portfolio_tilt": {"MTUM": 0.81, "VLUE": -0.20}}) == (
        "Factor tilt: portfolio leans MTUM-tilted (weighted correlation +0.81)")


def test_llm_golden_fixture_still_carries_the_not_measured_line():
    gold = (_REPO / "tests" / "fixtures" / "llm_requests_golden.json").read_text(encoding="utf-8")
    assert json.dumps(factor_tilt_evidence_line(None), ensure_ascii=False)[1:-1] in gold


def test_app_factor_wiring_uses_the_view():
    src = (_REPO / "app.py").read_text(encoding="utf-8")
    assert "max(_pi_tilt_valid" not in src
    assert "factor_tilt_view.lean_text(_pi_factor_cache)" in src
    assert "factor_tilt_view.missing_note(_pi_factor_cache)" in src


# ═════════════════════════ the three modules are gate files ═══════════════════════
def test_new_modules_are_gate_files_and_pure():
    sys.path.insert(0, str(_REPO / ".claude" / "hooks"))
    import pre_tool_checks as p
    for m in ("macro_regime_inputs", "cross_asset_view", "factor_tilt_view"):
        assert f"stock_analyzer/{m}.py" in p._GATE_FILES, m
        src = (_REPO / "stock_analyzer" / f"{m}.py").read_text(encoding="utf-8")
        assert "import streamlit" not in src and "from streamlit" not in src, m


def test_risk_analysis_regime_stress_names_unread_inputs():
    # Review 2026-12-19: the third regime surface (🔗 Risk Analysis → regime stress) carries the tag.
    import pathlib as _pl
    src = (_pl.Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")
    assert "_rs_regime_cov = macro_regime_inputs.coverage_tag(_rs_regime)" in src
    assert "it is picked from the inputs that were read." in src

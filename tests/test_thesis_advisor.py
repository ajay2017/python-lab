"""
Tests for stock_analyzer/thesis_advisor.py — F-1 Thesis Advisor (reviewer) and
F-5 Thesis Authoring (drafter). Zero coverage before this batch. Covers the
two prompt-formatting functions (each field independently gated, several
exact-boundary quirks: RSI zone strictness, the `as_of == "none"` string
quirk, the verdict-line-uses-LAST-match parsing rule with its
verdict_idx==0 no-truncation edge case), the LLM-calling functions via a fake
`sys.modules["anthropic"]` module (mirrors test_analyst_intel.py's/
test_news_intelligence.py's `_install_fake_anthropic()` pattern, extended
with a capturing variant to inspect the exact prompt text sent), the pure
`bundle_evidence()` extractor (the bug it was built to close: reading the
bundle's real key names, not `indicators`/`revenue_growth`/`news`), and
`run_batch_review`'s skip-before-call guard (proven via a review_thesis stub
that raises if invoked with a bad position).
"""
import sys
import types
from datetime import date

import pandas as pd
import pytest

from stock_analyzer import thesis_advisor as ta

pytestmark = pytest.mark.fast


# ─── fake anthropic module helper ────────────────────────────────────────────

class _FakeBlock:
    type = "text"
    def __init__(self, text):
        self.text = text


class _FakeResponse:
    def __init__(self, text):
        self.content = [_FakeBlock(text)]


class _FakeMessages:
    def __init__(self, response_text=None, raise_exc=None):
        self._response_text = response_text
        self._raise_exc = raise_exc

    def create(self, **kwargs):
        if self._raise_exc is not None:
            raise self._raise_exc
        return _FakeResponse(self._response_text)


class _FakeClient:
    def __init__(self, response_text=None, raise_exc=None, **kwargs):
        self.messages = _FakeMessages(response_text, raise_exc)
        self.beta = self  # Sonnet 5.5 (deep) requests go through client.beta.messages


def _install_fake_anthropic(response_text=None, raise_exc=None):
    fake_mod = types.ModuleType("anthropic")
    fake_mod.Anthropic = lambda **kwargs: _FakeClient(response_text, raise_exc)
    sys.modules["anthropic"] = fake_mod


def _install_fake_anthropic_capturing(response_text, captured):
    """Like _install_fake_anthropic but records the create() kwargs so the
    exact prompt text sent to the LLM can be inspected."""
    class _CapturingMessages:
        def create(self, **kwargs):
            captured.append(kwargs)
            return _FakeResponse(response_text)

    class _CapturingClient:
        def __init__(self, **kwargs):
            self.messages = _CapturingMessages()
            self.beta = self

    fake_mod = types.ModuleType("anthropic")
    fake_mod.Anthropic = lambda **kwargs: _CapturingClient(**kwargs)
    sys.modules["anthropic"] = fake_mod


@pytest.fixture(autouse=True)
def _cleanup_fake_anthropic():
    yield
    sys.modules.pop("anthropic", None)


# ─── _format_prompt — technical branch ───────────────────────────────────────

def test_format_prompt_technical_above_below_moving_average():
    above = ta._format_prompt("AAPL", "t", {"technical": {"above_sma50": True}})
    below = ta._format_prompt("AAPL", "t", {"technical": {"above_sma50": False}})
    assert "above the 50-day moving average" in above
    assert "below the 50-day moving average" in below


def test_format_prompt_rsi_overbought_boundary_strictly_above_70():
    at_70 = ta._format_prompt("AAPL", "t", {"technical": {"rsi": 70}})
    above_70 = ta._format_prompt("AAPL", "t", {"technical": {"rsi": 70.01}})
    assert "overbought (>70)" not in at_70
    assert "neutral" in at_70
    assert "overbought (>70)" in above_70


def test_format_prompt_rsi_oversold_boundary_strictly_below_30():
    at_30 = ta._format_prompt("AAPL", "t", {"technical": {"rsi": 30}})
    below_30 = ta._format_prompt("AAPL", "t", {"technical": {"rsi": 29.99}})
    assert "oversold (<30)" not in at_30
    assert "neutral" in at_30
    assert "oversold (<30)" in below_30


def test_format_prompt_momentum_rendered_with_sign():
    out_pos = ta._format_prompt("AAPL", "t", {"technical": {"momentum_1m_pct": 3.2}})
    out_neg = ta._format_prompt("AAPL", "t", {"technical": {"momentum_1m_pct": -3.2}})
    assert "+3.2%" in out_pos
    assert "-3.2%" in out_neg


# ─── _format_prompt — fundamentals branch ────────────────────────────────────

def test_format_prompt_fundamentals_fields_rendered_independently():
    out = ta._format_prompt("AAPL", "t", {"fundamentals": {"revenue_growth": 10.0}})
    assert "Revenue growth: +10.0%." in out
    assert "Profit margin" not in out
    assert "Earnings trend" not in out

    out2 = ta._format_prompt("AAPL", "t", {"fundamentals": {"profit_margin": 22.5}})
    assert "Profit margin: 22.5%." in out2
    assert "Revenue growth" not in out2

    out3 = ta._format_prompt("AAPL", "t", {"fundamentals": {"earnings_trend": "growing"}})
    assert "Earnings trend: growing." in out3


def test_format_prompt_fundamentals_omitted_when_dict_empty():
    out = ta._format_prompt("AAPL", "t", {"fundamentals": {}})
    assert "Fundamentals:" not in out


# ─── _format_prompt — news_headlines ─────────────────────────────────────────

def test_format_prompt_news_headlines_capped_at_12():
    headlines = [f"h{i}" for i in range(15)]
    out = ta._format_prompt("AAPL", "t", {"news_headlines": headlines})
    assert "Recent news (15 headlines):" in out
    rendered = [ln for ln in out.splitlines() if ln.strip().startswith("- h")]
    assert len(rendered) == 12


# ─── _format_prompt — last_earnings ──────────────────────────────────────────

def test_format_prompt_last_earnings_result_and_guidance_independent():
    out = ta._format_prompt("AAPL", "t", {"last_earnings": {"result": "beat EPS"}})
    assert "Last earnings: beat EPS." in out
    assert "Guidance" not in out


def test_format_prompt_last_earnings_omitted_when_neither_key_present():
    out = ta._format_prompt("AAPL", "t", {"last_earnings": {"unrelated": "x"}})
    assert "Earnings:" not in out


# ─── _format_prompt — analyst_consensus ──────────────────────────────────────

def test_format_prompt_analyst_avg_pt_and_n_firms_fallback():
    out = ta._format_prompt("AAPL", "t", {"analyst_consensus": {"avg_pt": 123.456}})
    assert "Avg price target $123.46 across ? firm(s)." in out


def test_format_prompt_analyst_as_of_skipped_when_literal_none_string():
    out = ta._format_prompt(
        "AAPL", "t",
        {"analyst_consensus": {"consensus_rating": "Buy", "as_of": "None"}},
    )
    assert "coverage as of" not in out


def test_format_prompt_analyst_as_of_shown_when_real_value():
    out = ta._format_prompt(
        "AAPL", "t",
        {"analyst_consensus": {"consensus_rating": "Buy", "as_of": "2026-01-01"}},
    )
    assert "coverage as of 2026-01-01" in out


def test_format_prompt_analyst_thesis_capped_at_2_joined_with_semicolon():
    out = ta._format_prompt(
        "AAPL", "t",
        {"analyst_consensus": {"consensus_rating": "Buy", "thesis": ["a", "b", "c"]}},
    )
    assert "Analyst thesis points: a; b." in out
    assert "; c" not in out


# ─── _parse_response ─────────────────────────────────────────────────────────

def test_parse_response_no_verdict_line_defaults_weakening_full_summary():
    text = "Some prose without any verdict line."
    result = ta._parse_response(text)
    assert result["status"] == "WEAKENING"
    assert result["summary"] == text.strip()


def test_parse_response_uses_last_verdict_line_for_status_and_truncation():
    text = "Verdict: INTACT is mentioned early.\nMore prose.\nVerdict: broken"
    result = ta._parse_response(text)
    assert result["status"] == "BROKEN"
    assert result["summary"] == "Verdict: INTACT is mentioned early. More prose."


def test_parse_response_intact_and_broken_substrings_win():
    assert ta._parse_response("stuff\nVerdict: INTACT")["status"] == "INTACT"
    assert ta._parse_response("stuff\nVerdict: BROKEN")["status"] == "BROKEN"


def test_parse_response_unrecognized_verdict_text_defaults_weakening():
    assert ta._parse_response("stuff\nVerdict: unclear")["status"] == "WEAKENING"


def test_parse_response_verdict_as_first_line_summary_not_truncated():
    text = "Verdict: INTACT"
    result = ta._parse_response(text)
    assert result["status"] == "INTACT"
    assert result["summary"] == text.strip()


# ─── build_review_inputs ─────────────────────────────────────────────────────

def test_build_review_inputs_all_none_defaults():
    result = ta.build_review_inputs()
    assert result == {
        "technical": {}, "fundamentals": {}, "news_headlines": [],
        "last_earnings": {}, "analyst_consensus": {},
        "as_of": None, "earnings": {},
    }


# ─── inputs_hash ──────────────────────────────────────────────────────────────

def test_inputs_hash_key_order_independent():
    a = {"x": 1, "y": 2}
    b = {"y": 2, "x": 1}
    assert ta.inputs_hash(a) == ta.inputs_hash(b)


def test_inputs_hash_different_dict_gives_different_hash():
    assert ta.inputs_hash({"x": 1}) != ta.inputs_hash({"x": 2})


def test_inputs_hash_is_16_char_lowercase_hex():
    h = ta.inputs_hash({"a": 1})
    assert len(h) == 16
    assert h == h.lower()
    int(h, 16)  # raises ValueError if not hex


# ─── review_thesis ────────────────────────────────────────────────────────────

def test_review_thesis_no_api_key_returns_none():
    assert ta.review_thesis("AAPL", "thesis text", {}, api_key="") is None


def test_review_thesis_blank_user_thesis_returns_none():
    assert ta.review_thesis("AAPL", "   ", {}, api_key="fake-key") is None


def test_review_thesis_full_round_trip_intact():
    _install_fake_anthropic("Some supporting prose.\nVerdict: INTACT")
    result = ta.review_thesis("AAPL", "my thesis", {}, api_key="fake-key")
    assert result["status"] == "INTACT"
    assert result["raw"] == "Some supporting prose.\nVerdict: INTACT"
    assert result["model"] == "claude-sonnet-5-5"
    assert "reviewed_at" in result


def test_review_thesis_exception_returns_none():
    _install_fake_anthropic(raise_exc=RuntimeError("boom"))
    assert ta.review_thesis("AAPL", "my thesis", {}, api_key="fake-key") is None


# ─── run_batch_review ────────────────────────────────────────────────────────

def test_run_batch_review_skips_missing_ticker_or_blank_thesis_before_any_call(monkeypatch):
    def _boom(*a, **k):
        raise AssertionError("review_thesis should not be called for a skippable position")
    monkeypatch.setattr(ta, "review_thesis", _boom)

    positions = [
        {"ticker": "", "user_thesis": "something"},
        {"ticker": "AAPL", "user_thesis": "   "},
        {"user_thesis": "something"},  # missing ticker key entirely
    ]
    result = ta.run_batch_review(positions, api_key="fake-key")
    assert result == []


def test_run_batch_review_none_result_excluded_success_included(monkeypatch):
    def fake_review(ticker, user_thesis, inputs, api_key, model="claude-sonnet-4-6"):
        if ticker == "FAIL":
            return None
        return {
            "status": "INTACT", "summary": "looks fine", "raw": "raw text",
            "model": model, "reviewed_at": "2026-01-01T00:00:00+00:00",
        }
    monkeypatch.setattr(ta, "review_thesis", fake_review)

    positions = [
        {"ticker": "FAIL", "user_thesis": "t1", "inputs": {"a": 1}},
        {"ticker": "OK", "user_thesis": "t2", "inputs": {"b": 2}, "trade_date": date(2026, 1, 1)},
    ]
    results = ta.run_batch_review(positions, api_key="fake-key")
    assert len(results) == 1
    r = results[0]
    assert r["ticker"] == "OK"
    assert r["trade_date"] == "2026-01-01"
    assert r["status"] == "INTACT"
    assert r["summary"] == "looks fine"
    assert r["inputs_hash"] == ta.inputs_hash({"b": 2})


def test_run_batch_review_trade_date_defaults_to_today(monkeypatch):
    def fake_review(*a, **k):
        return {"status": "INTACT", "summary": "s", "raw": "r", "model": "m", "reviewed_at": "x"}
    monkeypatch.setattr(ta, "review_thesis", fake_review)

    positions = [{"ticker": "OK", "user_thesis": "t", "inputs": {}}]
    results = ta.run_batch_review(positions, api_key="fake-key")
    assert results[0]["trade_date"] == str(date.today())


# ─── _format_authoring_prompt ─────────────────────────────────────────────────

def test_format_authoring_prompt_company_and_sector_only_when_present():
    out = ta._format_authoring_prompt("AAPL", {"company_name": "Apple Inc", "sector": "Tech"})
    assert "Company: Apple Inc" in out
    assert "Sector: Tech" in out

    out2 = ta._format_authoring_prompt("AAPL", {})
    assert "Company:" not in out2
    assert "Sector:" not in out2


def test_format_authoring_prompt_engine_gates_cleared_only_when_nonempty():
    out = ta._format_authoring_prompt(
        "AAPL",
        {"engine": {"composite": 80, "band": "Strong Buy", "conviction": "High",
                     "gates_cleared": ["gate1", "gate2"]}},
    )
    assert "Composite score 80/100" in out
    assert "(Strong Buy)" in out
    assert "conviction High" in out
    assert "Cleared entry checks: gate1, gate2." in out

    out2 = ta._format_authoring_prompt("AAPL", {"engine": {"composite": 80}})
    assert "Cleared entry checks" not in out2


def test_format_authoring_prompt_fundamentals_and_catalyst_rendered():
    out = ta._format_authoring_prompt(
        "AAPL",
        {"fundamentals": {"revenue_growth": 5.0},
         "catalyst": {"next_earnings_date": "2026-08-01", "note": "note text"}},
    )
    assert "Revenue growth +5.0%." in out
    assert "Next earnings 2026-08-01." in out
    assert "note text" in out


def test_format_authoring_prompt_news_headlines_capped_at_12():
    inputs = {"news_headlines": [f"h{i}" for i in range(15)]}
    out = ta._format_authoring_prompt("AAPL", inputs)
    rendered = [ln for ln in out.splitlines() if ln.strip().startswith("- h")]
    assert len(rendered) == 12


def test_format_authoring_prompt_technical_labelled_entry_timing_not_thesis():
    out = ta._format_authoring_prompt("AAPL", {"technical": {"above_sma50": True, "rsi": 60}})
    assert "Entry timing (NOT the thesis):" in out
    assert "Technical:" not in out  # distinguishes from the reviewer prompt's plain label


def test_format_authoring_prompt_regime_rendered_as_own_line():
    out = ta._format_authoring_prompt("AAPL", {"regime": "Rate-Cut Optimism"})
    assert "Market regime: Rate-Cut Optimism." in out

    out_absent = ta._format_authoring_prompt("AAPL", {})
    assert "Market regime:" not in out_absent


# ─── build_authoring_inputs ───────────────────────────────────────────────────

def test_build_authoring_inputs_all_none_defaults():
    result = ta.build_authoring_inputs()
    assert result == {
        "company_name": None, "sector": None, "engine": {}, "fundamentals": {},
        "catalyst": {}, "news_headlines": [], "technical": {}, "regime": None,
        "as_of": None,
    }


# ─── draft_thesis ─────────────────────────────────────────────────────────────

def test_draft_thesis_no_api_key_returns_none():
    assert ta.draft_thesis("AAPL", {}, api_key="") is None


def test_draft_thesis_empty_response_text_returns_none():
    _install_fake_anthropic("   ")
    assert ta.draft_thesis("AAPL", {}, api_key="fake-key") is None


def test_draft_thesis_full_round_trip():
    _install_fake_anthropic("A candidate thesis. Breaks if margins compress.")
    result = ta.draft_thesis("AAPL", {}, api_key="fake-key")
    assert result["draft"] == "A candidate thesis. Breaks if margins compress."
    assert result["model"] == "claude-sonnet-5-5"
    assert "generated_at" in result


def test_draft_thesis_exception_returns_none():
    _install_fake_anthropic(raise_exc=RuntimeError("boom"))
    assert ta.draft_thesis("AAPL", {}, api_key="fake-key") is None


# ─── bundle_evidence ──────────────────────────────────────────────────────────

def test_bundle_evidence_none_or_empty_df_technical_empty():
    assert ta.bundle_evidence({"df": None})["technical"] == {}
    assert ta.bundle_evidence({"df": pd.DataFrame()})["technical"] == {}


def test_bundle_evidence_missing_sma50_column_above_sma50_none():
    df = pd.DataFrame({"Close": [100.0] * 25})
    result = ta.bundle_evidence({"df": df})
    assert result["technical"]["above_sma50"] is None


def test_bundle_evidence_rsi_all_nan_returns_none_not_crash():
    df = pd.DataFrame({"Close": [100.0] * 25, "RSI": [float("nan")] * 25})
    result = ta.bundle_evidence({"df": df})
    assert result["technical"]["rsi"] is None


def test_bundle_evidence_momentum_requires_more_than_21_rows_strictly():
    df21 = pd.DataFrame({"Close": [float(i) for i in range(1, 22)]})  # len == 21
    result21 = ta.bundle_evidence({"df": df21})
    assert result21["technical"]["momentum_1m_pct"] is None

    df22 = pd.DataFrame({"Close": [float(i) for i in range(1, 23)]})  # len == 22
    result22 = ta.bundle_evidence({"df": df22})
    close = df22["Close"]
    expected = (close.iloc[-1] / close.iloc[-21] - 1) * 100
    assert result22["technical"]["momentum_1m_pct"] == pytest.approx(expected)


def test_bundle_evidence_earnings_growth_growing_and_contracting_sign():
    growing = ta.bundle_evidence({"financials": {"earnings_growth": 0.15}})
    assert growing["fundamentals"]["earnings_trend"] == "growing ~15% YoY"

    zero = ta.bundle_evidence({"financials": {"earnings_growth": 0.0}})
    assert zero["fundamentals"]["earnings_trend"] == "growing ~0% YoY"

    contracting = ta.bundle_evidence({"financials": {"earnings_growth": -0.08}})
    assert contracting["fundamentals"]["earnings_trend"] == "contracting ~8% YoY"


def test_bundle_evidence_earnings_growth_none_trend_none():
    result = ta.bundle_evidence({"financials": {"earnings_growth": None}})
    assert result["fundamentals"]["earnings_trend"] is None


def test_bundle_evidence_news_headlines_filters_and_caps_at_15():
    headlines = (
        [{"headline": f"h{i}"} for i in range(17)]
        + [{"headline": ""}, "not a dict", {"other": "x"}]
    )
    result = ta.bundle_evidence({"headlines": headlines})
    assert len(result["news_headlines"]) == 15
    assert all(h.startswith("h") for h in result["news_headlines"])


def test_bundle_evidence_malformed_empty_bundle_degrades_gracefully():
    result = ta.bundle_evidence({})
    assert result == {
        "technical": {},
        "fundamentals": {"revenue_growth": None, "profit_margin": None, "earnings_trend": None},
        "news_headlines": [],
    }


# ─── build_snapshot (Chunk B — evidence-snapshot capture) ────────────────────

def test_build_snapshot_all_none_gives_valid_schema_v1_never_raises():
    snap = ta.build_snapshot(
        evidence=None, composite=None, erosion_score=None, erosion_label=None,
        pt_signal=None, analyst_latest=None, regime=None,
    )
    assert snap == {
        "schema_v": 1,
        "evidence": {"technical": {}, "fundamentals": {}, "news_headlines": []},
        "composite": None,
        "erosion_score": None,
        "erosion_label": None,
        "pt_signal": None,
        "analyst": None,
        "regime": None,
    }


def test_build_snapshot_each_field_populated_individually_preserved():
    evidence = {"technical": {"rsi": 62.0}, "fundamentals": {"revenue_growth": 12.0},
                "news_headlines": ["h1"]}
    pt_signal = {"ticker": "AAPL", "direction": "cut", "pct_change": -0.08}
    analyst_latest = {"latest_article_date": "2026-09-15", "consensus_rating": "Buy"}
    snap = ta.build_snapshot(
        evidence=evidence, composite=72.5, erosion_score=46.0,
        erosion_label="Eroding", pt_signal=pt_signal,
        analyst_latest=analyst_latest, regime="bull",
    )
    assert snap["schema_v"] == 1
    assert snap["evidence"] == evidence
    assert snap["composite"] == 72.5
    assert snap["erosion_score"] == 46.0
    assert snap["erosion_label"] == "Eroding"
    assert snap["pt_signal"] == pt_signal
    assert snap["analyst"] == analyst_latest
    assert snap["regime"] == "bull"


def test_build_snapshot_evidence_none_falls_back_to_empty_shape_not_none():
    snap = ta.build_snapshot(
        evidence=None, composite=80.0, erosion_score=None, erosion_label=None,
        pt_signal=None, analyst_latest=None, regime=None,
    )
    assert snap["evidence"] == {"technical": {}, "fundamentals": {}, "news_headlines": []}
    assert snap["composite"] == 80.0  # unaffected by the evidence fallback


# ─── _composite_band (Chunk C) ───────────────────────────────────────────────

def test_composite_band_none_maps_to_none():
    assert ta._composite_band(None) is None


def test_composite_band_boundaries():
    assert ta._composite_band(ta.COMPOSITE_STRONG_BUY) == "strong_buy"
    assert ta._composite_band(ta.COMPOSITE_STRONG_BUY - 0.01) == "buy"
    assert ta._composite_band(ta.COMPOSITE_BUY) == "buy"
    assert ta._composite_band(ta.COMPOSITE_BUY - 0.01) == "hold"
    assert ta._composite_band(ta.COMPOSITE_HOLD) == "hold"
    assert ta._composite_band(ta.COMPOSITE_HOLD - 0.01) == "sell"
    assert ta._composite_band(ta.COMPOSITE_SELL) == "sell"
    assert ta._composite_band(ta.COMPOSITE_SELL - 0.01) == "strong_sell"
    assert ta._composite_band(0) == "strong_sell"


# ─── diff_snapshots (Chunk C — "what changed since last review") ────────────

def _snap(**kw):
    """Minimal valid snapshot dict builder for diff tests — every field
    defaults to None/schema-valid so a test only has to name what it cares
    about."""
    base = {
        "schema_v": 1,
        "evidence": {"technical": {}, "fundamentals": {}, "news_headlines": []},
        "composite": None,
        "erosion_score": None,
        "erosion_label": None,
        "pt_signal": None,
        "analyst": None,
        "regime": None,
    }
    base.update(kw)
    return base


def test_diff_snapshots_prev_none_returns_empty_list_never_everything_changed():
    curr = _snap(composite=90.0, erosion_score=80.0, erosion_label="Breaking",
                 regime="bear")
    assert ta.diff_snapshots(None, curr, prev_status="INTACT", curr_status="BROKEN") == []


def test_diff_snapshots_no_change_returns_empty_list():
    prev = _snap(composite=70.0)
    curr = _snap(composite=70.0)
    assert ta.diff_snapshots(prev, curr) == []


# composite

def test_diff_composite_band_crossing_fires_even_sub_threshold_move():
    prev = _snap(composite=64.5)   # hold
    curr = _snap(composite=65.5)   # buy — crosses COMPOSITE_BUY=65, only 1.0pt move
    out = ta.diff_snapshots(prev, curr)
    assert len(out) == 1
    assert out[0]["field"] == "composite"
    assert out[0]["tag"] == ta.TAG_DERIVED
    assert "Buy" in out[0]["message"]


def test_diff_composite_exact_threshold_move_fires_no_band_cross():
    # 66 -> 71: both inside the Buy band [COMPOSITE_BUY, COMPOSITE_STRONG_BUY)
    # -- confirms this fires on MAGNITUDE alone, not a band crossing.
    prev = _snap(composite=66.0)
    curr = _snap(composite=66.0 + ta.THESIS_DELTA_COMPOSITE_PTS)
    assert 66.0 + ta.THESIS_DELTA_COMPOSITE_PTS < ta.COMPOSITE_STRONG_BUY  # guard the test's own premise
    out = ta.diff_snapshots(prev, curr)
    assert len(out) == 1 and out[0]["field"] == "composite"


def test_diff_composite_sub_threshold_move_no_band_cross_does_not_fire():
    prev = _snap(composite=66.0)
    curr = _snap(composite=66.0 + ta.THESIS_DELTA_COMPOSITE_PTS - 0.01)
    assert ta.diff_snapshots(prev, curr) == []


def test_diff_composite_none_on_either_side_not_comparable():
    prev = _snap(composite=None)
    curr = _snap(composite=90.0)
    assert ta.diff_snapshots(prev, curr) == []
    prev2 = _snap(composite=90.0)
    curr2 = _snap(composite=None)
    assert ta.diff_snapshots(prev2, curr2) == []


def test_diff_composite_nan_treated_as_not_comparable():
    prev = _snap(composite=float("nan"))
    curr = _snap(composite=90.0)
    assert ta.diff_snapshots(prev, curr) == []


# erosion

def test_diff_erosion_label_change_fires_regardless_of_point_magnitude():
    prev = _snap(erosion_score=40.0, erosion_label="Softening")
    curr = _snap(erosion_score=41.0, erosion_label="Eroding")  # 1pt move, label changed
    out = ta.diff_snapshots(prev, curr)
    assert len(out) == 1 and out[0]["field"] == "erosion" and out[0]["tag"] == ta.TAG_DERIVED


def test_diff_erosion_exact_threshold_move_same_label_fires():
    prev = _snap(erosion_score=30.0, erosion_label="Softening")
    curr = _snap(erosion_score=30.0 + ta.THESIS_DELTA_EROSION_PTS, erosion_label="Softening")
    out = ta.diff_snapshots(prev, curr)
    assert len(out) == 1 and out[0]["field"] == "erosion"


def test_diff_erosion_sub_threshold_move_same_label_does_not_fire():
    prev = _snap(erosion_score=30.0, erosion_label="Softening")
    curr = _snap(erosion_score=30.0 + ta.THESIS_DELTA_EROSION_PTS - 0.01, erosion_label="Softening")
    assert ta.diff_snapshots(prev, curr) == []


def test_diff_erosion_none_on_either_side_not_comparable():
    prev = _snap(erosion_score=None, erosion_label=None)
    curr = _snap(erosion_score=60.0, erosion_label="Eroding")
    assert ta.diff_snapshots(prev, curr) == []
    prev2 = _snap(erosion_score=60.0, erosion_label="Eroding")
    curr2 = _snap(erosion_score=None, erosion_label=None)
    assert ta.diff_snapshots(prev2, curr2) == []


# pt-cut

def test_diff_pt_cut_transition_into_cut_territory_fires():
    prev = _snap(pt_signal={"direction": "flat", "pct_change": -0.02})   # -2%, not a cut
    curr = _snap(pt_signal={"direction": "cut", "pct_change": -0.09})    # -9%, crosses -7% warn
    out = ta.diff_snapshots(prev, curr)
    assert len(out) == 1
    assert out[0]["field"] == "pt_signal"
    assert out[0]["tag"] == ta.TAG_ANALYST


def test_diff_pt_cut_sustained_cut_does_not_refire():
    prev = _snap(pt_signal={"direction": "cut", "pct_change": -0.10})  # already past -7%
    curr = _snap(pt_signal={"direction": "cut", "pct_change": -0.12})  # still past -7%
    assert ta.diff_snapshots(prev, curr) == []


def test_diff_pt_cut_no_signal_does_not_fire():
    prev = _snap(pt_signal=None)
    curr = _snap(pt_signal={"direction": "flat", "pct_change": -0.01})
    assert ta.diff_snapshots(prev, curr) == []


def test_diff_pt_cut_first_ever_cut_with_prev_pt_signal_none_fires():
    prev = _snap(pt_signal=None)
    curr = _snap(pt_signal={"direction": "cut", "pct_change": -0.08})
    out = ta.diff_snapshots(prev, curr)
    assert len(out) == 1 and out[0]["field"] == "pt_signal"


# analyst coverage

def test_diff_new_analyst_coverage_first_ever_fires():
    prev = _snap(analyst=None)
    curr = _snap(analyst={"latest_article_date": "2026-09-15", "consensus_rating": "Buy"})
    out = ta.diff_snapshots(prev, curr)
    assert len(out) == 1
    assert out[0]["field"] == "analyst"
    assert out[0]["tag"] == ta.TAG_ANALYST
    assert "2026-09-15" in out[0]["message"]


def test_diff_new_analyst_coverage_later_date_fires():
    prev = _snap(analyst={"latest_article_date": "2026-09-01", "consensus_rating": "Buy"})
    curr = _snap(analyst={"latest_article_date": "2026-09-15", "consensus_rating": "Buy"})
    out = ta.diff_snapshots(prev, curr)
    assert len(out) == 1 and out[0]["field"] == "analyst"


def test_diff_analyst_coverage_same_date_does_not_fire():
    prev = _snap(analyst={"latest_article_date": "2026-09-15", "consensus_rating": "Buy"})
    curr = _snap(analyst={"latest_article_date": "2026-09-15", "consensus_rating": "Buy"})
    assert ta.diff_snapshots(prev, curr) == []


def test_diff_analyst_coverage_unparseable_date_does_not_fire():
    prev = _snap(analyst=None)
    curr = _snap(analyst={"latest_article_date": "not-a-date"})
    assert ta.diff_snapshots(prev, curr) == []


# regime

def test_diff_regime_change_fires():
    prev = _snap(regime="bull")
    curr = _snap(regime="bear")
    out = ta.diff_snapshots(prev, curr)
    assert len(out) == 1 and out[0]["field"] == "regime" and out[0]["tag"] == ta.TAG_DERIVED


def test_diff_regime_unchanged_does_not_fire():
    prev = _snap(regime="bull")
    curr = _snap(regime="bull")
    assert ta.diff_snapshots(prev, curr) == []


def test_diff_regime_none_on_either_side_not_comparable():
    prev = _snap(regime=None)
    curr = _snap(regime="bear")
    assert ta.diff_snapshots(prev, curr) == []
    prev2 = _snap(regime="bear")
    curr2 = _snap(regime=None)
    assert ta.diff_snapshots(prev2, curr2) == []


# F-1 verdict (status) — separate params, not inside the snapshot dict

def test_diff_status_change_fires():
    prev = _snap()
    curr = _snap()
    out = ta.diff_snapshots(prev, curr, prev_status="INTACT", curr_status="WEAKENING")
    assert len(out) == 1
    assert out[0]["field"] == "status"
    assert out[0]["tag"] == ta.TAG_AI
    assert "INTACT" in out[0]["message"] and "WEAKENING" in out[0]["message"]


def test_diff_status_unchanged_does_not_fire():
    prev = _snap()
    curr = _snap()
    assert ta.diff_snapshots(prev, curr, prev_status="INTACT", curr_status="INTACT") == []


def test_diff_status_none_on_either_side_does_not_fire():
    prev = _snap()
    curr = _snap()
    assert ta.diff_snapshots(prev, curr, prev_status=None, curr_status="WEAKENING") == []
    assert ta.diff_snapshots(prev, curr, prev_status="INTACT", curr_status=None) == []


# multiple simultaneous deltas

def test_diff_multiple_rules_fire_simultaneously_all_returned_not_just_first():
    prev = _snap(composite=50.0, erosion_score=20.0, erosion_label="Intact",
                 pt_signal=None, analyst=None, regime="bull")
    curr = _snap(composite=90.0, erosion_score=80.0, erosion_label="Breaking",
                 pt_signal={"direction": "cut", "pct_change": -0.10},
                 analyst={"latest_article_date": "2026-09-20"}, regime="bear")
    out = ta.diff_snapshots(prev, curr, prev_status="INTACT", curr_status="BROKEN")
    fields = {c["field"] for c in out}
    assert fields == {"composite", "erosion", "pt_signal", "analyst", "regime", "status"}
    assert len(out) == 6


def test_diff_snapshots_never_raises_on_malformed_fields():
    # Both sides present (non-None) wherever possible, so every parsing
    # guard (_finite_float / pct_change*100 / _parse_date_safe) is actually
    # exercised on a genuinely unparseable value, not short-circuited away
    # by an early "is None" check.
    prev = _snap(composite="not-a-number", erosion_score="bad", erosion_label="X",
                 pt_signal={"pct_change": "bad"}, analyst={"latest_article_date": "also-bad"},
                 regime=123)
    curr = _snap(composite=50.0, erosion_score=60.0, erosion_label="X",
                 pt_signal={"pct_change": -0.09}, analyst={"latest_article_date": "not-a-date"},
                 regime=456)
    # Must not raise -- every malformed field degrades to "not comparable"
    # rather than crashing the page.
    out = ta.diff_snapshots(prev, curr, prev_status="INTACT", curr_status="INTACT")
    assert isinstance(out, list)


# ─── generate_earnings_thesis_update ─────────────────────────────────────────

def test_generate_earnings_thesis_update_guards_no_anthropic_import():
    assert ta.generate_earnings_thesis_update("AAPL", "t", {"eps_beat": True}, api_key="") is None
    assert ta.generate_earnings_thesis_update("AAPL", "   ", {"eps_beat": True}, api_key="fake") is None
    assert ta.generate_earnings_thesis_update("AAPL", "t", {}, api_key="fake") is None
    assert ta.generate_earnings_thesis_update("AAPL", "t", None, api_key="fake") is None


def test_generate_earnings_thesis_update_signal_beat():
    _install_fake_anthropic("prose\nVerdict: INTACT")
    result = ta.generate_earnings_thesis_update(
        "AAPL", "t", {"eps_beat": True, "rev_beat": True, "guidance_direction": "raised"},
        api_key="fake",
    )
    assert result["earnings_signal"] == "beat"


def test_generate_earnings_thesis_update_signal_beat_with_maintained_guidance():
    _install_fake_anthropic("prose\nVerdict: INTACT")
    result = ta.generate_earnings_thesis_update(
        "AAPL", "t", {"eps_beat": True, "rev_beat": True, "guidance_direction": "maintained"},
        api_key="fake",
    )
    assert result["earnings_signal"] == "beat"


def test_generate_earnings_thesis_update_signal_miss():
    _install_fake_anthropic("prose\nVerdict: BROKEN")
    result = ta.generate_earnings_thesis_update(
        "AAPL", "t", {"eps_beat": False, "rev_beat": False}, api_key="fake",
    )
    assert result["earnings_signal"] == "miss"


def test_generate_earnings_thesis_update_signal_unknown():
    _install_fake_anthropic("prose\nVerdict: WEAKENING")
    result = ta.generate_earnings_thesis_update(
        "AAPL", "t", {"eps_beat": None, "rev_beat": None}, api_key="fake",
    )
    assert result["earnings_signal"] == "unknown"


def test_generate_earnings_thesis_update_signal_mixed():
    _install_fake_anthropic("prose\nVerdict: WEAKENING")
    result = ta.generate_earnings_thesis_update(
        "AAPL", "t", {"eps_beat": True, "rev_beat": False}, api_key="fake",
    )
    assert result["earnings_signal"] == "mixed"


def test_generate_earnings_thesis_update_eps_line_with_surprise_pct():
    captured = []
    _install_fake_anthropic_capturing("prose\nVerdict: INTACT", captured)
    ta.generate_earnings_thesis_update(
        "AAPL", "t",
        {"actual_eps": 1.5, "estimated_eps": 1.2, "eps_beat": True, "eps_surprise_pct": 25.0},
        api_key="fake",
    )
    prompt = captured[0]["messages"][0]["content"]
    assert "EPS: actual $1.50 vs estimate $1.20" in prompt
    assert "surprise: +25.0%" in prompt


def test_generate_earnings_thesis_update_eps_line_without_surprise_pct():
    captured = []
    _install_fake_anthropic_capturing("prose\nVerdict: INTACT", captured)
    ta.generate_earnings_thesis_update(
        "AAPL", "t", {"actual_eps": 1.5, "estimated_eps": 1.2, "eps_beat": True}, api_key="fake",
    )
    prompt = captured[0]["messages"][0]["content"]
    assert "EPS: actual $1.50 vs estimate $1.20" in prompt
    assert "surprise:" not in prompt


def test_generate_earnings_thesis_update_eps_line_omitted_when_either_missing():
    captured = []
    _install_fake_anthropic_capturing("prose\nVerdict: INTACT", captured)
    ta.generate_earnings_thesis_update("AAPL", "t", {"actual_eps": 1.5}, api_key="fake")
    prompt = captured[0]["messages"][0]["content"]
    assert "EPS:" not in prompt


def test_generate_earnings_thesis_update_revenue_line_gated_similarly():
    captured = []
    _install_fake_anthropic_capturing("prose\nVerdict: INTACT", captured)
    ta.generate_earnings_thesis_update(
        "AAPL", "t", {"actual_revenue": 5.0, "estimated_revenue": 4.5, "rev_beat": True}, api_key="fake",
    )
    prompt = captured[0]["messages"][0]["content"]
    assert "Revenue: actual $5.00B vs estimate $4.50B" in prompt

    captured2 = []
    _install_fake_anthropic_capturing("prose\nVerdict: INTACT", captured2)
    ta.generate_earnings_thesis_update("AAPL", "t", {"actual_revenue": 5.0}, api_key="fake")
    prompt2 = captured2[0]["messages"][0]["content"]
    assert "Revenue:" not in prompt2


def test_generate_earnings_thesis_update_guidance_omitted_when_unknown():
    captured = []
    _install_fake_anthropic_capturing("prose\nVerdict: INTACT", captured)
    ta.generate_earnings_thesis_update("AAPL", "t", {"eps_beat": True}, api_key="fake")
    prompt = captured[0]["messages"][0]["content"]
    assert "Guidance: unknown" not in prompt


def test_generate_earnings_thesis_update_guidance_rendered_when_known():
    captured = []
    _install_fake_anthropic_capturing("prose\nVerdict: INTACT", captured)
    ta.generate_earnings_thesis_update("AAPL", "t", {"guidance_direction": "raised"}, api_key="fake")
    prompt = captured[0]["messages"][0]["content"]
    assert "Guidance: raised" in prompt


def test_generate_earnings_thesis_update_key_narrative_only_when_present():
    captured = []
    _install_fake_anthropic_capturing("prose\nVerdict: INTACT", captured)
    ta.generate_earnings_thesis_update("AAPL", "t", {"key_narrative": "strong demand"}, api_key="fake")
    prompt = captured[0]["messages"][0]["content"]
    assert "Management commentary: strong demand" in prompt

    captured2 = []
    _install_fake_anthropic_capturing("prose\nVerdict: INTACT", captured2)
    ta.generate_earnings_thesis_update("AAPL", "t", {"eps_beat": True}, api_key="fake")
    prompt2 = captured2[0]["messages"][0]["content"]
    assert "Management commentary" not in prompt2


def test_generate_earnings_thesis_update_full_round_trip():
    _install_fake_anthropic("Solid quarter overall.\nVerdict: INTACT")
    result = ta.generate_earnings_thesis_update(
        "AAPL", "t", {"eps_beat": True, "rev_beat": True, "guidance_direction": "raised"},
        api_key="fake",
    )
    assert result == {
        "suggested_status": "INTACT",
        "rationale": "Solid quarter overall.",
        "earnings_signal": "beat",
    }


def test_generate_earnings_thesis_update_exception_returns_none():
    _install_fake_anthropic(raise_exc=RuntimeError("boom"))
    result = ta.generate_earnings_thesis_update("AAPL", "t", {"eps_beat": True}, api_key="fake")
    assert result is None


# ── already_reviewed_today (2026-09-29 cron idempotency fix) ─────────────────
# Real production finding: the weekly thesis cron lane can fire more than
# once on the same Sunday with nothing to stop it -- 24 tickers found with a
# near-duplicate review roughly an hour apart, across 5 separate weeks.

def _reviews_df(rows):
    return pd.DataFrame(rows) if rows else pd.DataFrame(columns=["ticker", "reviewed_at"])


def test_already_reviewed_today_true_for_same_day_utc_row():
    today = date(2026, 9, 27)  # a Sunday
    df = _reviews_df([{"ticker": "AAPL", "reviewed_at": "2026-09-27T22:51:57.378684+00:00"}])
    assert ta.already_reviewed_today("AAPL", df, today) is True


def test_already_reviewed_today_false_for_a_different_day():
    df = _reviews_df([{"ticker": "AAPL", "reviewed_at": "2026-09-20T22:51:57+00:00"}])
    assert ta.already_reviewed_today("AAPL", df, date(2026, 9, 27)) is False


def test_already_reviewed_today_false_for_a_different_ticker():
    df = _reviews_df([{"ticker": "MSFT", "reviewed_at": "2026-09-27T22:51:57+00:00"}])
    assert ta.already_reviewed_today("AAPL", df, date(2026, 9, 27)) is False


def test_already_reviewed_today_case_insensitive_ticker_match():
    df = _reviews_df([{"ticker": "aapl", "reviewed_at": "2026-09-27T22:51:57+00:00"}])
    assert ta.already_reviewed_today("AAPL", df, date(2026, 9, 27)) is True


def test_already_reviewed_today_utc_midnight_boundary_shifts_et_date():
    """A UTC timestamp just after midnight can still be the PREVIOUS day in
    ET (UTC-4/5) -- must compare the ET calendar date, not the raw UTC date,
    or a review that legitimately happened late Sunday ET (already after
    midnight UTC, now Monday UTC) would wrongly read as 'not reviewed
    today' and let the lane review it a second time."""
    # 2026-09-28 02:30 UTC == 2026-09-27 22:30 ET (EDT, UTC-4) -- still Sunday in ET.
    df = _reviews_df([{"ticker": "AAPL", "reviewed_at": "2026-09-28T02:30:00+00:00"}])
    assert ta.already_reviewed_today("AAPL", df, date(2026, 9, 27)) is True
    assert ta.already_reviewed_today("AAPL", df, date(2026, 9, 28)) is False


def test_already_reviewed_today_empty_df_returns_false():
    assert ta.already_reviewed_today("AAPL", pd.DataFrame(), date(2026, 9, 27)) is False
    assert ta.already_reviewed_today("AAPL", None, date(2026, 9, 27)) is False


def test_already_reviewed_today_malformed_timestamp_never_matches():
    """An unparseable reviewed_at must fail toward 'not reviewed today', not
    crash and not accidentally match -- a malformed historical row can never
    suppress a legitimate review."""
    df = _reviews_df([{"ticker": "AAPL", "reviewed_at": "not-a-timestamp"}])
    assert ta.already_reviewed_today("AAPL", df, date(2026, 9, 27)) is False


def test_already_reviewed_today_missing_reviewed_at_column_returns_false():
    df = pd.DataFrame([{"ticker": "AAPL"}])
    assert ta.already_reviewed_today("AAPL", df, date(2026, 9, 27)) is False


def _install_fake_anthropic_no_text_block():
    """A reply with no text block at all (e.g. stop_reason end_turn, empty content)."""
    class _M:
        def create(self, **kwargs):
            return types.SimpleNamespace(content=[], stop_reason="end_turn", usage=None)

    class _C:
        def __init__(self, **kwargs):
            self.messages = _M()
            self.beta = self

    fake_mod = types.ModuleType("anthropic")
    fake_mod.Anthropic = _C
    sys.modules["anthropic"] = fake_mod


def test_review_thesis_no_text_block_returns_none_not_a_weakening_verdict():
    # P1-c: an empty reply used to be parsed by _parse_response, whose safe
    # default is WEAKENING, so the weekly cron saved a fabricated verdict.
    _install_fake_anthropic_no_text_block()
    assert ta.review_thesis("AAPL", "Services growth carries the multiple.", {}, api_key="fake") is None


def test_generate_earnings_thesis_update_no_text_block_returns_none():
    _install_fake_anthropic_no_text_block()
    assert ta.generate_earnings_thesis_update(
        "AAPL", "Services growth carries the multiple.", {"eps_beat": True}, api_key="fake") is None


# ── same_review_today / same_review_notice (DQ-TSLA duplicate-press guard) ───
# 2026-10-27: a double press of Re-evaluate wrote two TSLA rows 30 s apart with
# an identical inputs_hash and paid for two LLM calls.

def _hash_df(rows):
    cols = ["ticker", "reviewed_at", "status", "inputs_hash"]
    return pd.DataFrame(rows, columns=cols) if rows else pd.DataFrame(columns=cols)


_TODAY = date(2026, 10, 27)


def test_same_review_today_matches_same_ticker_hash_today_and_returns_latest():
    df = _hash_df([
        {"ticker": "TSLA", "reviewed_at": "2026-10-27T15:00:00+00:00", "status": "INTACT", "inputs_hash": "h1"},
        {"ticker": "TSLA", "reviewed_at": "2026-10-27T15:00:30+00:00", "status": "WEAKENING", "inputs_hash": "h1"},
    ])
    got = ta.same_review_today("TSLA", "h1", df, _TODAY)
    assert got == {"reviewed_at": "2026-10-27T15:00:30+00:00", "status": "WEAKENING"}


def test_same_review_today_latest_wins_regardless_of_row_order():
    df = _hash_df([
        {"ticker": "TSLA", "reviewed_at": "2026-10-27T15:00:30+00:00", "status": "WEAKENING", "inputs_hash": "h1"},
        {"ticker": "TSLA", "reviewed_at": "2026-10-27T15:00:00+00:00", "status": "INTACT", "inputs_hash": "h1"},
    ])
    assert ta.same_review_today("TSLA", "h1", df, _TODAY)["status"] == "WEAKENING"


def test_same_review_today_different_hash_is_none():
    df = _hash_df([{"ticker": "TSLA", "reviewed_at": "2026-10-27T15:00:00+00:00", "status": "INTACT", "inputs_hash": "h1"}])
    assert ta.same_review_today("TSLA", "h2", df, _TODAY) is None


def test_same_review_today_other_ticker_is_none():
    df = _hash_df([{"ticker": "AAPL", "reviewed_at": "2026-10-27T15:00:00+00:00", "status": "INTACT", "inputs_hash": "h1"}])
    assert ta.same_review_today("TSLA", "h1", df, _TODAY) is None


def test_same_review_today_yesterday_et_is_none():
    df = _hash_df([{"ticker": "TSLA", "reviewed_at": "2026-10-26T15:00:00+00:00", "status": "INTACT", "inputs_hash": "h1"}])
    assert ta.same_review_today("TSLA", "h1", df, _TODAY) is None


def test_same_review_today_utc_next_day_after_8pm_et_still_counts_as_today_et():
    # 2026-10-28 02:30 UTC == 2026-10-27 22:30 ET (EDT) -> today (10-27) in ET.
    df = _hash_df([{"ticker": "TSLA", "reviewed_at": "2026-10-28T02:30:00+00:00", "status": "INTACT", "inputs_hash": "h1"}])
    assert ta.same_review_today("TSLA", "h1", df, date(2026, 10, 27)) is not None
    assert ta.same_review_today("TSLA", "h1", df, date(2026, 10, 28)) is None


def test_same_review_today_utc_same_day_but_previous_et_day_does_not_count():
    # 2026-10-27 03:00 UTC == 2026-10-26 23:00 ET -> NOT 10-27 in ET.
    df = _hash_df([{"ticker": "TSLA", "reviewed_at": "2026-10-27T03:00:00+00:00", "status": "INTACT", "inputs_hash": "h1"}])
    assert ta.same_review_today("TSLA", "h1", df, date(2026, 10, 27)) is None
    assert ta.same_review_today("TSLA", "h1", df, date(2026, 10, 26)) is not None


def test_same_review_today_ticker_case_and_whitespace_insensitive():
    df = _hash_df([{"ticker": "tsla ", "reviewed_at": "2026-10-27T15:00:00+00:00", "status": "INTACT", "inputs_hash": "h1"}])
    assert ta.same_review_today(" TSLA", "h1", df, _TODAY) is not None


def test_same_review_today_none_empty_or_missing_columns_is_none():
    assert ta.same_review_today("TSLA", "h1", None, _TODAY) is None
    assert ta.same_review_today("TSLA", "h1", pd.DataFrame(), _TODAY) is None
    assert ta.same_review_today("TSLA", "h1", _hash_df([]), _TODAY) is None
    no_hash_col = pd.DataFrame([{"ticker": "TSLA", "reviewed_at": "2026-10-27T15:00:00+00:00"}])
    assert ta.same_review_today("TSLA", "h1", no_hash_col, _TODAY) is None
    no_at_col = pd.DataFrame([{"ticker": "TSLA", "inputs_hash": "h1"}])
    assert ta.same_review_today("TSLA", "h1", no_at_col, _TODAY) is None


def test_same_review_today_unparseable_reviewed_at_is_ignored():
    df = _hash_df([
        {"ticker": "TSLA", "reviewed_at": "garbage", "status": "INTACT", "inputs_hash": "h1"},
        {"ticker": "TSLA", "reviewed_at": None, "status": "INTACT", "inputs_hash": "h1"},
    ])
    assert ta.same_review_today("TSLA", "h1", df, _TODAY) is None


def test_same_review_today_none_or_empty_hash_never_matches():
    df = _hash_df([
        {"ticker": "TSLA", "reviewed_at": "2026-10-27T15:00:00+00:00", "status": "INTACT", "inputs_hash": None},
        {"ticker": "TSLA", "reviewed_at": "2026-10-27T15:00:00+00:00", "status": "INTACT", "inputs_hash": ""},
    ])
    assert ta.same_review_today("TSLA", None, df, _TODAY) is None
    assert ta.same_review_today("TSLA", "", df, _TODAY) is None


def test_same_review_today_missing_status_returns_none_status():
    df = _hash_df([{"ticker": "TSLA", "reviewed_at": "2026-10-27T15:00:00+00:00", "status": None, "inputs_hash": "h1"}])
    assert ta.same_review_today("TSLA", "h1", df, _TODAY) == {
        "reviewed_at": "2026-10-27T15:00:00+00:00", "status": None}


def test_same_review_notice_formats_et_time_and_status():
    # 15:05 UTC == 11:05 AM EDT; 13:09 UTC == 9:09 AM EDT (no leading zero).
    m = {"reviewed_at": "2026-10-27T15:05:00+00:00", "status": "INTACT"}
    assert ta.same_review_notice(m) == (
        "Already reviewed today with the same evidence and thesis (11:05 AM ET, INTACT). "
        "That review still stands; Re-evaluate runs again once the evidence or your thesis changes.")
    m2 = {"reviewed_at": "2026-10-27T13:09:00+00:00", "status": "WEAKENING"}
    assert "(9:09 AM ET, WEAKENING)" in ta.same_review_notice(m2)
    m3 = {"reviewed_at": "2026-10-27T19:30:00+00:00", "status": "INTACT"}
    assert "(3:30 PM ET, INTACT)" in ta.same_review_notice(m3)


def test_same_review_notice_marker_only_says_saved_a_moment_ago():
    msg = ta.same_review_notice(None)
    assert msg.startswith("Already reviewed today with the same evidence and thesis (saved earlier in this session).")
    assert "$" not in msg


def test_same_review_notice_checkpoint_wording_and_unparseable_time():
    m = {"reviewed_at": "2026-10-27T15:05:00+00:00", "status": "INTACT"}
    assert ta.same_review_notice(m, checkpoint=True, report_date="2026-10-22") == (
        "Already saved today as the checkpoint for the 2026-10-22 report "
        "(11:05 AM ET, INTACT). That checkpoint still stands.")
    assert "(saved earlier in this session)" in ta.same_review_notice(
        {"reviewed_at": "garbage", "status": "INTACT"})


def test_same_review_today_status_filter_same_report_different_status_is_none():
    df = _hash_df([{"ticker": "TSLA", "reviewed_at": "2026-10-27T15:00:00+00:00",
                    "status": "INTACT", "inputs_hash": "earnings_2026-10-22"}])
    assert ta.same_review_today("TSLA", "earnings_2026-10-22", df, _TODAY, status="WEAKENING") is None


def test_same_review_today_status_filter_same_status_matches_case_insensitively():
    df = _hash_df([{"ticker": "TSLA", "reviewed_at": "2026-10-27T15:00:00+00:00",
                    "status": "Intact", "inputs_hash": "earnings_2026-10-22"}])
    got = ta.same_review_today("TSLA", "earnings_2026-10-22", df, _TODAY, status=" INTACT ")
    assert got is not None and got["status"] == "Intact"


def test_same_review_today_status_given_but_row_status_none_is_none():
    df = _hash_df([{"ticker": "TSLA", "reviewed_at": "2026-10-27T15:00:00+00:00",
                    "status": None, "inputs_hash": "earnings_2026-10-22"}])
    assert ta.same_review_today("TSLA", "earnings_2026-10-22", df, _TODAY, status="INTACT") is None


def test_same_review_today_status_filter_skips_other_status_row_and_finds_matching_one():
    df = _hash_df([
        {"ticker": "TSLA", "reviewed_at": "2026-10-27T16:00:00+00:00", "status": "BROKEN", "inputs_hash": "h1"},
        {"ticker": "TSLA", "reviewed_at": "2026-10-27T15:00:00+00:00", "status": "INTACT", "inputs_hash": "h1"},
    ])
    got = ta.same_review_today("TSLA", "h1", df, _TODAY, status="INTACT")
    assert got == {"reviewed_at": "2026-10-27T15:00:00+00:00", "status": "INTACT"}


def test_inputs_hash_with_thesis_text_is_deterministic_and_thesis_sensitive():
    ev = {"technical": {"rsi": 55.0}, "fundamentals": {"pe": 20}, "news_headlines": ["a"]}
    h_a1 = ta.inputs_hash({**ev, "user_thesis": "Services growth."})
    h_a2 = ta.inputs_hash({"user_thesis": "Services growth.", **ev})   # key order irrelevant
    h_b = ta.inputs_hash({**ev, "user_thesis": "Services growth, plus buybacks."})
    assert h_a1 == h_a2
    assert h_a1 != h_b
    assert h_a1 != ta.inputs_hash(ev)   # evidence-only (cron) hash never equals the manual one


# ── app.py wiring (no test imports app.py; AST via the shared cache) ─────────

def _app_if_segment(button_key_marker):
    """Source of the `if st.button(...)` statement whose test mentions the marker."""
    import ast
    from pathlib import Path
    from tests._ast_cache import parse_file_cached, source_segment

    path = Path(__file__).resolve().parent.parent / "app.py"
    src = path.read_text(encoding="utf-8-sig")
    hits = []
    for node in ast.walk(parse_file_cached(path)):
        if isinstance(node, ast.If) and isinstance(node.test, ast.Call):
            test_src = source_segment(src, node.test) or ""
            if button_key_marker in test_src:
                hits.append(source_segment(src, node) or "")
    assert len(hits) == 1, f"expected exactly one button block for {button_key_marker!r}, got {len(hits)}"
    return hits[0]


def test_app_reevaluate_guards_before_llm_call_and_sets_session_marker():
    seg = _app_if_segment('key=f"_ai_reeval_{_ticker}"')
    i_guard = seg.index("_ta.same_review_today(")
    i_llm = seg.index("_ta.review_thesis(")
    i_save = seg.index("_ai_db.save_thesis_review(")
    i_marker = seg.index('st.session_state[f"_ai_reeval_last_{_ticker}"] =')
    i_rerun = seg.index("st.rerun()")
    assert i_guard < i_llm < i_save < i_marker < i_rerun
    assert "_ta.same_review_notice(" in seg
    assert '"inputs_hash": _h,' in seg          # hash computed once, reused on save
    assert seg.count("_ta.inputs_hash(") == 1
    # the hash covers the thesis text, so edit-thesis -> Re-evaluate is never refused
    hash_call = seg[seg.index("_ta.inputs_hash("):].split(chr(10), 1)[0]
    assert "user_thesis" in hash_call
    # the session marker is also read by the guard (survives an offline reviews read)
    assert seg.index('st.session_state.get(f"_ai_reeval_last_{_ticker}")') < i_llm


def test_app_earnings_checkpoint_guards_before_save_and_sets_session_marker():
    seg = _app_if_segment('key=f"_ckpt_confirm_{_ticker}"')
    i_guard = seg.index("_ta.same_review_today(")
    i_save = seg.index("_ai_db.save_thesis_review(")
    i_marker = seg.index('st.session_state[f"_ai_earn_ckpt_last_{_ticker}"] =')
    i_rerun = seg.index("st.rerun()")
    assert i_guard < i_save < i_marker < i_rerun
    assert "same_review_notice(" in seg and "checkpoint=True, report_date=_er_rdate" in seg
    assert "status=_ckpt_status" in seg                      # duplicate = hash AND status
    assert "_ckpt_h, _ckpt_status)" in seg                   # marker carries the status
    assert "st.session_state.pop(_earn_ckpt_key, None)" in seg
    assert '"inputs_hash": _ckpt_h,' in seg
    assert seg.index('st.session_state.get(f"_ai_earn_ckpt_last_{_ticker}")') < i_save


def test_same_review_notice_checkpoint_without_report_date_says_latest_report():
    msg = ta.same_review_notice(None, checkpoint=True, report_date="")
    assert msg == ("Already saved today as the checkpoint for the latest report "
                   "(saved earlier in this session). That checkpoint still stands.")

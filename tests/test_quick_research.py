"""Tests for stock_analyzer/quick_research.py: the FACTS under the decision banner of the
Daily Briefing "Research a Stock" feature (Option B C1b,
docs/plans/option-b-research-decides.md). The module states facts only: one Price line
(RSI, the last session's move named by its session, 5 sessions, 1 month, trend), the
Signal line (label and score), Key Context facts and position facts. The decision itself
is `buy_decision.research_view` (tests/test_buy_decision.py). Pure computation, no I/O.
"""
import datetime

import pandas as pd
import pytest

from stock_analyzer import quick_research as qr

pytestmark = pytest.mark.fast


# ─── helpers ─────────────────────────────────────────────────────────────────

# A weekend visit: the last bar is Fri 2026-12-18, "today" is Sun 2026-12-20.
SUNDAY = datetime.date(2026, 12, 20)
FRIDAY_BAR = "2026-12-18"


def _dated(closes, last=FRIDAY_BAR, rsi=None):
    idx = pd.bdate_range(end=last, periods=len(closes))
    df = pd.DataFrame({"Close": closes}, index=idx)
    if rsi is not None:
        df["RSI"] = rsi
    return df


def _price_line(result):
    return next(b for b in result["bullets"] if b.startswith("**Price:**"))


# ─── the Price line: facts only, no tier label, no advice word ───────────────

_ADVICE_PHRASES = (
    "Normal Entry Conditions", "Avoid Chasing", "Wait for Pullback", "Potential Entry",
    "Entry Timing", "may wait", "overbought", "oversold", "pullback", "consolidat",
    "technical setup supports",
)


@pytest.mark.parametrize("rsi,closes", [
    (85.0, [100.0] * 5 + [140.0]),         # an extreme read and a +40% move
    (72.0, [100.0, 101, 102, 103, 104, 108.0]),
    (30.0, [100.0, 99, 98, 97, 96, 95.0]),  # a low read
    (50.0, [100.0, 100, 100, 100, 100, 100.0]),
])
def test_price_line_states_the_numbers_and_no_tier_label(rsi, closes):
    data = _base_data(closes)
    data["df"] = _dated(closes, rsi=rsi)
    result = qr.research_ticker("XYZ", data, today=SUNDAY)
    blob = " ".join(result["bullets"]).lower()
    for phrase in _ADVICE_PHRASES:
        assert phrase.lower() not in blob, phrase
    assert f"RSI {rsi:.0f}" in _price_line(result)
    assert "entry" not in result            # the entry-timing verdict is gone


def test_price_line_shape_and_values():
    closes = [100.0 + i for i in range(30)]
    data = _base_data(closes)
    data["df"] = _dated(closes, rsi=61.0)
    line = _price_line(qr.research_ticker("XYZ", data, today=SUNDAY))
    assert line.startswith("**Price:** RSI 61 · ")
    assert " on Fri · " in line
    assert "over 5 sessions" in line and "over 5 days" not in line
    assert "1-month +" in line and line.endswith("Uptrend")


def test_one_day_move_names_the_session_not_today_on_a_weekend():
    closes = [100.0, 101.0, 102.0, 103.0, 104.0, 105.0]
    data = _base_data(closes)
    data["df"] = _dated(closes)
    weekend = _price_line(qr.research_ticker("XYZ", data, today=SUNDAY))
    assert "today" not in weekend and "+1.0% on Fri" in weekend
    # a weekday visit with today's bar says "today"
    midweek = _price_line(qr.research_ticker("XYZ", data, today=datetime.date(2026, 12, 18)))
    assert "+1.0% today" in midweek


def test_one_day_move_after_a_holiday_names_the_last_session():
    closes = [100.0, 101.0, 102.0, 103.0, 104.0, 105.0]
    data = _base_data(closes)
    data["df"] = _dated(closes, last="2026-12-24")           # Thu, then the Dec 25 holiday
    line = _price_line(qr.research_ticker("XYZ", data, today=datetime.date(2026, 12, 25)))
    assert "today" not in line and "on Thu" in line


def test_a_bar_with_no_date_names_no_session_and_claims_no_move():
    # a RangeIndex carries no date: the pair can't be shown to be one session, so the 1-day move
    # is not read (never "today", never "in the last session" with a made-up number)
    data = _base_data([100, 101, 102])
    data["df"] = pd.DataFrame({"Close": [100, 101, 102]})
    result = qr.research_ticker("XYZ", data, today=SUNDAY)
    line = _price_line(result)
    assert "1-day move not read: XYZ's last two closes aren't consecutive sessions" in line
    assert "today" not in line and "over 5 sessions" not in line
    assert result["move_1d"] is None and result["move_5d"] is None


def test_rsi_is_left_out_when_there_is_none():
    closes = [100.0, 101.0, 102.0]
    data = _base_data(closes)
    data["df"] = _dated(closes)                               # no RSI column
    assert "RSI" not in _price_line(qr.research_ticker("XYZ", data, today=SUNDAY))


def test_a_move_without_the_history_is_left_out_not_shown_as_zero():
    two = _price_line(qr.research_ticker("XYZ", _base_data([100.0, 110.0]), today=SUNDAY))
    assert "+10.0%" in two and "over 5 sessions" not in two and "1-month" not in two
    one = _price_line(qr.research_ticker("XYZ", _base_data([100.0]), today=SUNDAY))
    assert "%" not in one


def test_rsi_is_not_shown_when_the_technical_pillar_is_unmeasured():
    closes = [100.0, 101.0, 102.0]
    data = _base_data(closes)
    data["df"] = _dated(closes, rsi=55.0)
    shown = _price_line(qr.research_ticker("XYZ", data, today=SUNDAY))
    assert "RSI 55" in shown                                    # fires first
    data["t_available"] = False
    data["t_bars"] = 3
    assert "RSI" not in _price_line(qr.research_ticker("XYZ", data, today=SUNDAY))


def test_signal_line_is_label_and_score_only():
    result = qr.research_ticker("XYZ", _base_data([100, 101, 102]), today=SUNDAY)
    sig = result["bullets"][0]
    assert sig == "**Signal: ✅ Buy (72/100)**"
    assert "Solid setup" not in " ".join(result["bullets"])    # the rationale is not repeated


# ─── _position_facts — facts about the name in the book, no advice ───────────

_ADVICE_WORDS = (
    "size down", "skip", "half-size", "≤ 5%", "standard", "defer", "consider",
    "reducing", "monitor", "room to add", "over-concentrate", "adding", "conservative",
    "Under Stress", "squeeze", "avoid", "verify",
)


def _no_advice(text):
    for w in _ADVICE_WORDS:
        assert w.lower() not in text.lower(), w


def test_position_facts_held_states_shares_cost_and_pnl():
    ctx = {"held": True, "held_shares": 10.0, "held_avg_cost": 50.0, "held_pnl_pct": 5.0}
    out = qr._position_facts("XYZ", ctx)
    assert out == "**Your position:** 10 shares @ $50.00 avg (P&L +5.0%)."
    _no_advice(out)


def test_position_facts_held_ignores_the_ratings_signal():
    ctx = {"held": True, "held_shares": 10.0, "held_avg_cost": 50.0, "held_signal": "Sell"}
    out = qr._position_facts("XYZ", ctx)
    assert "Sell" not in out and "Signal" not in out
    _no_advice(out)


def test_position_facts_held_without_shares_or_cost_says_held():
    out = qr._position_facts("XYZ", {"held": True, "held_shares": None, "held_avg_cost": None})
    assert out.startswith("**Your position:** Held")


@pytest.mark.parametrize("weight", [0.0, 10.0, 25.0, 34.9, 35.0, 60.0])
def test_position_facts_not_held_is_sector_weight_and_beta_at_any_weight(weight):
    ctx = {"held": False, "sector_of_ticker": "Tech", "sector_weight_pct": weight,
           "ticker_beta": 2.04, "portfolio_beta": 1.5}
    out = qr._position_facts("XYZ", ctx)
    assert out == f"**Portfolio:** Tech: {weight:.0f}% of book · beta 2.0"
    _no_advice(out)


def test_position_facts_not_held_carries_only_what_the_context_has():
    assert qr._position_facts("XYZ", {"held": False, "ticker_beta": 1.0}) == "**Portfolio:** beta 1.0"
    only_sector = qr._position_facts(
        "XYZ", {"held": False, "sector_of_ticker": "Tech", "sector_weight_pct": None})
    assert only_sector == "**Portfolio:** Tech"
    assert "not available" in qr._position_facts("XYZ", {"held": False})


def test_position_facts_same_sector_sells_are_a_fact_with_no_verb():
    ctx = {"held": False, "sector_of_ticker": "Tech", "sector_weight_pct": 12.0,
           "sector_act_today": [{"ticker": "A"}, {"ticker": "B"}]}
    out = qr._position_facts("XYZ", ctx)
    assert out == "**Portfolio:** Tech: 12% of book · Same sector: 🏠 Act Today sells A, B today."
    _no_advice(out)
    held = qr._position_facts("XYZ", {**ctx, "held": True, "held_shares": 2.0,
                                      "held_avg_cost": 10.0})
    assert held == ("**Your position:** 2 shares @ $10.00 avg. "
                    "Same sector: 🏠 Act Today sells A, B today.")


def test_position_facts_same_sector_excludes_this_ticker():
    ctx = {"held": False, "sector_of_ticker": "Tech", "sector_weight_pct": 12.0,
           "sector_act_today": [{"ticker": "XYZ"}]}
    assert "Same sector" not in qr._position_facts("XYZ", ctx)


def test_position_facts_same_sector_more_than_3_shows_plus_count():
    ctx = {"held": False, "sector_of_ticker": "Tech", "sector_weight_pct": 12.0,
           "sector_act_today": [{"ticker": t} for t in "ABCDE"]}
    assert "A, B, C (+2 more) today" in qr._position_facts("XYZ", ctx)


def test_position_facts_has_no_raw_act_today_line_for_this_ticker():
    # the banner carries the verified call; the raw flag line is gone
    ctx = {"held": True, "held_shares": 10.0, "held_avg_cost": 50.0,
           "act_today_flags": [{"reason": "Stop breached", "action": "Sell"}]}
    out = qr._position_facts("XYZ", ctx)
    assert "Act Today" not in out and "Stop breached" not in out


def test_quick_research_source_carries_no_threshold_import_and_no_advice_phrase():
    import pathlib
    src = pathlib.Path(qr.__file__).read_text(encoding="utf-8")
    assert "stock_analyzer.constants" not in src
    for phrase in ("Normal Entry Conditions", "Avoid Chasing", "Wait for Pullback",
                   "Potential Entry", "may wait", "squeeze potential", "size down",
                   "half-size", "standard position sizing"):
        assert phrase not in src, phrase


# ─── research_ticker — fundamentals-gated bullet 1 + score/signal withheld ───

def _base_data(close_values, rsi=None, fundamentals_available=True, val_available=True):
    # NYSE-ish weekday bars ending Fri 2026-12-18 (IndexDayChangeSiblings: a RangeIndex no
    # longer reads as a one-session move; the undated case has its own test below)
    df = pd.DataFrame({"Close": close_values},
                      index=pd.bdate_range(end=FRIDAY_BAR, periods=len(close_values)))
    if rsi is not None:
        df["RSI"] = rsi
    return {
        "df": df,
        "t_signals": {"MA Trend": "Price above rising 50-day MA — bullish"},
        "rec": {"icon": "✅", "label": "Buy", "rationale": "Solid setup", "color": "#22c55e"},
        "total": 72.0,
        "current_price": close_values[-1],
        "financials": {"analyst_target": None, "short_pct_float": None},
        "revisions": {"net": 0},
        "earnings": None,
        "fundamentals_available": fundamentals_available,
        "val_available": val_available,
        "name": "Test Co",
        "sector": "Technology",
        "headlines": ["h1", "h2", "h3", "h4"],
    }


def test_research_ticker_fundamentals_unavailable_withholds_score_and_signal():
    data = _base_data([100, 101, 102], fundamentals_available=False)
    result = qr.research_ticker("XYZ", data)
    assert result["score"] is None
    assert result["signal"] == "Verdict withheld"
    assert result["signal_color"] == "#dc2626"
    assert "withheld" in result["bullets"][0]


def test_research_ticker_fundamentals_available_shows_real_score():
    data = _base_data([100, 101, 102], fundamentals_available=True)
    result = qr.research_ticker("XYZ", data)
    assert result["score"] == 72.0
    assert result["signal"] == "Buy"


def test_research_ticker_val_unavailable_also_withholds():
    """2026-08-04 audit finding: fundamentals_available alone isn't enough —
    the Valuation pillar can independently fabricate its own neutral 50."""
    data = _base_data([100, 101, 102], fundamentals_available=True, val_available=False)
    result = qr.research_ticker("XYZ", data)
    assert result["score"] is None
    assert result["signal"] == "Verdict withheld"


def test_research_ticker_val_missing_key_defaults_available_true():
    """Bundles built before this fix has no val_available key at all — must
    default to True (available), not silently withhold every legacy bundle."""
    data = _base_data([100, 101, 102])
    del data["val_available"]
    result = qr.research_ticker("XYZ", data)
    assert result["score"] == 72.0


# ─── research_ticker — ETF verdict (bullet 1), etf_scoring Phase 2 fix ───────
# Root-cause bug: bullet 1 only ever checked fundamentals_available, which is
# structurally always False for a fund (no equity fundamentals fields exist),
# so an ETF was ALWAYS withheld even when etf_scoring had a real, decidable
# verdict for it. etf_ok is now checked as a second chance before withholding.

def _etf_data(close_values, etf_available=True, etf_aum_thin=False):
    data = _base_data(close_values, fundamentals_available=False, val_available=False)
    data["asset_type"] = "etf"
    data["etf_available"] = etf_available
    data["etf_aum_thin"] = etf_aum_thin
    if etf_available:
        data["etf_total"] = 86.0
        data["etf_rec"] = {
            "icon": "✅", "label": "Buy", "color": "#22c55e",
            "rationale": "Favorable technical trend and a reasonable expense ratio.",
        }
    return data


def test_research_ticker_etf_available_shows_real_etf_verdict_not_withheld():
    data = _etf_data([100, 101, 102], etf_available=True)
    result = qr.research_ticker("SPY", data)
    assert result["signal"] == "Buy"
    assert result["score"] == 86.0
    assert "withheld" not in result["bullets"][0]
    assert result["bullets"][0] == "**Signal: ✅ Buy (86/100)**"
    assert "Favorable technical trend" not in result["bullets"][0]   # no rationale line


def test_research_ticker_etf_unavailable_still_withholds():
    # etf_available=False (e.g. expense ratio unknown) — must still withhold,
    # since only technicals would otherwise drive a verdict.
    data = _etf_data([100, 101, 102], etf_available=False)
    result = qr.research_ticker("SPY", data)
    assert result["score"] is None
    assert result["signal"] == "Verdict withheld"
    assert "withheld" in result["bullets"][0]


def test_research_ticker_stock_bundle_unaffected_by_etf_branch():
    # A stock bundle has no asset_type/etf_* keys at all — byte-identical
    # withheld behavior to before this fix.
    data = _base_data([100, 101, 102], fundamentals_available=False)
    result = qr.research_ticker("XYZ", data)
    assert result["score"] is None
    assert result["signal"] == "Verdict withheld"
    assert "withheld" in result["bullets"][0]


def test_research_ticker_etf_real_verdict_and_aum_thin_caption_both_fire():
    # Phase 4's AUM-thin clause (Key Context) must still fire alongside a NOW-real
    # ETF verdict (bullet 1) — this combination was never actually reachable
    # before this fix, since bullet 1 was always withheld for any ETF.
    data = _etf_data([100, 101, 102], etf_available=True, etf_aum_thin=True)
    result = qr.research_ticker("SPY", data)
    assert "withheld" not in result["bullets"][0]
    assert result["signal"] == "Buy"
    assert "Small fund by assets under management" in result["bullets"][2]
    assert "verify" not in result["bullets"][2].lower()


# ─── research_ticker — momentum move calc len(close) guards ─────────────────

def test_research_ticker_exactly_2_rows_gives_move1d_but_not_move5d():
    data = _base_data([100.0, 110.0])
    result = qr.research_ticker("XYZ", data)
    assert result["move_1d"] == pytest.approx(10.0)
    assert result["move_5d"] is None                 # not measured, never a made-up 0.0


def test_research_ticker_1_row_gives_no_move1d():
    data = _base_data([100.0])
    result = qr.research_ticker("XYZ", data)
    assert result["move_1d"] is None                 # not measured, never a made-up 0.0


def test_research_ticker_6_rows_gives_real_move5d_not_move1m():
    closes = [100.0, 101, 102, 103, 104, 110.0]
    data = _base_data(closes)
    result = qr.research_ticker("XYZ", data)
    assert result["move_5d"] == pytest.approx(10.0)
    assert result["move_1m"] is None


def test_research_ticker_22_rows_gives_real_move1m():
    closes = [100.0 + i for i in range(22)]
    data = _base_data(closes)
    result = qr.research_ticker("XYZ", data)
    assert result["move_1m"] == pytest.approx(21.0)


# ─── research_ticker — trend_short bucket mapping ────────────────────────────

def test_research_ticker_trend_strong_uptrend():
    data = _base_data([100, 101, 102])
    data["t_signals"] = {"MA Trend": "Strong Uptrend — accelerating"}
    result = qr.research_ticker("XYZ", data)
    assert result["trend"] == "Strong Uptrend"


def test_research_ticker_trend_uptrend_bullish():
    data = _base_data([100, 101, 102])
    data["t_signals"] = {"MA Trend": "bullish crossover"}
    result = qr.research_ticker("XYZ", data)
    assert result["trend"] == "Uptrend"


def test_research_ticker_trend_downtrend_below():
    data = _base_data([100, 101, 102])
    data["t_signals"] = {"MA Trend": "Price below falling MA"}
    result = qr.research_ticker("XYZ", data)
    assert result["trend"] == "Downtrend"


def test_research_ticker_trend_mixed_fallback():
    data = _base_data([100, 101, 102])
    data["t_signals"] = {"MA Trend": "Choppy sideways action"}
    result = qr.research_ticker("XYZ", data)
    assert result["trend"] == "Mixed"


# ─── research_ticker — key-context bullet (Key Context) optional clauses ───────

def test_research_ticker_key_context_no_signals_fallback():
    data = _base_data([100, 101, 102])
    result = qr.research_ticker("XYZ", data)
    assert "No additional signals" in result["bullets"][2]


def test_research_ticker_key_context_earnings_imminent_clause():
    data = _base_data([100, 101, 102])
    data["earnings"] = "2026-08-01"
    result = qr.research_ticker("XYZ", data)
    assert "Earnings 2026-08-01" in result["bullets"][2]
    assert "avoid" not in result["bullets"][2].lower()


def test_research_ticker_key_context_upgrades_net_2_clause():
    data = _base_data([100, 101, 102])
    data["revisions"] = {"net": 2, "upgrades_90d": 3, "downgrades_90d": 1}
    result = qr.research_ticker("XYZ", data)
    assert "upgrades" in result["bullets"][2]


def test_research_ticker_key_context_downgrades_net_neg2_clause():
    data = _base_data([100, 101, 102])
    data["revisions"] = {"net": -2, "upgrades_90d": 0, "downgrades_90d": 2}
    result = qr.research_ticker("XYZ", data)
    assert "downgrades" in result["bullets"][2]


def test_research_ticker_key_context_upside_pct_clause():
    data = _base_data([100.0, 100.0, 100.0])
    data["financials"] = {"analyst_target": None, "short_pct_float": None}
    data["val_pt_choice"] = {"target": 120.0, "source": "provider"}
    data["upside_tag"] = "Yahoo Finance mean, 31 analysts"
    result = qr.research_ticker("XYZ", data)
    # A8 C2-3: the Analyst target bullet is gone (the 📄 Full report carries the figures); the
    # data keys stay.
    assert "target" not in result["bullets"][2].lower()
    assert "Yahoo Finance mean, 31 analysts" not in result["bullets"][2]
    assert result["upside_pct"] == pytest.approx(20.0)
    assert result["analyst_target"] == pytest.approx(120.0)


def test_research_ticker_ignores_raw_financials_analyst_target():
    # Item C / D-6: a target the chooser did not pick must not reappear here.
    data = _base_data([100.0, 100.0, 100.0])
    data["financials"] = {"analyst_target": 120.0, "short_pct_float": None}
    result = qr.research_ticker("XYZ", data)
    assert result["upside_pct"] is None
    assert result["analyst_target"] is None
    assert "Analyst target" not in result["bullets"][2]
    data["val_pt_choice"] = {"target": None}
    result = qr.research_ticker("XYZ", data)
    assert result["upside_pct"] is None and result["analyst_target"] is None


def test_research_ticker_key_context_short_interest_clause_above_15():
    data = _base_data([100, 101, 102])
    data["financials"] = {"analyst_target": None, "short_pct_float": 20.0}
    result = qr.research_ticker("XYZ", data)
    assert "Short interest 20% of float" in result["bullets"][2]
    assert "squeeze" not in result["bullets"][2]


def test_research_ticker_key_context_short_interest_at_15_not_included():
    data = _base_data([100, 101, 102])
    data["financials"] = {"analyst_target": None, "short_pct_float": 15.0}
    result = qr.research_ticker("XYZ", data)
    assert "Short interest" not in result["bullets"][2]


def test_research_ticker_key_context_etf_aum_thin_clause():
    data = _base_data([100, 101, 102])
    data["asset_type"] = "etf"
    data["etf_aum_thin"] = True
    result = qr.research_ticker("XYZ", data)
    assert "Small fund by assets under management" in result["bullets"][2]


def test_research_ticker_key_context_etf_aum_not_thin_omits_clause():
    data = _base_data([100, 101, 102])
    data["asset_type"] = "etf"
    data["etf_aum_thin"] = False
    result = qr.research_ticker("XYZ", data)
    assert "Small fund by assets under management" not in result["bullets"][2]


def test_research_ticker_key_context_stock_never_shows_aum_thin_clause():
    # A stock bundle has no "asset_type"/"etf_aum_thin" keys at all (Phase 1/2
    # only populate them for an ETF); confirm the absence of both keys can
    # never accidentally satisfy the ETF-only clause.
    data = _base_data([100, 101, 102])
    result = qr.research_ticker("XYZ", data)
    assert "Small fund by assets under management" not in result["bullets"][2]


# ─── research_ticker — portfolio_ctx None vs {} vs dict ──────────────────────

def test_research_ticker_portfolio_ctx_none_omits_the_position_bullet():
    data = _base_data([100, 101, 102])
    result = qr.research_ticker("XYZ", data, portfolio_ctx=None)
    assert len(result["bullets"]) == 3


def test_research_ticker_portfolio_ctx_empty_dict_adds_the_position_bullet():
    data = _base_data([100, 101, 102])
    result = qr.research_ticker("XYZ", data, portfolio_ctx={})
    assert len(result["bullets"]) == 4


# ─── research_ticker — headlines truncated to 3 ──────────────────────────────

def test_research_ticker_headlines_truncated_to_3():
    data = _base_data([100, 101, 102])
    result = qr.research_ticker("XYZ", data)
    assert len(result["headlines"]) == 3


# ─── IndexDayChangeSiblings: the Price line states a ONE-session move or says it isn't read ──

def _hole_df(closes_n=30, drop=("2026-12-22",), last="2026-12-23"):
    idx = pd.bdate_range(end=last, periods=closes_n + len(drop))
    idx = idx[~idx.isin([pd.Timestamp(d) for d in drop])]
    return pd.DataFrame({"Close": [100.0 + i for i in range(len(idx))]}, index=idx)


def test_a_session_gap_says_the_1_day_move_is_not_read_and_names_the_day():
    data = _base_data([100.0] * 3)
    data["df"] = _hole_df()
    result = qr.research_ticker("OKTA", data, today=datetime.date(2026, 12, 23))
    line = _price_line(result)
    assert "1-day move not read: Yahoo has no OKTA close for Tue Dec 22" in line
    assert "% today" not in line and result["move_1d"] is None
    assert "over 6 sessions" in line and "1-month +" in line         # the other facts stay


def test_two_missing_sessions_are_both_named():
    data = _base_data([100.0] * 3)
    data["df"] = _hole_df(drop=("2026-12-21", "2026-12-22"))
    line = _price_line(qr.research_ticker("OKTA", data, today=datetime.date(2026, 12, 23)))
    assert "Yahoo has no OKTA close for Mon Dec 21 or Tue Dec 22" in line


def test_a_nan_last_row_is_not_a_bar():
    data = _base_data([100.0] * 3)
    df = _dated([100.0, 101.0, 102.0, float("nan")], last="2026-12-23")
    data["df"] = df
    line = _price_line(qr.research_ticker("XYZ", data, today=datetime.date(2026, 12, 23)))
    assert "nan" not in line.lower()
    # the valid bars are Mon 12-21 .. Tue 12-22 -> Wed 12-23 is a NaN row: 12-22 is the last bar
    assert "on Tue" in line and "% today" not in line


def test_a_foreign_symbol_keeps_the_two_bar_read():
    # a Korean name trades on the NYSE holiday 12-25: no NYSE adjacency claim, no false gap
    data = _base_data([100.0] * 3)
    data["df"] = pd.DataFrame({"Close": [100.0, 103.0]},
                              index=pd.DatetimeIndex(["2026-12-24", "2026-12-25"]))
    line = _price_line(qr.research_ticker("000660.KS", data, today=datetime.date(2026, 12, 25)))
    assert "+3.0%" in line and "not read" not in line


def test_a_clean_five_session_move_still_says_five():
    closes = [100.0 + i for i in range(10)]
    data = _base_data(closes)
    result = qr.research_ticker("XYZ", data, today=SUNDAY)
    assert "over 5 sessions" in _price_line(result)
    assert result["move_5d"] == pytest.approx((closes[-1] / closes[-6] - 1) * 100)

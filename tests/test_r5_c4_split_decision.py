"""R5 C4 (SplitDetectorTwoPaths): one journal-aware split decision.

docs/plans/r5-held-stops-splits.md, Lane B, C4. The detector used to be journal-blind:
it multiplied every Yahoo split in the lookback window whether or not the owner had
already applied it, so after "Apply Adjustment" any later fall of about 35-69% from the
new cost passed both distortion checks again. These tests pin:

  * `recorded_through` (the ET date of the latest journal SPLIT row): only Yahoo splits
    dated strictly AFTER it count; an unreadable journal keeps the journal-blind rule;
  * the 08:00 email and the picks Brief read ONE `split_flagged` built in
    `headless_alert_engine._build_context` from the RAW holdings (a sub-1-share holding
    is checked, which port_df's int-truncated Shares used to skip);
  * `forward_sim.simulate(split_flagged=...)` withholds deterioration tiers but keeps the
    stop replay, and says so in a `split_withheld` bucket;
  * Home's Dismiss stays session-only and says so (owner Q1, 2026-12-09).
"""
import datetime as dt
from datetime import date
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from stock_analyzer import forward_sim
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import split_detector as sd
from stock_analyzer.constants import DETERIORATION_TREND_MA

TODAY = date(2026, 12, 9)
EX = date(2026, 11, 10)                      # a 2:1 split's ex-date in these tests


def _splits(*pairs):
    """A Yahoo-shaped split Series: tz-aware (New York) midnight index."""
    idx = pd.DatetimeIndex([p[0] for p in pairs], tz="America/New_York")
    return pd.Series([float(p[1]) for p in pairs], index=idx)


def _journal(*rows):
    """rows = (ticker, action, traded_at)."""
    return pd.DataFrame(
        [{"ticker": t, "action": a, "traded_at": ts} for t, a, ts in rows],
        columns=["ticker", "action", "traded_at"],
    )


# After Apply on a 2:1 split the cost basis is $50 (post-split); a later 40% fall puts the
# price at $30. The journal-blind rule reads that as "unaccounted 2:1 split" again.
POST_APPLY = dict(ticker="AAA", stored_shares=40.0, stored_avg_cost=50.0, current_price=30.0)


# ── detect_split_adjustment: recorded_through ────────────────────────────────

def test_a_split_row_on_the_ex_date_counts_as_accounted():
    s = _splits(("2026-11-10", 2.0))
    assert sd.detect_split_adjustment(
        POST_APPLY["ticker"], POST_APPLY["stored_shares"], POST_APPLY["stored_avg_cost"],
        POST_APPLY["current_price"], splits=s, recorded_through=EX) is None


def test_a_split_row_the_day_before_the_ex_date_does_not_count():
    s = _splits(("2026-11-10", 2.0))
    adj = sd.detect_split_adjustment(
        "AAA", 40.0, 50.0, 30.0, splits=s, recorded_through=date(2026, 11, 9))
    assert adj is not None and adj["split_ratio"] == 2.0


def test_no_recorded_through_is_the_journal_blind_rule():
    s = _splits(("2026-11-10", 2.0))
    assert sd.detect_split_adjustment("AAA", 40.0, 50.0, 30.0, splits=s) is not None


def test_only_splits_after_the_recorded_date_count_and_set_the_ratio():
    # A 2:1 already applied (row on 11-10) and a NEW 3:1 on 12-01: the ratio is 3, not 6.
    s = _splits(("2026-11-10", 2.0), ("2026-12-01", 3.0))
    adj = sd.detect_split_adjustment(
        "AAA", 40.0, 50.0, 20.0, splits=s, recorded_through=EX)
    assert adj is not None
    assert adj["split_ratio"] == 3.0
    assert adj["split_date"] == date(2026, 12, 1)


def test_a_naive_split_index_is_dated_by_its_own_day():
    idx = pd.DatetimeIndex(["2026-11-10"])
    s = pd.Series([2.0], index=idx)
    assert sd.detect_split_adjustment(
        "AAA", 40.0, 50.0, 30.0, splits=s, recorded_through=EX) is None
    assert sd.detect_split_adjustment(
        "AAA", 40.0, 50.0, 30.0, splits=s, recorded_through=date(2026, 11, 9)) is not None


def test_injected_splits_skip_the_fetch(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("fetch_splits must not run when splits are injected")
    monkeypatch.setattr(sd, "fetch_splits", boom)
    assert sd.detect_split_adjustment(
        "AAA", 40.0, 50.0, 30.0, splits=_splits(("2026-11-10", 2.0))) is not None


# ── recorded_through_by_ticker: UTC row -> ET date ───────────────────────────

def test_split_row_at_0100_utc_next_day_is_the_prior_et_date():
    # 01:00 UTC on 11-11 is 20:00 EST on 11-10: the SPLIT row is dated 11-10.
    j = _journal(("AAA", "SPLIT", "2026-11-11T01:00:00+00:00"))
    assert sd.recorded_through_by_ticker(j) == {"AAA": date(2026, 11, 10)}
    # ... so a split with ex-date 11-10 is accounted for.
    assert sd.detect_split_adjustment(
        "AAA", 40.0, 50.0, 30.0, splits=_splits(("2026-11-10", 2.0)),
        recorded_through=sd.recorded_through_by_ticker(j)["AAA"]) is None


def test_split_row_conversion_follows_dst():
    # 03:30 UTC on 07-02 is 23:30 EDT on 07-01 (UTC-4), not 22:30 EST.
    j = _journal(("AAA", "SPLIT", "2026-07-02T03:30:00+00:00"))
    assert sd.recorded_through_by_ticker(j)["AAA"] == date(2026, 7, 1)
    # Standard time: 04:30 UTC on 12-02 is 23:30 EST on 12-01.
    j2 = _journal(("AAA", "SPLIT", "2026-12-02T04:30:00+00:00"))
    assert sd.recorded_through_by_ticker(j2)["AAA"] == date(2026, 12, 1)


def test_latest_split_row_per_ticker_wins_and_other_actions_are_ignored():
    j = _journal(
        ("AAA", "SPLIT", "2026-03-02T15:00:00+00:00"),
        ("AAA", "SPLIT", "2026-11-10T15:00:00+00:00"),
        ("AAA", "BUY", "2026-12-01T15:00:00+00:00"),
        ("BBB", "SELL", "2026-12-01T15:00:00+00:00"),
    )
    assert sd.recorded_through_by_ticker(j) == {"AAA": date(2026, 11, 10)}


def test_case_and_spacing_of_the_action_and_ticker_do_not_matter():
    j = _journal((" aaa ", " split ", "2026-11-10T15:00:00+00:00"))
    assert sd.recorded_through_by_ticker(j) == {"AAA": date(2026, 11, 10)}


def test_unreadable_journal_is_none_not_an_empty_dict():
    assert sd.recorded_through_by_ticker(None) is None
    assert sd.recorded_through_by_ticker("not a frame") is None


def test_a_readable_journal_with_no_split_rows_is_an_empty_dict():
    assert sd.recorded_through_by_ticker(pd.DataFrame(columns=["ticker", "action", "traded_at"])) == {}
    assert sd.recorded_through_by_ticker(_journal(("AAA", "BUY", "2026-11-10T15:00:00+00:00"))) == {}


def test_a_split_row_with_an_unparseable_date_gives_no_entry():
    # Nothing to date it by: that name keeps the journal-blind rule (withholds more).
    j = _journal(("AAA", "SPLIT", "garbage"), ("AAA", "SPLIT", None))
    assert sd.recorded_through_by_ticker(j) == {}


def test_a_decorated_split_action_counts_like_daily_pnl_does():
    # "SPLIT 4:1" (a decorated action) is still a SPLIT row.
    j = _journal(("AAA", "SPLIT 4:1", "2026-11-10T15:00:00+00:00"),
                 ("BBB", "split", "2026-11-12T15:00:00+00:00"))
    assert sd.recorded_through_by_ticker(j) == {"AAA": date(2026, 11, 10),
                                                "BBB": date(2026, 11, 12)}


def test_a_frame_missing_the_needed_columns_is_unreadable():
    assert sd.recorded_through_by_ticker(pd.DataFrame({"x": [1]})) is None


# ── detect_portfolio_splits: the Home path ───────────────────────────────────

def _holdings(shares=40.0, avg=50.0):
    return pd.DataFrame({"Ticker": ["AAA"], "Shares": [shares], "Avg Cost ($)": [avg]})


def test_a_post_apply_40pct_fall_gives_no_flag(monkeypatch):
    monkeypatch.setattr(sd, "fetch_splits", lambda *a, **k: _splits(("2026-11-10", 2.0)))
    j = _journal(("AAA", "SPLIT", "2026-11-10T16:00:00+00:00"))
    prices = {"AAA": {"price": 30.0}}
    assert sd.detect_portfolio_splits(_holdings(), prices, trades_df=j) == []


def test_an_unreadable_journal_keeps_the_old_rule(monkeypatch):
    monkeypatch.setattr(sd, "fetch_splits", lambda *a, **k: _splits(("2026-11-10", 2.0)))
    prices = {"AAA": {"price": 30.0}}
    out = sd.detect_portfolio_splits(_holdings(), prices, trades_df=None)
    assert [a["ticker"] for a in out] == ["AAA"]
    # ... and the default (no journal passed) is the same blind rule.
    assert len(sd.detect_portfolio_splits(_holdings(), prices)) == 1


def test_an_unapplied_split_is_still_flagged_with_a_readable_journal(monkeypatch):
    monkeypatch.setattr(sd, "fetch_splits", lambda *a, **k: _splits(("2026-11-10", 2.0)))
    j = _journal(("BBB", "SPLIT", "2026-11-10T16:00:00+00:00"))     # another name's row
    out = sd.detect_portfolio_splits(
        _holdings(shares=20.0, avg=100.0), {"AAA": {"price": 50.0}}, trades_df=j)
    assert [a["ticker"] for a in out] == ["AAA"]


def test_detect_portfolio_splits_passes_the_per_ticker_date_down(monkeypatch):
    seen = {}

    def _spy(ticker, shares, avg, price, *a, **k):
        seen[ticker] = k.get("recorded_through")
        return None
    monkeypatch.setattr(sd, "detect_split_adjustment", _spy)
    j = _journal(("AAA", "SPLIT", "2026-11-10T16:00:00+00:00"))
    h = pd.DataFrame({"Ticker": ["AAA", "BBB"], "Shares": [1.0, 1.0], "Avg Cost ($)": [10.0, 10.0]})
    sd.detect_portfolio_splits(h, {"AAA": {"price": 5.0}, "BBB": {"price": 5.0}}, trades_df=j)
    assert seen == {"AAA": date(2026, 11, 10), "BBB": None}


def test_a_sub_one_share_holding_is_checked_by_the_detector(monkeypatch):
    monkeypatch.setattr(sd, "fetch_splits", lambda *a, **k: _splits(("2026-11-10", 2.0)))
    out = sd.detect_portfolio_splits(
        _holdings(shares=0.4, avg=100.0), {"AAA": {"price": 50.0}}, trades_df=None)
    assert [a["ticker"] for a in out] == ["AAA"]


# ── Dismiss: pending flags and the visible line ──────────────────────────────

def _flag(t, d="2026-11-10"):
    return {"ticker": t, "split_date": date.fromisoformat(d)}


def test_pending_flags_drops_dismissed_keys_only():
    flags = [_flag("AAA"), _flag("BBB")]
    assert [f["ticker"] for f in sd.pending_flags(flags, {"AAA_2026-11-10"})] == ["BBB"]
    assert [f["ticker"] for f in sd.pending_flags(flags, None)] == ["AAA", "BBB"]
    assert sd.pending_flags(None, {"x"}) == []


def test_dismissed_flags_is_the_complement():
    flags = [_flag("AAA"), _flag("BBB")]
    assert [f["ticker"] for f in sd.dismissed_flags(flags, {"AAA_2026-11-10"})] == ["AAA"]
    assert sd.dismissed_flags(flags, set()) == []


def test_dismissed_notice_text_is_the_owner_approved_line():
    assert sd.dismissed_notice([_flag("AAA")]) == (
        "Dismissed here for this session only; the 08:00 email still withholds AAA's "
        "Watch / Trim / Exit calls until the split is applied (a stop breach is still emailed).")
    assert sd.dismissed_notice([_flag("AAA"), _flag("BBB")]) == (
        "Dismissed here for this session only; the 08:00 email still withholds the "
        "Watch / Trim / Exit calls for AAA, BBB until the split is applied "
        "(a stop breach is still emailed).")


def test_dismissed_notice_is_empty_when_nothing_was_dismissed():
    assert sd.dismissed_notice([]) == ""
    assert sd.dismissed_notice(None) == ""


def test_flagged_tickers_upper_cases_and_skips_blanks():
    assert sd.flagged_tickers([_flag("aaa"), {"ticker": ""}, {"x": 1}, "junk"]) == {"AAA"}
    assert sd.flagged_tickers(None) == set()


# ── headless: one split_flagged in _build_context ────────────────────────────

def _build_ctx(holdings, port_rows, trades, detect):
    """Run the real `_build_context` with only its I/O mocked and the detector spied."""
    with patch.object(hae.db, "has_db", return_value=True), \
         patch.object(hae.db, "load_holdings_or_none", return_value=holdings), \
         patch.object(hae.db, "load_trades_or_none", return_value=trades), \
         patch.object(hae.db, "load_manual_stops_or_none", return_value={}), \
         patch.object(hae.db, "load_held_stop_floors_or_none", return_value={}), \
         patch.object(hae.db, "load_held_stop_carry_or_none", return_value={}), \
         patch.object(hae, "fetch_risk_free_rate", return_value=0.045), \
         patch.object(hae, "fetch_spy", return_value=pd.DataFrame({"Close": [1.0, 2.0]})), \
         patch.object(hae, "_vix_read", return_value=(16.0, None)), \
         patch.object(hae, "load_bundle", return_value={"financials": {}}), \
         patch.object(hae, "_build_open_lots", return_value=[]), \
         patch.object(hae.exit_advisor, "material_add_window_days", return_value=None), \
         patch.object(hae._held_stop_wiring, "build_held_stops", return_value={}), \
         patch.object(hae, "build_portfolio_df", return_value=pd.DataFrame(port_rows)), \
         patch.object(hae, "compute_portfolio_risk_metrics", return_value={"beta": 1.1}), \
         patch.object(hae, "run_scenario", return_value={"port_impact_pct": -5.0}), \
         patch.object(hae, "assess_fragility", return_value={"severity": "elevated"}), \
         patch.object(hae.split_detector, "detect_split_adjustment", side_effect=detect):
        return hae._build_context(TODAY)


def test_build_context_checks_the_raw_sub_one_share_holding():
    calls = []

    def _detect(ticker, shares, avg, price, *a, **k):
        calls.append((ticker, shares, avg, price, k.get("recorded_through")))
        return {"split_ratio": 2.0}
    holdings = pd.DataFrame({"Ticker": ["AAA"], "Shares": [0.4], "Avg Cost ($)": [100.0]})
    # port_df's Shares is int()-truncated to 0 by build_portfolio_df.
    port = [{"Ticker": "AAA", "Shares": 0, "Avg Cost": 100.0, "Price": 50.0, "Weight (%)": 10.0}]
    ctx = _build_ctx(holdings, port, pd.DataFrame({"ticker": ["AAA"]}), _detect)
    assert ctx["split_flagged"] == {"AAA"}
    assert calls == [("AAA", 0.4, 100.0, 50.0, None)]


def test_build_context_hands_the_journal_date_to_the_detector():
    calls = []

    def _detect(ticker, shares, avg, price, *a, **k):
        calls.append((ticker, k.get("recorded_through")))
        return None
    holdings = pd.DataFrame({"Ticker": ["AAA"], "Shares": [40.0], "Avg Cost ($)": [50.0]})
    port = [{"Ticker": "AAA", "Shares": 40, "Avg Cost": 50.0, "Price": 30.0, "Weight (%)": 10.0}]
    j = _journal(("AAA", "SPLIT", "2026-11-11T01:00:00+00:00"))
    ctx = _build_ctx(holdings, port, j, _detect)
    assert ctx["split_flagged"] == set()
    assert calls == [("AAA", date(2026, 11, 10))]


def test_build_context_unreadable_journal_keeps_the_blind_rule():
    calls = []

    def _detect(ticker, shares, avg, price, *a, **k):
        calls.append(k.get("recorded_through"))
        return None
    holdings = pd.DataFrame({"Ticker": ["AAA"], "Shares": [40.0], "Avg Cost ($)": [50.0]})
    port = [{"Ticker": "AAA", "Shares": 40, "Avg Cost": 50.0, "Price": 30.0, "Weight (%)": 10.0}]
    _build_ctx(holdings, port, None, _detect)
    assert calls == [None]


def test_build_context_a_failing_check_is_an_error_not_a_raise():
    holdings = pd.DataFrame({"Ticker": ["AAA"], "Shares": [40.0], "Avg Cost ($)": [50.0]})
    port = [{"Ticker": "AAA", "Shares": 40, "Avg Cost": 50.0, "Price": 30.0, "Weight (%)": 10.0}]
    ctx = _build_ctx(holdings, port, pd.DataFrame({"ticker": ["AAA"]}),
                     RuntimeError("yfinance boom"))
    assert ctx["ok"] is True
    assert ctx["split_flagged"] == set()
    assert any("split check failed for AAA" in e for e in ctx["errors"])


def test_build_context_a_raising_split_check_is_none_not_an_empty_set():
    holdings = pd.DataFrame({"Ticker": ["AAA"], "Shares": [40.0], "Avg Cost ($)": [50.0]})
    port = [{"Ticker": "AAA", "Shares": 40, "Avg Cost": 50.0, "Price": 30.0, "Weight (%)": 10.0}]
    with patch.object(hae, "_split_rows_raw", side_effect=RuntimeError("rows boom")):
        ctx = _build_ctx(holdings, port, pd.DataFrame({"ticker": ["AAA"]}), lambda *a, **k: None)
    assert ctx["ok"] is True
    assert ctx["split_flagged"] is None          # "couldn't check", never "checked, none"
    assert any("split check failed: rows boom" in e for e in ctx["errors"])


# ── headless: both consumers read the ctx set ────────────────────────────────

def _port_row(**kw):
    row = {"Ticker": "AAA", "Gap to Stop (%)": None, "Shares": 40.0, "Avg Cost": 100.0,
           "Price": 10.0, "Weight (%)": 10.0, "P&L (%)": -90.0, "Stop": None,
           "Stop Type": "Trailing", "Score": 60.0}
    row.update(kw)
    return row


def test_protective_alerts_read_the_ctx_set_and_do_not_detect_again():
    ctx = {"ok": True, "errors": [], "port_df": pd.DataFrame([_port_row()]),
           "held_data": {}, "fragility": None, "spy_6mo": None, "spy_1y": None, "vix": None,
           "split_flagged": {"AAA"}}
    boom = MagicMock(side_effect=AssertionError("must not re-detect"))
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.headless_alert_engine.split_detector.detect_split_adjustment", boom), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", return_value=[]):
        result = hae.compute_protective_alerts(TODAY)
    assert result["split_withheld"] == ["AAA"]
    assert not boom.called


def test_protective_alerts_with_an_empty_ctx_set_withhold_nothing():
    ctx = {"ok": True, "errors": [], "port_df": pd.DataFrame([_port_row()]),
           "held_data": {}, "fragility": None, "spy_6mo": None, "spy_1y": None, "vix": None,
           "split_flagged": set()}
    boom = MagicMock(side_effect=AssertionError("must not re-detect"))
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.headless_alert_engine.split_detector.detect_split_adjustment", boom), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", return_value=[]):
        result = hae.compute_protective_alerts(TODAY)
    assert result["split_withheld"] == []


def test_protective_alerts_with_a_none_ctx_set_use_the_blind_fallback():
    # A ctx split_flagged of None (the check raised) is treated as a missing key: the
    # journal-blind recompute from port_df, so the name the blind rule flags is withheld.
    ctx = {"ok": True, "errors": [], "port_df": pd.DataFrame([_port_row()]),
           "held_data": {}, "fragility": None, "spy_6mo": None, "spy_1y": None, "vix": None,
           "split_flagged": None}
    seen = []

    def _detect(ticker, shares, avg, price, *a, **k):
        seen.append((ticker, k.get("recorded_through")))
        return {"split_ratio": 10.0}
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.headless_alert_engine.split_detector.detect_split_adjustment",
               side_effect=_detect), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", return_value=[]):
        result = hae.compute_protective_alerts(TODAY)
    assert result["split_withheld"] == ["AAA"]
    assert seen == [("AAA", None)]


def _picks_brief_kwargs(ctx):
    mock_bdb = MagicMock(return_value={"grow_today": {
        "tone": "bull", "new_picks": [], "sp500_pct": 0.5,
        "sector_blocked_picks": [], "macro_blocked_picks": [],
        "composite_skipped": [], "composite_unavailable": []}})
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.data.fetch_market_indices",
               return_value=[{"short": "S&P 500", "change_pct": 0.5},
                             {"short": "NASDAQ", "change_pct": 0.5}]), \
         patch("stock_analyzer.headless_alert_engine.load_bundle", return_value={}), \
         patch("stock_analyzer.data.curate_news_items", return_value=[]), \
         patch("stock_analyzer.macro_calendar.build_macro_calendar", return_value=[]), \
         patch("stock_analyzer.headless_alert_engine.build_daily_briefing", mock_bdb):
        hae.compute_morning_picks(TODAY, scanner_results=pd.DataFrame({"Ticker": ["NVDA"]}))
    return mock_bdb.call_args.kwargs


def _picks_ctx(**extra):
    ctx = {"ok": True, "errors": [],
           "port_df": pd.DataFrame({"Ticker": ["AAPL"], "Market Value": [1000.0]}),
           "held_data": {"AAPL": {}}, "fragility": None, "spy_6mo": None, "spy_1y": None,
           "vix": None, "holdings_df": pd.DataFrame({"Ticker": ["AAPL"]})}
    ctx.update(extra)
    return ctx


def test_the_picks_brief_receives_the_split_set():
    kw = _picks_brief_kwargs(_picks_ctx(split_flagged={"AAPL"}))
    assert kw["split_flagged"] == {"AAPL"}


def test_the_picks_brief_gets_none_when_the_ctx_has_no_set():
    kw = _picks_brief_kwargs(_picks_ctx())
    assert kw["split_flagged"] is None


def test_the_picks_brief_gets_none_when_the_ctx_check_failed():
    kw = _picks_brief_kwargs(_picks_ctx(split_flagged=None))
    assert kw["split_flagged"] is None


# ── forward_sim: withhold tiers, keep the stop replay ────────────────────────

_MA = f"SMA_{DETERIORATION_TREND_MA}"


def _frame(closes):
    close = pd.Series([float(c) for c in closes])
    return pd.DataFrame({"Close": close, _MA: close.rolling(DETERIORATION_TREND_MA).mean()})


def _sim_book():
    tail = [100.0 - 12.0 * (i + 1) / 20.0 for i in range(20)]
    df = _frame([100.0] * 60 + tail)
    row = {"Ticker": "AAA", "Sector": "Semiconductors", "Shares": 10.0, "Avg Cost": 50.0,
           "Price": 88.0, "Market Value": 880.0, "P&L ($)": 380.0, "P&L (%)": 76.0,
           "Weight (%)": 100.0, "Stop": 80.0}
    held = {"AAA": {"df": df, "atr": 1.0, "position_age_days": 400,
                    "material_add_age_days": None, "risk_metrics": {"beta": 1.5}}}
    return pd.DataFrame([row]), held


_SCEN = {"id": "t", "label": "t", "spy_move": -20.0, "sector_key": None}


def test_simulate_without_a_flag_still_names_tiers_and_has_an_empty_bucket():
    port, held = _sim_book()
    out = forward_sim.simulate(_SCEN, port, held)
    p = out["positions"][0]
    assert p[forward_sim.TIER_DAY1] is not None or p[forward_sim.TIER_CONFIRMED] is not None
    assert out["split_withheld"] == []


def test_simulate_withholds_tiers_for_a_flagged_name_but_keeps_the_stop_replay():
    port, held = _sim_book()
    out = forward_sim.simulate(_SCEN, port, held, split_flagged={"AAA"})
    p = out["positions"][0]
    assert p[forward_sim.TIER_DAY1] is None and p[forward_sim.TIER_CONFIRMED] is None
    assert p["split_withheld"] is True
    assert out["split_withheld"] == ["AAA"]
    for which in (forward_sim.TIER_DAY1, forward_sim.TIER_CONFIRMED):
        assert out["counts"][which] == {"WATCH": 0, "TRIM": 0, "EXIT": 0}
    # The stop replay is unchanged: a -30% shock on a $88 name breaches the $80 stop.
    base = forward_sim.simulate(_SCEN, port, held)["positions"][0]
    assert p["stop_breached"] is True and p["stop_breached"] == base["stop_breached"]
    assert out["stop_outs"] == ["AAA"]


def test_simulate_split_flag_is_case_insensitive_and_ignores_other_names():
    port, held = _sim_book()
    out = forward_sim.simulate(_SCEN, port, held, split_flagged={"aaa", "ZZZ"})
    assert out["split_withheld"] == ["AAA"]
    out2 = forward_sim.simulate(_SCEN, port, held, split_flagged={"ZZZ"})
    assert out2["split_withheld"] == []
    assert out2["positions"][0][forward_sim.TIER_DAY1] == \
        forward_sim.simulate(_SCEN, port, held)["positions"][0][forward_sim.TIER_DAY1]


# ── app.py wiring (text pins: no test imports app.py) ────────────────────────

def _app_text():
    from pathlib import Path
    return (Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")


def test_app_home_check_is_journal_aware_and_dismiss_is_applied_at_read_time():
    app = _app_text()
    assert "trades_df=_sp_strict," in app                           # Home: one strict read
    assert app.count("trades_df=_budget_strict_trades()") >= 1     # the sim's own check
    assert "_pending_splits = _split_pending_flags(_all_splits, _dismissed_sp)" in app
    # The cache is no longer mutated by Dismiss (it holds every flag).
    assert "Remove from today's cache" not in app
    assert "dismissed=_dismissed_sp" not in app


def test_app_home_shows_the_dismissed_line_and_the_sim_gets_the_set():
    app = _app_text()
    assert "_split_dismissed_notice(" in app and "st.caption(_sp_dismissed_line)" in app
    assert "split_flagged=_fs_split_flagged," in app
    assert 'if _fs_out["split_withheld"]:' in app


def test_app_home_does_not_cache_a_journal_blind_check_and_turns_apply_off():
    app = _app_text()
    assert "_sp_strict = _budget_strict_trades()" in app
    # The cache is written only when the strict journal was read.
    assert "if _sp_strict is not None:\n                st.session_state[_sp_check_key] = _sp_new" in app.replace("\r\n", "\n")
    assert "_sp_journal_unread = True" in app
    assert "or _sp_journal_unread)" in app                           # Apply disabled
    assert "Apply is off until the journal can be read" in app
    assert "flag still holds back this name's Watch / Trim / Exit calls." in app


def test_app_forward_sim_says_withheld_and_discloses_a_failed_split_check():
    app = _app_text()
    assert '"withheld (split)" if _fs_p.get("split_withheld") else "—"' in app
    assert "The split check couldn't run, so a name with an unrecorded split may show" in app
    assert "if _fs_split_flagged is None:" in app

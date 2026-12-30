"""Regression tests for stock_analyzer/headless_alert_engine.py — exit-discipline
Phase 3's cron-facing protective-alert / morning-picks / EOD engine.

Unlike most modules in this suite this one is a thin orchestration layer over
Supabase (db.*) and live providers (fetch_spy/fetch_vix/fetch_risk_free_rate/
load_bundle/fetch_market_indices/curate_news_items/build_macro_calendar) plus
already-tested pure logic elsewhere (exit_advisor, risk.py, stress_test,
daily_briefing). Tests here mock that I/O boundary and exercise what's actually
this module's own logic: the ok/errors short-circuiting in _build_context, the
stop-breach > deterioration-EXIT > risk-off priority + single-surface dedup in
compute_protective_alerts, the market-tone/diagnostic assembly in
compute_morning_picks, and the snapshot-row filtering + pullback framing in
compute_eod/_assess_pullback. See docs/plans/test-automation.md for scope.
"""
import contextlib
import importlib
import sys
from datetime import date, timedelta
from unittest.mock import patch, MagicMock

import pandas as pd
import pytest

# stock_analyzer.db and .sentiment (imported transitively via
# headless_alert_engine -> db / bundle_loader -> sentiment) hard-import
# streamlit / vaderSentiment at module load time. The dev venv was originally
# bare of these (app only ever runs on Streamlit Cloud/Railway — see CLAUDE.md
# "never run locally"), so fall back to a stub for collection when they're
# genuinely not installed; every call into them this module makes is mocked
# directly in the tests below, so their real behaviour is never exercised
# here regardless. Try a real import first (rather than checking sys.modules
# membership) so that other test files needing the REAL vaderSentiment
# library (test_sentiment.py, test_sentiment_velocity.py) aren't broken by
# collection-order — a bare sys.modules check would permanently clobber the
# real, now-installed module with a MagicMock the first time this file
# happens to collect before those do.
for _mod in ("streamlit", "vaderSentiment", "vaderSentiment.vaderSentiment"):
    if _mod not in sys.modules:
        try:
            importlib.import_module(_mod)
        except ImportError:
            sys.modules[_mod] = MagicMock()

from stock_analyzer import headless_alert_engine as hae


TODAY = date(2026, 7, 27)


@pytest.fixture(autouse=True)
def _no_group_read(monkeypatch):
    # C3: this module's fake ctx has no held prices (or no held_tickers), so the real group read
    # would be unread and hold every buy; the group read is tested in test_group_cap_c3.py.
    monkeypatch.setattr(hae.group_cap_surfaces, "read_for_ctx",
                        lambda ctx, today: {"state": "not_applicable"})


@pytest.fixture(autouse=True)
def _no_live_entry_context(monkeypatch):
    """compute_watchlist_entries makes its own live tone/macro read when no
    entry_context is passed (shared-entry-check chunk 5). Tests here must not
    hit the network or today's real macro calendar: default to a flat,
    available tone and a checked-empty calendar. Tests of the check itself pass
    their own entry_context."""
    monkeypatch.setattr(
        hae, "_live_entry_context",
        lambda today, port_df: {"market_context": {"tone": "flat", "sp500_pct": -0.2,
                                                    "tone_available": True},
                                "macro_events": []})


# ── _f ────────────────────────────────────────────────────────────────────

def test_f_parses_numeric_string():
    assert hae._f("3.5") == 3.5


def test_f_none_on_none_with_no_default():
    assert hae._f(None) is None


def test_f_returns_default_on_bad_value():
    assert hae._f("not-a-number", default=-1) == -1


def test_f_returns_default_on_none_value():
    assert hae._f(None, default=0) == 0


def test_f_returns_default_on_nan():
    # Regression test: a NaN (e.g. a None coerced by pandas column-dtype
    # promotion) used to parse "successfully" via float(nan) and pass straight
    # through instead of falling back to `default`. Found+fixed 2026-07-27.
    assert hae._f(float("nan"), default=-1) == -1


def test_f_none_on_nan_with_no_default():
    assert hae._f(float("nan")) is None


# ── _vix_level ──────────────────────────────────────────────────────────

def test_vix_level_none_on_fetch_exception():
    with patch("stock_analyzer.headless_alert_engine.fetch_vix", side_effect=RuntimeError("boom")):
        assert hae._vix_level() is None


def test_vix_level_none_on_none_result():
    with patch("stock_analyzer.headless_alert_engine.fetch_vix", return_value=None):
        assert hae._vix_level() is None


def test_vix_level_none_on_empty_frame():
    with patch("stock_analyzer.headless_alert_engine.fetch_vix", return_value=pd.DataFrame()):
        assert hae._vix_level() is None


def test_vix_level_none_on_missing_close_column():
    df = pd.DataFrame({"Open": [1.0, 2.0]})
    with patch("stock_analyzer.headless_alert_engine.fetch_vix", return_value=df):
        assert hae._vix_level() is None


def test_vix_level_returns_last_close():
    df = pd.DataFrame({"Close": [14.0, 15.0, 16.5]})
    with patch("stock_analyzer.headless_alert_engine.fetch_vix", return_value=df):
        assert hae._vix_level() == 16.5


# ── _assess_pullback ────────────────────────────────────────────────────

def _spy(closes, end=None):
    """SPY bars on consecutive NYSE-ish weekdays ending `end` (default: the module's TODAY, a
    Monday, so the last pair is Fri -> Mon, adjacent sessions). IndexDayChangeSiblings: a
    RangeIndex carries no session, so it no longer reads as a one-session move."""
    return pd.DataFrame({"Close": closes},
                        index=pd.bdate_range(end=end if end is not None else TODAY,
                                             periods=len(closes)))


def test_assess_pullback_none_when_spy_is_none():
    assert hae._assess_pullback(None, {}, -3.0) is None


def test_assess_pullback_none_when_spy_empty():
    assert hae._assess_pullback(pd.DataFrame(), {}, -3.0) is None


def test_assess_pullback_none_when_missing_close_column():
    df = pd.DataFrame({"Open": [1.0, 2.0]})
    assert hae._assess_pullback(df, {}, -3.0) is None


def test_assess_pullback_none_when_fewer_than_two_rows():
    assert hae._assess_pullback(_spy([100.0]), {}, -3.0) is None


def test_assess_pullback_none_when_prev_close_non_positive():
    assert hae._assess_pullback(_spy([0.0, 95.0]), {}, -3.0) is None


def test_assess_pullback_none_when_drop_short_of_threshold():
    # -1% move, threshold -3% -> not deep enough, no fire.
    assert hae._assess_pullback(_spy([100.0, 99.0]), {}, -3.0) is None


def test_assess_pullback_fires_at_exact_threshold():
    df = _spy([100.0, 97.0])  # exactly -3.0%
    result = hae._assess_pullback(df, {}, -3.0)
    assert result is not None
    assert result["index_pct"] == -3.0


def test_assess_pullback_fires_and_frames_with_fragility_mult():
    df = _spy([100.0, 95.0])  # -5.0%
    fragility = {"mult": 1.4, "severity": "elevated", "exposed": ["AAPL", "MSFT"]}
    result = hae._assess_pullback(df, fragility, -3.0)
    assert result["index_pct"] == -5.0
    assert result["book_implied_pct"] == -7.0
    assert result["severity"] == "elevated"
    assert result["mult"] == 1.4
    assert result["exposed"] == ["AAPL", "MSFT"]


def test_assess_pullback_book_implied_none_without_mult():
    df = _spy([100.0, 95.0])
    result = hae._assess_pullback(df, {}, -3.0)
    assert result["book_implied_pct"] is None
    assert result["exposed"] == []


def test_assess_pullback_none_on_internal_exception():
    class Boom(pd.DataFrame):
        @property
        def empty(self):
            raise RuntimeError("boom")
    assert hae._assess_pullback(Boom({"Close": [1.0, 2.0]}), {}, -3.0) is None


# ── _build_context ───────────────────────────────────────────────────────

def _patch_context_deps(**overrides):
    """Baseline set of patches for a "happy path" _build_context call; pass
    keyword overrides (target short-name -> value/side_effect) to redirect
    specific ones for a given test."""
    defaults = dict(
        has_db=True,
        load_holdings=pd.DataFrame({"Ticker": ["AAPL"]}),
        load_trades=None,
        held_stops={"AAPL": {"ticker": "AAPL", "stop": 90.0, "basis": "full", "label": "Entry Stop",
                              "binding": "entry", "note": "", "degraded": False}},
        load_manual_stops={},
        fetch_risk_free_rate=0.045,
        fetch_spy_6mo=pd.DataFrame({"Close": [100.0, 101.0]}),
        fetch_spy_1y=pd.DataFrame({"Close": [90.0, 101.0]}),
        vix_level=16.0,
        load_bundle={"financials": {}},
        build_open_lots=[],
        material_add_window_days=None,
        build_portfolio_df=pd.DataFrame({"Ticker": ["AAPL"], "Weight (%)": [10.0]}),
        compute_portfolio_risk_metrics={"beta": 1.1},
        run_scenario={"port_impact_pct": -5.0},
        assess_fragility={"severity": "elevated", "mult": 1.2, "exposed": ["AAPL"]},
    )
    defaults.update(overrides)
    return defaults


def _run_build_context(cfg):
    with patch("stock_analyzer.headless_alert_engine.db.has_db", return_value=cfg["has_db"]), \
         patch("stock_analyzer.headless_alert_engine.db.load_holdings_or_none",
               return_value=cfg["load_holdings"], side_effect=cfg.get("load_holdings_side_effect")), \
         patch("stock_analyzer.headless_alert_engine.db.load_trades_or_none",
               return_value=cfg["load_trades"]), \
         patch("stock_analyzer.headless_alert_engine._held_stop_wiring.build_held_stops",
               return_value=cfg["held_stops"]), \
         patch("stock_analyzer.headless_alert_engine.db.load_held_stop_floors_or_none",
               return_value={}), \
         patch("stock_analyzer.headless_alert_engine.db.load_held_stop_carry_or_none",
               return_value={}), \
         patch("stock_analyzer.headless_alert_engine.db.load_manual_stops_or_none",
               return_value=cfg["load_manual_stops"]), \
         patch("stock_analyzer.headless_alert_engine.fetch_risk_free_rate",
               return_value=cfg["fetch_risk_free_rate"], side_effect=cfg.get("rfr_side_effect")), \
         patch("stock_analyzer.headless_alert_engine.fetch_spy",
               side_effect=cfg.get("fetch_spy_side_effect") or
               [cfg["fetch_spy_6mo"], cfg["fetch_spy_1y"]]), \
         patch("stock_analyzer.headless_alert_engine._vix_read",
               return_value=(cfg["vix_level"], None)), \
         patch("stock_analyzer.headless_alert_engine.load_bundle",
               return_value=cfg["load_bundle"], side_effect=cfg.get("load_bundle_side_effect")), \
         patch("stock_analyzer.headless_alert_engine._build_open_lots",
               return_value=cfg["build_open_lots"]), \
         patch("stock_analyzer.exit_advisor.material_add_window_days",
               return_value=cfg["material_add_window_days"]), \
         patch("stock_analyzer.headless_alert_engine.build_portfolio_df",
               return_value=cfg["build_portfolio_df"]), \
         patch("stock_analyzer.headless_alert_engine.compute_portfolio_risk_metrics",
               return_value=cfg["compute_portfolio_risk_metrics"]), \
         patch("stock_analyzer.headless_alert_engine.run_scenario",
               return_value=cfg["run_scenario"]), \
         patch("stock_analyzer.headless_alert_engine.assess_fragility",
               return_value=cfg["assess_fragility"]):
        return hae._build_context(TODAY)


def test_build_context_no_db_short_circuits():
    result = _run_build_context(_patch_context_deps(has_db=False))
    assert result["ok"] is False
    assert "no Supabase credentials" in result["errors"][0]


def test_build_context_load_holdings_exception():
    cfg = _patch_context_deps()
    cfg["load_holdings_side_effect"] = RuntimeError("db down")
    result = _run_build_context(cfg)
    assert result["ok"] is False
    assert "load_holdings failed" in result["errors"][0]


def test_build_context_no_holdings():
    result = _run_build_context(_patch_context_deps(load_holdings=pd.DataFrame({"Ticker": []})))
    assert result["ok"] is False
    assert "no holdings" in result["errors"]


def test_build_context_all_bundles_fail_to_load():
    cfg = _patch_context_deps()
    cfg["load_bundle_side_effect"] = RuntimeError("provider down")
    result = _run_build_context(cfg)
    assert result["ok"] is False
    assert "no holdings could be loaded" in result["errors"]
    assert any("bundle load failed" in e for e in result["errors"])
    # cron_runner._run_eod's D-M1 guard keys on this exact string; pin the
    # producer end so a rename can't silently disarm it.
    assert result["reason"] == "no_bundles"


def test_build_context_port_df_empty_after_load():
    result = _run_build_context(_patch_context_deps(build_portfolio_df=pd.DataFrame()))
    assert result["ok"] is False
    assert result["reason"] == "empty_port_df"  # D-M1 guard key, see above
    assert "portfolio frame empty after load" in result["errors"]


def test_build_context_happy_path():
    result = _run_build_context(_patch_context_deps())
    assert result["ok"] is True
    assert result["errors"] == []
    assert not result["port_df"].empty
    assert "AAPL" in result["held_data"]
    assert result["fragility"]["severity"] == "elevated"
    assert result["vix"] == 16.0


def test_build_context_unreadable_manual_stops_still_builds_and_flags():
    """2026-10-30: strict read None = couldn't read (not 'no manual stops')."""
    result = _run_build_context(_patch_context_deps(load_manual_stops=None))
    assert result["ok"] is True
    assert result["manual_stops_unreadable"] is True
    assert any("manual stops could not be read" in e for e in result["errors"])


def test_build_context_readable_manual_stops_not_flagged():
    # R5 C9b: a manual stop is split-screened on load, so the stop carries a readable
    # `set_at` and the split read (mocked: no network) comes back empty = no split.
    for stops in ({}, {"AAPL": {"stop_price": 1.0, "set_at": "2026-07-01T14:00:00+00:00"}}):
        with patch("stock_analyzer.headless_alert_engine.split_detector.fetch_splits_or_none",
                   return_value=pd.Series(dtype=float)):
            result = _run_build_context(_patch_context_deps(load_manual_stops=stops))
        assert result["manual_stops_unreadable"] is False
        assert result["errors"] == []


def test_build_context_returns_raw_holdings_and_trades_frames():
    """F-252 follow-up (2026-08-24): compute_morning_picks needs the RAW
    holdings_df (fractional shares intact) and trades_df to compute a
    broker-drift verdict headlessly -- both were already loaded here but not
    returned. Regression guard against silently dropping them again."""
    cfg = _patch_context_deps(
        load_holdings=pd.DataFrame({"Ticker": ["AAPL"], "Shares": [10.5]}),
        load_trades=pd.DataFrame({"ticker": ["AAPL"], "traded_at": ["2026-07-01T00:00:00+00:00"]}),
    )
    result = _run_build_context(cfg)
    assert result["ok"] is True
    assert list(result["holdings_df"]["Shares"]) == [10.5]   # raw, not int()-truncated
    assert list(result["trades_df"]["ticker"]) == ["AAPL"]


def test_build_context_fragility_none_when_beta_is_nan():
    # Regression test for the 2026-07-27 Opus-review follow-up (fixed
    # 2026-07-28): `beta = port_risk.get("beta")` didn't route through the
    # NaN-aware `_f()` helper, so a NaN beta (e.g. pandas column-dtype
    # promotion) would pass the `is not None` guard and get admitted into
    # run_scenario/assess_fragility instead of correctly skipping fragility.
    result = _run_build_context(_patch_context_deps(
        compute_portfolio_risk_metrics={"beta": float("nan")}
    ))
    assert result["fragility"] is None


def test_build_context_fragility_none_when_beta_missing():
    result = _run_build_context(_patch_context_deps(compute_portfolio_risk_metrics={"beta": None}))
    assert result["ok"] is True
    assert result["fragility"] is None


# ── held_tickers (2026-10-09, portfolio-risk-snapshot correlation-
# verification follow-on) — the RAW expected-holdings list, built BEFORE the
# per-ticker bundle-load loop can drop any of them. The whole point of
# plumbing this out is that it must survive a bundle-load failure that
# `held_data` itself does NOT survive — tested directly below (H7), not just
# asserted equal to held_data's keys on a happy path. ─────────────────────

def test_build_context_held_tickers_present_on_happy_path():
    result = _run_build_context(_patch_context_deps(
        load_holdings=pd.DataFrame({"Ticker": ["AAPL"]}),
    ))
    assert result["ok"] is True
    assert result["held_tickers"] == ["AAPL"]


def test_build_context_held_tickers_survives_a_bundle_load_failure():
    """H7 — the circularity guard: held_tickers must still name a ticker
    whose bundle load raised, even though held_data (built in the SAME loop)
    correctly drops it. Deriving the expected set from held_data instead
    would be circular and always report 'nothing missing'."""
    def _load_bundle_side_effect(t, period, spy_df=None, rfr=None):
        if t == "BAD":
            raise RuntimeError("provider down for BAD")
        return {"financials": {}}

    cfg = _patch_context_deps(
        load_holdings=pd.DataFrame({"Ticker": ["AAPL", "BAD"]}),
        load_bundle_side_effect=_load_bundle_side_effect,
    )
    result = _run_build_context(cfg)

    assert result["ok"] is True
    # held_tickers names BOTH -- the raw expected book.
    assert result["held_tickers"] == ["AAPL", "BAD"]
    # held_data has ONLY the one that actually loaded -- the two genuinely
    # differ, which is the entire point of this test.
    assert "AAPL" in result["held_data"]
    assert "BAD" not in result["held_data"]
    assert any("BAD" in e and "bundle load failed" in e for e in result["errors"])


def test_build_context_rfr_fetch_failure_falls_back():
    cfg = _patch_context_deps()
    cfg["rfr_side_effect"] = RuntimeError("rate feed down")
    result = _run_build_context(cfg)
    assert result["ok"] is True  # non-fatal — held_data still builds


def test_build_context_spy_6mo_fetch_failure_appends_error_but_continues():
    cfg = _patch_context_deps()
    cfg["fetch_spy_side_effect"] = [RuntimeError("spy down"), cfg["fetch_spy_1y"]]
    result = _run_build_context(cfg)
    assert result["ok"] is True
    assert "SPY 6mo fetch failed" in result["errors"]
    assert result["spy_6mo"] is None


def test_build_context_position_age_days_set_from_open_lots():
    cfg = _patch_context_deps(load_trades=pd.DataFrame({"x": [1]}))
    cfg["build_open_lots"] = [{"days_held": 30}, {"days_held": 10}]
    result = _run_build_context(cfg)
    assert result["held_data"]["AAPL"]["position_age_days"] == 30


def test_build_context_position_age_days_none_when_no_trades():
    result = _run_build_context(_patch_context_deps(load_trades=None))
    assert result["held_data"]["AAPL"]["position_age_days"] is None


# ── compute_protective_alerts ─────────────────────────────────────────────

def _port_row(ticker, gap_to_stop, price=100.0, shares=10, stop=90.0,
              weight=10.0, pnl_pct=5.0, stop_type="Trailing"):
    return {
        "Ticker": ticker, "Gap to Stop (%)": gap_to_stop, "Price": price,
        "Shares": shares, "Stop": stop, "Weight (%)": weight, "P&L (%)": pnl_pct,
        "Stop Type": stop_type, "Score": 60.0,
    }


def _run_protective_alerts(ctx, **patches):
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.headless_alert_engine.deterioration_signals",
               return_value=patches.get("det", [])), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk",
               return_value=patches.get("risk_off", [])):
        return hae.compute_protective_alerts(TODAY)


def _ok_ctx(port_rows, held_data=None):
    return {
        "ok": True, "errors": [], "port_df": pd.DataFrame(port_rows),
        "held_data": held_data or {}, "fragility": None,
        "spy_6mo": None, "spy_1y": None, "vix": None,
    }


def test_protective_alerts_ctx_not_ok_returns_empty():
    ctx = {"ok": False, "errors": ["no Supabase credentials"]}
    result = _run_protective_alerts(ctx)
    assert result["alerts"] == []
    assert result["errors"] == ["no Supabase credentials"]


def test_protective_alerts_stop_breach_detected():
    ctx = _ok_ctx([_port_row("AAPL", gap_to_stop=-2.0)])
    result = _run_protective_alerts(ctx)
    assert len(result["alerts"]) == 1
    assert result["alerts"][0]["kind"] == "stop_breach"
    assert result["alerts"][0]["ticker"] == "AAPL"
    # Fixture price 100.0 is at/above stop 90.0 (only the gap is forced to
    # -2.0), so the why must say "at or just above", never "is below".
    assert "is at or just above the" in result["alerts"][0]["why"]


def test_protective_alerts_no_breach_when_gap_positive_or_none():
    ctx = _ok_ctx([_port_row("AAPL", gap_to_stop=3.0), _port_row("MSFT", gap_to_stop=None)])
    result = _run_protective_alerts(ctx)
    assert result["alerts"] == []


def test_protective_alerts_no_breach_when_none_gap_pandas_coerced_to_nan():
    # Regression test for a real bug found+fixed 2026-07-27: a "Stop
    # Unavailable" ticker (gap_to_stop=None, set explicitly by portfolio.py
    # when no stop could be computed) sitting in the same port_df as any
    # ticker with a real numeric stop gets its None silently promoted to NaN
    # by pandas (mixed dtype column). float(nan) doesn't raise, so the old
    # `_f()` returned NaN instead of falling back to the default -- the
    # `gap is None` guard in the stop-breach loop never caught it, and NaN > 0
    # is also False, so the row fell through and fabricated a bogus
    # "SELL -- Stop Breached" alert for a ticker whose stop was actually
    # unknown.
    ctx = _ok_ctx([_port_row("AAPL", gap_to_stop=3.0), _port_row("MSFT", gap_to_stop=None)])
    assert ctx["port_df"]["Gap to Stop (%)"].dtype.kind == "f"  # confirms real coercion, not object/None
    result = _run_protective_alerts(ctx)
    assert result["alerts"] == []


def test_protective_alerts_deterioration_exit_only_exit_tier():
    ctx = _ok_ctx([_port_row("AAPL", gap_to_stop=5.0)])
    det = [
        {"ticker": "AAPL", "tier": "WATCH", "dd_from_peak_pct": -8, "trend_ma": 50,
         "exit_floor": -20, "pnl_pct": -5, "weight_pct": 10},
        {"ticker": "MSFT", "tier": "EXIT", "dd_from_peak_pct": -25, "trend_ma": 200,
         "exit_floor": -20, "pnl_pct": -22, "weight_pct": 8},
    ]
    result = _run_protective_alerts(ctx, det=det)
    assert len(result["alerts"]) == 1
    assert result["alerts"][0]["kind"] == "deterioration_exit"
    assert result["alerts"][0]["ticker"] == "MSFT"


def test_protective_alerts_dedup_stop_breach_wins_over_deterioration_exit():
    ctx = _ok_ctx([_port_row("AAPL", gap_to_stop=-1.0)])
    det = [{"ticker": "AAPL", "tier": "EXIT", "dd_from_peak_pct": -30, "trend_ma": 200,
            "exit_floor": -20, "pnl_pct": -28, "weight_pct": 12}]
    result = _run_protective_alerts(ctx, det=det)
    assert len(result["alerts"]) == 1
    assert result["alerts"][0]["kind"] == "stop_breach"


def test_protective_alerts_risk_off_excludes_already_reduced_tickers():
    ctx = _ok_ctx([_port_row("AAPL", gap_to_stop=-1.0)])
    risk_off = [{"ticker": "MSFT", "action": "TRIM — Risk-Off", "directive": "trim",
                 "why": "beta ceiling", "trigger": "risk-off", "weight": 15, "pnl_pct": 2}]

    captured = {}

    def _fake_risk_off(port_df, held_data, fragility=None, spy_trend_df=None,
                        vix_level=None, exclude_tickers=None):
        captured["exclude_tickers"] = set(exclude_tickers)
        return risk_off

    # A WATCH / TRIM-tier name is not excluded; the EXIT-tier name NVDA is.
    det = [{"ticker": "NVDA", "tier": "EXIT", "dd_from_peak_pct": -30, "trend_ma": 200,
            "exit_floor": -20, "pnl_pct": -28, "weight_pct": 12},
           {"ticker": "TSLA", "tier": "TRIM", "dd_from_peak_pct": -15, "trend_ma": 200,
            "exit_floor": -20, "pnl_pct": -5, "weight_pct": 9},
           {"ticker": "AMD", "tier": "WATCH", "dd_from_peak_pct": -8, "trend_ma": 50,
            "exit_floor": -20, "pnl_pct": 1, "weight_pct": 7}]
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.headless_alert_engine.deterioration_signals", return_value=det), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", side_effect=_fake_risk_off):
        result = hae.compute_protective_alerts(TODAY)

    # Brief consolidation C2: the exclusion is the shared `risk_off_pool.full_exit_names`
    # (the stop breach + the deterioration EXIT), the same rule Home uses.
    from stock_analyzer import risk_off_pool
    full_exits = risk_off_pool.full_exit_names(
        [a for a in result["alerts"] if a["kind"] != "risk_off_derisk"], det)
    assert captured["exclude_tickers"] == set(full_exits) == {"AAPL", "NVDA"}
    kinds = [a["kind"] for a in result["alerts"]]
    assert kinds == ["stop_breach", "deterioration_exit", "risk_off_derisk"]
    assert result["alerts"][2]["ticker"] == "MSFT"


# ── split-safety gate (D1) — integration, real column names ────────────────
# Every test ABOVE mocks deterioration_signals() wholesale, so none of them
# would catch a column-name typo in the split-detection loop itself (e.g.
# "Avg Cost ($)" instead of port_df's real "Avg Cost" would make every
# _sp_avg read 0, the <=0 guard would skip every ticker, and split
# detection would silently never fire for anyone — passing every test above
# while being completely broken). These mock split_detector.detect_split_
# adjustment directly and let deterioration_signals run for real, so the
# actual port_df row values are what's asserted on.

def test_protective_alerts_split_detection_reads_the_real_column_values():
    """Confirms the new loop reads port_df's ACTUAL columns (Ticker/Shares/
    Avg Cost/Price) by inspecting what detect_split_adjustment was called
    with — not just that a result came back, which a wrong column read could
    still (silently) satisfy via `or 0`-degraded no-op defaults.
    """
    ctx = _ok_ctx([{
        "Ticker": "AAA", "Gap to Stop (%)": None, "Shares": 40.0,
        "Avg Cost": 100.0, "Price": 10.0, "Weight (%)": 10.0,
        "P&L (%)": -90.0, "Stop": None, "Stop Type": "Trailing", "Score": 60.0,
    }])
    calls = []

    def _spy_detect(ticker, shares, avg_cost, price, *a, **k):
        calls.append((ticker, shares, avg_cost, price))
        return None  # no split detected — this test only cares what it was CALLED with

    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.headless_alert_engine.split_detector.detect_split_adjustment",
               side_effect=_spy_detect), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", return_value=[]):
        hae.compute_protective_alerts(TODAY)

    assert len(calls) == 1
    assert calls[0] == ("AAA", 40.0, 100.0, 10.0)


def test_protective_alerts_split_flagged_ticker_excluded_and_disclosed():
    """End-to-end: a ticker detect_split_adjustment flags is (a) absent from
    the resulting deterioration-based alerts, and (b) present in the
    returned split_withheld list — using the REAL deterioration_signals,
    not a mock, so this exercises the actual split_flagged wiring.
    """
    ctx = _ok_ctx([{
        "Ticker": "AAA", "Gap to Stop (%)": None, "Shares": 40.0,
        "Avg Cost": 100.0, "Price": 10.0, "Weight (%)": 10.0,
        "P&L (%)": -90.0, "Stop": None, "Stop Type": "Trailing", "Score": 60.0,
    }])
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.headless_alert_engine.split_detector.detect_split_adjustment",
               return_value={"split_ratio": 10.0}), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", return_value=[]):
        result = hae.compute_protective_alerts(TODAY)

    assert result["split_withheld"] == ["AAA"]
    assert result["alerts"] == []
    assert result["all_deterioration_signals"] == []
    assert any("AAA" in e for e in result["errors"])


def test_protective_alerts_no_split_detected_leaves_split_withheld_empty():
    ctx = _ok_ctx([_port_row("AAPL", gap_to_stop=5.0)])
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.headless_alert_engine.split_detector.detect_split_adjustment",
               return_value=None), \
         patch("stock_analyzer.headless_alert_engine.deterioration_signals", return_value=[]), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", return_value=[]):
        result = hae.compute_protective_alerts(TODAY)
    assert result["split_withheld"] == []


def test_protective_alerts_split_check_exception_appends_error_not_raise():
    ctx = _ok_ctx([{
        "Ticker": "AAPL", "Gap to Stop (%)": None, "Shares": 10.0,
        "Avg Cost": 100.0, "Price": 90.0, "Weight (%)": 10.0,
        "P&L (%)": -10.0, "Stop": None, "Stop Type": "Trailing", "Score": 60.0,
    }])
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.headless_alert_engine.split_detector.detect_split_adjustment",
               side_effect=RuntimeError("yfinance boom")), \
         patch("stock_analyzer.headless_alert_engine.deterioration_signals", return_value=[]), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", return_value=[]):
        result = hae.compute_protective_alerts(TODAY)
    assert result["split_withheld"] == []
    assert any("split check failed for AAPL" in e for e in result["errors"])


def test_protective_alerts_deterioration_signals_exception_appends_error():
    ctx = _ok_ctx([_port_row("AAPL", gap_to_stop=5.0)])
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.headless_alert_engine.deterioration_signals",
               side_effect=RuntimeError("boom")), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", return_value=[]):
        result = hae.compute_protective_alerts(TODAY)
    assert result["alerts"] == []
    assert any("deterioration_signals failed" in e for e in result["errors"])


def test_protective_alerts_risk_off_exception_appends_error():
    ctx = _ok_ctx([_port_row("AAPL", gap_to_stop=5.0)])
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.headless_alert_engine.deterioration_signals", return_value=[]), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk",
               side_effect=RuntimeError("boom")):
        result = hae.compute_protective_alerts(TODAY)
    assert result["alerts"] == []
    assert any("assess_risk_off_derisk failed" in e for e in result["errors"])


def test_protective_alerts_composite_score_enrichment():
    ctx = _ok_ctx([_port_row("AAPL", gap_to_stop=5.0)])
    ctx["port_df"].loc[0, "Score"] = 72.0
    det = [{"ticker": "AAPL", "tier": "WATCH", "dd_from_peak_pct": -8, "trend_ma": 50,
            "exit_floor": -20, "pnl_pct": -5, "weight_pct": 10}]
    result = _run_protective_alerts(ctx, det=det)
    assert result["all_deterioration_signals"][0]["composite_score"] == 72.0


def test_protective_alerts_composite_score_nan_becomes_none_not_nan():
    # Regression test for 2026-10-02 review C1: a withheld holding's Score
    # is an honest NaN (portfolio.py:589-634). A raw NaN composite_score
    # reaching save_exit_signals_batch's upsert raises inside httpx's JSON
    # encoder (allow_nan=False), silently dropping the entire day's batch
    # for every held ticker -- composite_map must coerce it to None first.
    ctx = _ok_ctx([_port_row("AAPL", gap_to_stop=5.0)])
    ctx["port_df"].loc[0, "Score"] = float("nan")
    det = [{"ticker": "AAPL", "tier": "WATCH", "dd_from_peak_pct": -8, "trend_ma": 50,
            "exit_floor": -20, "pnl_pct": -5, "weight_pct": 10}]
    result = _run_protective_alerts(ctx, det=det)
    written = result["all_deterioration_signals"][0]["composite_score"]
    assert written is None  # not a bare NaN -- `nan is None` is False


def test_protective_alerts_risk_off_composite_score_nan_becomes_none():
    # gap_to_stop=5.0 (no stop breach) so AAPL isn't already in `reduced` --
    # keeps this isolated to the risk-off enrichment path only.
    ctx = _ok_ctx([_port_row("AAPL", gap_to_stop=5.0)])
    ctx["port_df"].loc[0, "Score"] = float("nan")
    risk_off = [{"ticker": "AAPL", "action": "TRIM — Risk-Off", "directive": "trim",
                 "why": "beta ceiling", "trigger": "risk-off", "weight": 15, "pnl_pct": 2}]
    result = _run_protective_alerts(ctx, risk_off=risk_off)
    assert any(a["kind"] == "risk_off_derisk" and a["ticker"] == "AAPL"
               for a in result["alerts"])
    # composite_score is attached to the risk_off dict itself (same object
    # list returned by assess_risk_off_derisk), not surfaced on the alert --
    # confirm via the underlying list the engine enriched in place.
    assert risk_off[0]["composite_score"] is None


def test_protective_alerts_analyst_target_snapshot_built_and_skips_stale():
    ctx = _ok_ctx(
        [_port_row("AAPL", gap_to_stop=5.0), _port_row("MSFT", gap_to_stop=5.0)],
        held_data={
            "AAPL": {"financials": {"analyst_target": 210.0, "num_analyst_opinions": 12},
                     "info_source": "yfinance", "stale_as_of": None},
            "MSFT": {"financials": {"analyst_target": 480.0}, "stale_as_of": "2026-07-25"},
        },
    )
    result = _run_protective_alerts(ctx)
    snaps = result["analyst_target_snapshots"]
    assert len(snaps) == 1
    assert snaps[0]["ticker"] == "AAPL"
    assert snaps[0]["target_mean"] == 210.0
    assert snaps[0]["snapshot_date"] == TODAY.isoformat()


def test_protective_alerts_analyst_target_snapshot_skips_missing_target():
    ctx = _ok_ctx(
        [_port_row("AAPL", gap_to_stop=5.0)],
        held_data={"AAPL": {"financials": {}, "stale_as_of": None}},
    )
    result = _run_protective_alerts(ctx)
    assert result["analyst_target_snapshots"] == []


def test_protective_alerts_analyst_target_snapshot_skips_nan_target():
    # Regression test for the 2026-07-27 Opus-review follow-up (fixed
    # 2026-07-28): `target_mean = fin.get("analyst_target")` bypassed the
    # NaN-aware `_f()` helper, so a NaN target from yfinance would pass the
    # `is None` guard and get persisted -- poisoning a future day-over-day
    # analyst-target comparison. Log-only Phase 1, but the fix closes the
    # gap before anything downstream reads this table.
    ctx = _ok_ctx(
        [_port_row("AAPL", gap_to_stop=5.0)],
        held_data={"AAPL": {"financials": {"analyst_target": float("nan")}, "stale_as_of": None}},
    )
    result = _run_protective_alerts(ctx)
    assert result["analyst_target_snapshots"] == []


# ── score_history capture (roadmap B1, docs/plans/score-history-capture.md) ─

def _bundle(stale_as_of=None, t_score=55.0, bq_score=70.0, val_score=65.0,
            s_score=60.0, bq_available=True, val_available=True,
            headlines=("h1",)):
    return {
        "stale_as_of": stale_as_of,
        "t_score": t_score, "bq_score": bq_score, "val_score": val_score,
        "s_score": s_score, "bq_available": bq_available,
        "val_available": val_available, "headlines": list(headlines),
    }


def test_score_history_row_built_with_all_pillars():
    ctx = _ok_ctx([_port_row("AAPL", gap_to_stop=5.0)], held_data={"AAPL": _bundle()})
    result = _run_protective_alerts(ctx)
    rows = result["score_history"]
    assert len(rows) == 1
    row = rows[0]
    assert row["ticker"] == "AAPL"
    assert row["score_date"] == TODAY.isoformat()
    assert row["composite"] == 60.0  # _port_row's default Score
    assert row["t_score"] == 55.0
    assert row["bq_score"] == 70.0
    assert row["val_score"] == 65.0
    assert row["s_score"] == 60.0
    assert row["bq_available"] is True
    assert row["val_available"] is True
    assert row["price"] == 100.0  # _port_row's default Price
    assert row["source"] == "cron"


def test_score_history_t_unavailable_nulls_t_score():
    for flag, expected in ((False, None), (True, 55.0)):
        b = _bundle()
        b["t_available"] = flag
        ctx = _ok_ctx([_port_row("AAPL", gap_to_stop=5.0)], held_data={"AAPL": b})
        row = _run_protective_alerts(ctx)["score_history"][0]
        assert row["t_score"] == expected
        assert row["bq_score"] == 70.0  # independent flag


def test_score_history_val_unavailable_nulls_val_score_not_the_fabricated_50():
    ctx = _ok_ctx([_port_row("AAPL", gap_to_stop=5.0)],
                  held_data={"AAPL": _bundle(val_score=50.0, val_available=False)})
    result = _run_protective_alerts(ctx)
    row = result["score_history"][0]
    assert row["val_score"] is None
    assert row["val_available"] is False
    assert row["bq_score"] == 70.0  # untouched — independent flag


def test_score_history_bq_unavailable_nulls_bq_score_not_the_fabricated_50():
    ctx = _ok_ctx([_port_row("AAPL", gap_to_stop=5.0)],
                  held_data={"AAPL": _bundle(bq_score=50.0, bq_available=False)})
    result = _run_protective_alerts(ctx)
    row = result["score_history"][0]
    assert row["bq_score"] is None
    assert row["bq_available"] is False
    assert row["val_score"] == 65.0  # untouched — independent flag


def test_score_history_zero_headlines_nulls_the_fabricated_sentiment_neutral():
    # analyze_news([]) -> 0.0 -> sentiment_score_0_100(0.0) == 50.0, a
    # fabricated neutral indistinguishable from a real one without the
    # headlines-derived availability check in sentiment_value_or_none.
    ctx = _ok_ctx([_port_row("AAPL", gap_to_stop=5.0)],
                  held_data={"AAPL": _bundle(s_score=50.0, headlines=())})
    result = _run_protective_alerts(ctx)
    row = result["score_history"][0]
    assert row["s_score"] is None


def test_score_history_stale_bundle_produces_no_row_not_a_placeholder():
    ctx = _ok_ctx(
        [_port_row("AAPL", gap_to_stop=5.0)],
        held_data={"AAPL": _bundle(stale_as_of="2026-07-25")},
    )
    result = _run_protective_alerts(ctx)
    assert result["score_history"] == []


def test_score_history_nan_composite_yields_no_row():
    ctx = _ok_ctx([_port_row("AAPL", gap_to_stop=5.0)], held_data={"AAPL": _bundle()})
    ctx["port_df"].loc[0, "Score"] = float("nan")
    result = _run_protective_alerts(ctx)
    assert result["score_history"] == []


def test_score_history_none_composite_yields_no_row():
    ctx = _ok_ctx([_port_row("AAPL", gap_to_stop=5.0)], held_data={"AAPL": _bundle()})
    ctx["port_df"].loc[0, "Score"] = None
    result = _run_protective_alerts(ctx)
    assert result["score_history"] == []


def test_score_history_split_flagged_ticker_still_produces_a_row():
    """The split guard withholds *deterioration* signals for a ticker whose
    stored avg_cost is unreliable (an unaccounted split) -- it must NOT bleed
    into score_history, since none of the four pillars derive from avg_cost.
    Mirrors test_protective_alerts_split_flagged_ticker_excluded_and_disclosed
    but asserts the opposite outcome for this capture.
    """
    ctx = _ok_ctx(
        [{
            "Ticker": "AAA", "Gap to Stop (%)": None, "Shares": 40.0,
            "Avg Cost": 100.0, "Price": 10.0, "Weight (%)": 10.0,
            "P&L (%)": -90.0, "Stop": None, "Stop Type": "Trailing", "Score": 60.0,
        }],
        held_data={"AAA": _bundle()},
    )
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.headless_alert_engine.split_detector.detect_split_adjustment",
               return_value={"split_ratio": 10.0}), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", return_value=[]):
        result = hae.compute_protective_alerts(TODAY)

    assert result["split_withheld"] == ["AAA"]
    assert result["alerts"] == []  # deterioration withheld, as before
    rows = result["score_history"]
    assert len(rows) == 1
    assert rows[0]["ticker"] == "AAA"


# ── compute_morning_picks ─────────────────────────────────────────────────

def _scanner_df(tickers):
    return pd.DataFrame({"Ticker": tickers})


def test_morning_picks_no_scanner_results_short_circuits():
    result = hae.compute_morning_picks(TODAY, scanner_results=None)
    assert result["picks"] == []
    assert "no scanner results" in result["errors"]


def test_morning_picks_empty_scanner_results_short_circuits():
    result = hae.compute_morning_picks(TODAY, scanner_results=pd.DataFrame())
    assert result["picks"] == []


def test_morning_picks_ctx_not_ok_short_circuits():
    with patch("stock_analyzer.headless_alert_engine._build_context",
               return_value={"ok": False, "errors": ["no holdings"]}):
        result = hae.compute_morning_picks(TODAY, scanner_results=_scanner_df(["NVDA"]))
    assert result["picks"] == []
    assert result["errors"] == ["no holdings"]


def _run_morning_picks(sp_pct, brief_overrides=None):
    ctx = {
        "ok": True, "errors": [], "port_df": pd.DataFrame({"Ticker": ["AAPL"], "Market Value": [1000.0]}),
        "held_data": {"AAPL": {}}, "fragility": None, "spy_6mo": None, "spy_1y": None, "vix": None,
        "holdings_df": pd.DataFrame({"Ticker": ["AAPL"]}),
    }
    grow = {"tone": "bull", "new_picks": [{"ticker": "NVDA"}], "sp500_pct": sp_pct,
            "sector_blocked_picks": [], "macro_blocked_picks": [],
            "composite_skipped": [], "composite_unavailable": []}
    grow.update(brief_overrides or {})
    brief = {"grow_today": grow}
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.data.fetch_market_indices",
               return_value=[{"short": "S&P 500", "change_pct": sp_pct},
                             {"short": "NASDAQ", "change_pct": sp_pct}]), \
         patch("stock_analyzer.headless_alert_engine.load_bundle", return_value={}), \
         patch("stock_analyzer.data.curate_news_items", return_value=[]), \
         patch("stock_analyzer.macro_calendar.build_macro_calendar", return_value=[]), \
         patch("stock_analyzer.headless_alert_engine.build_daily_briefing", return_value=brief):
        return hae.compute_morning_picks(TODAY, scanner_results=_scanner_df(["NVDA"]))


def test_morning_picks_bull_tone_uses_composite_buy_bar():
    result = _run_morning_picks(sp_pct=1.0, brief_overrides={"tone": "bull"})
    assert result["diag"]["tone"] == "bull"
    assert result["diag"]["bar"] == hae.COMPOSITE_BUY
    assert result["picks"] == [{"ticker": "NVDA"}]


def test_morning_picks_flat_tone_uses_flat_day_bar():
    result = _run_morning_picks(sp_pct=0.1, brief_overrides={"tone": "flat"})
    assert result["diag"]["bar"] == hae.COMPOSITE_BUY_FLAT_DAY


def test_morning_picks_bear_tone_has_no_bar():
    result = _run_morning_picks(sp_pct=-1.0, brief_overrides={"tone": "bear"})
    assert result["diag"]["bar"] is None


def test_morning_picks_bear_tone_sp500_pct_falls_back_to_market_context():
    """_grow_today's real bear-day early return omits "sp500_pct" entirely (it
    only builds a message string) -- diag must still surface the real S&P
    move via market_context rather than logging it as "n/a" (2026-08-04
    reviewer non-blocking note on the grow_today-unwrap fix)."""
    ctx = {
        "ok": True, "errors": [], "port_df": pd.DataFrame({"Ticker": ["AAPL"], "Market Value": [1000.0]}),
        "held_data": {"AAPL": {}}, "fragility": None, "spy_6mo": None, "spy_1y": None, "vix": None,
        "holdings_df": pd.DataFrame({"Ticker": ["AAPL"]}),
    }
    # Real bear-branch shape: no "sp500_pct" key at all.
    brief = {"grow_today": {"tone": "bear", "new_picks": []}}
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.data.fetch_market_indices",
               return_value=[{"short": "S&P 500", "change_pct": -1.75},
                             {"short": "NASDAQ", "change_pct": -2.1}]), \
         patch("stock_analyzer.headless_alert_engine.load_bundle", return_value={}), \
         patch("stock_analyzer.data.curate_news_items", return_value=[]), \
         patch("stock_analyzer.macro_calendar.build_macro_calendar", return_value=[]), \
         patch("stock_analyzer.headless_alert_engine.build_daily_briefing", return_value=brief):
        result = hae.compute_morning_picks(TODAY, scanner_results=_scanner_df(["NVDA"]))
    assert result["diag"]["sp500_pct"] == -1.75


def test_morning_picks_diag_counts_blocked_lists():
    result = _run_morning_picks(sp_pct=1.0, brief_overrides={
        "sector_blocked_picks": [{"ticker": "X"}],
        "macro_blocked_picks": [{"ticker": "Y"}, {"ticker": "Z"}],
    })
    assert result["diag"]["sector_blocked"] == 1
    assert result["diag"]["macro_blocked"] == 2


def test_morning_picks_market_tone_fetch_failure_falls_back_to_flat():
    ctx = {
        "ok": True, "errors": [], "port_df": pd.DataFrame({"Ticker": ["AAPL"], "Market Value": [1000.0]}),
        "held_data": {"AAPL": {}}, "fragility": None, "spy_6mo": None, "spy_1y": None, "vix": None,
        "holdings_df": pd.DataFrame({"Ticker": ["AAPL"]}),
    }
    brief = {"grow_today": {"tone": "flat", "new_picks": [], "sp500_pct": 0.0}}
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.data.fetch_market_indices", side_effect=RuntimeError("down")), \
         patch("stock_analyzer.headless_alert_engine.load_bundle", return_value={}), \
         patch("stock_analyzer.data.curate_news_items", return_value=[]), \
         patch("stock_analyzer.macro_calendar.build_macro_calendar", return_value=[]), \
         patch("stock_analyzer.headless_alert_engine.build_daily_briefing", return_value=brief):
        result = hae.compute_morning_picks(TODAY, scanner_results=_scanner_df(["NVDA"]))
    assert any("market tone fetch failed" in e for e in result["errors"])


def test_morning_picks_build_daily_briefing_exception_returns_empty():
    ctx = {
        "ok": True, "errors": [], "port_df": pd.DataFrame({"Ticker": ["AAPL"], "Market Value": [1000.0]}),
        "held_data": {"AAPL": {}}, "fragility": None, "spy_6mo": None, "spy_1y": None, "vix": None,
        "holdings_df": pd.DataFrame({"Ticker": ["AAPL"]}),
    }
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.data.fetch_market_indices", return_value=[]), \
         patch("stock_analyzer.headless_alert_engine.load_bundle", return_value={}), \
         patch("stock_analyzer.data.curate_news_items", return_value=[]), \
         patch("stock_analyzer.macro_calendar.build_macro_calendar", return_value=[]), \
         patch("stock_analyzer.headless_alert_engine.build_daily_briefing",
               side_effect=RuntimeError("boom")):
        result = hae.compute_morning_picks(TODAY, scanner_results=_scanner_df(["NVDA"]))
    assert result["picks"] == []
    assert any("build_daily_briefing failed" in e for e in result["errors"])


# ── compute_morning_picks — sold-today parity (2026-10-11 audit B-H1) ──────
# build_daily_briefing builds its sold-today set from `trades_df` and unions it
# into `_act_blocked`, so a name sold this morning cannot come back as a new
# pick. The app always passed trades_df; this cron call never did, so the
# EMAILED buy-list could say "#1 ENTRY TODAY: buy X" for a name sold at 09:35.
# The suppression itself is already covered on the briefing side
# (test_daily_briefing.py::test_build_daily_briefing_sold_today_suppressed_via_
# trades_df and siblings) -- the defect was purely that the cron never wired the
# input through, so these tests pin the wiring and the class.

def _morning_picks_brief_mock(ctx):
    """Run compute_morning_picks against `ctx` with build_daily_briefing
    replaced by a MagicMock, and return that mock so a test can read the
    exact kwargs the cron passed. Same I/O patch set as _run_morning_picks."""
    brief = {"grow_today": {"tone": "bull", "new_picks": [], "sp500_pct": 0.5,
                            "sector_blocked_picks": [], "macro_blocked_picks": [],
                            "composite_skipped": [], "composite_unavailable": []}}
    mock_bdb = MagicMock(return_value=brief)
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.data.fetch_market_indices",
               return_value=[{"short": "S&P 500", "change_pct": 0.5},
                             {"short": "NASDAQ", "change_pct": 0.5}]), \
         patch("stock_analyzer.headless_alert_engine.load_bundle", return_value={}), \
         patch("stock_analyzer.data.curate_news_items", return_value=[]), \
         patch("stock_analyzer.macro_calendar.build_macro_calendar", return_value=[]), \
         patch("stock_analyzer.headless_alert_engine.build_daily_briefing", mock_bdb):
        hae.compute_morning_picks(TODAY, scanner_results=_scanner_df(["NVDA"]))
    return mock_bdb


def _base_picks_ctx(trades_df):
    return {
        "ok": True, "errors": [], "port_df": pd.DataFrame({"Ticker": ["AAPL"], "Market Value": [1000.0]}),
        "held_data": {"AAPL": {}}, "fragility": None, "spy_6mo": None, "spy_1y": None, "vix": None,
        "holdings_df": pd.DataFrame({"Ticker": ["AAPL"]}),
        "trades_df": trades_df,
    }


def test_morning_picks_passes_ctx_trades_df_through_to_the_brief():
    # The SAME object must arrive -- identity, not equality, so a test can't be
    # satisfied by some other frame that merely happens to compare equal.
    trades = pd.DataFrame({"ticker": ["NVDA"], "action": ["SELL"],
                           "traded_at": ["2026-07-27T13:35:00+00:00"]})
    mock_bdb = _morning_picks_brief_mock(_base_picks_ctx(trades))
    assert mock_bdb.call_count == 1
    assert "trades_df" in mock_bdb.call_args.kwargs, (
        "the cron's build_daily_briefing call dropped trades_df -- its "
        "sold-today block will never run on the emailed buy-list"
    )
    assert mock_bdb.call_args.kwargs["trades_df"] is trades


def test_morning_picks_passes_none_trades_df_through_unchanged():
    # A ctx whose trades load failed carries trades_df=None. That must reach the
    # brief as None -- never be swapped for an empty frame or dropped -- since
    # None is the documented "no history" input on the app side too.
    mock_bdb = _morning_picks_brief_mock(_base_picks_ctx(None))
    assert "trades_df" in mock_bdb.call_args.kwargs
    assert mock_bdb.call_args.kwargs["trades_df"] is None


# Kwargs the APP passes to build_daily_briefing that the CRON deliberately does
# not, each with the reason it cannot change what the cron emails. The test
# below asserts the app-only set EQUALS this exactly, so adding a new kwarg to
# the app's call forces a decision: wire it into the cron too, or justify it
# here. B-H1 (a missing trades_df) was one instance of what this catches.
#
# Be precise about the limit: this is kwarg-NAME parity only. Two calls can pass
# the same name with different VALUES and pass this test. Known value gaps the
# 2026-10-11 B-H1 review traced: the cron passes risk_recs=[] / alert_list=[] /
# movers=[] (the first two only affect HELD names so cannot change a new pick;
# movers=[] only yields fewer picks, the cautious direction), and the cron
# builds news from scanner bundles where the app uses its sidebar news -- that
# one CAN differ on a pick (audit B-M7). Name parity is necessary, not sufficient.
_APP_ONLY_BRIEF_KWARGS = {
    # G-25 / G-26 pause ADD-TO-WINNER suggestions for HELD names. The cron emails
    # only new_picks (never add-to-winner), so these cannot change the email.
    # (They do mean cron-sourced gate-ledger rows never record G-25/G-26 -- a
    # known Low in docs/reviews/2026-10-11-review.md, not an email defect.)
    "cluster_add_blocks",
    "pair_add_blocks",
    # CorrYoung C3b / C4 (2026-11-25): only feeds _add_block_gate's CORR_UNMEASURED
    # hold on ADD-TO-WINNER suggestions (a thin-sample pause or a holding left out
    # of the correlation matrix). The cron emails only new_picks, so it cannot
    # change the email; None (the cron) leaves the Brief byte-identical.
    "corr_coverage",
    # Disclosure-only: echoed into grow_today["corr_unchecked"] for a caption.
    "corr_unchecked",
    # Entry-holds Batch A1 (CorrNoneProceeds): True arms the hold on an ADD-TO-WINNER whose
    # G-26 / G-25 map the app built and came back None. The cron never builds those maps
    # (its None means "not wired", not "failed") and emails only new_picks, so it must stay
    # False there: it cannot change the email.
    "corr_gate_wired",
    # StopBreachNextOpenInSession: the clock a stop-breach card's sell timing is decided at
    # (the app passes its memo-signature clock; the cron reads the real clock by default). It
    # only words the Act Today stop-breach card; the cron emails only new_picks, so it
    # cannot change the email.
    "now_et",
    # XcheckStraddleStop S2b (2026-12-30): held stops whose two price sources disagree around them,
    # read from the app's own stamped cross-check (the cron never cross-checks held names). It
    # only changes Act Today's stop cards, the review list and the add pause on HELD names; the
    # cron emails only new_picks (never a held name), so it cannot change the email; None (the
    # cron) leaves the Brief byte-identical. The email's own stop alerts judge the history close
    # with no cross-check: register row EmailStopDisputeParity (H, lane B).
    "stop_disputes",
    # (ClusterWeightUncapped C3 removed "group_read" from this set: the cron passes its own
    # correlated-group read, pinned in tests/test_group_cap_c2a.py and test_group_cap_c3.py.)
    # F-226 personalized-discovery badge (personalized_match); display only.
    "winner_profile",
    # Disclosure-only (news-feed-restore 3b): adds a `news_feed_disclosure` key
    # for the Home banner; read by no gate. The cron alerts on an outage itself
    # via news_feed.outage_failure.
    "news_feed",
    # Beta-gate C3 (ScanCacheAnyAge): the app's saved scan can be an older session's,
    # so Home passes scan_freshness.decide. The cron needs no copy: the 09:45 scan
    # lane scans fresh after its post-open guard (_run_scan), and the intraday lane
    # refuses a cache that scan_freshness.decide does not call fresh before it
    # builds anything (_run_intraday; `force` is the manual bypass).
    "scan_state",
    # (R5 C4, 2026-12-09: "split_flagged" left this set. The cron now passes the set its
    # own _build_context computes, the HeadlessBriefSplit fix.)
    # Sell-check 3C C2b (ConcTrimsRiskNone, F-333): the concentration-only list Home
    # builds while portfolio risk is unmeasured. build_daily_briefing reads it only when
    # risk_recs is None; the cron passes risk_recs=[] (headless_alert_engine ~1007), so
    # it would be ignored there, and Grow Today's _trim_targets reads only beta / sharpe
    # recs, so it cannot change the new_picks email. (The cron emails never carry the
    # cap cards at all: a known plan finding, cron_runner ~2797.)
    "concentration_recs",
    # (1b) SellInputsNotice C3: the four sell inputs Home read (manual stops unread, holdings with
    # no stop, unpriced holdings, a stale 6-month S&P 500 frame), echoed as the result key
    # `sell_inputs` for the "not an all-clear" lines. The cron doesn't build these inputs (unread
    # manual stops and unpriced holdings are already lane failures there, a holding with no stop
    # is a footer line; the stale 6-month S&P 500 footer lands in (1b) C4), and every kind is display-only: no
    # card, size or arming reads it, so it cannot change what the cron emails.
    "sell_inputs",
}


def _brief_call_kwargs(path):
    import ast
    from pathlib import Path
    from tests._ast_cache import shared_tree  # shared parse; app.py is ~15s+ per parse
    calls = []
    for node in ast.walk(shared_tree(Path(__file__).resolve().parents[1] / path)):
        if isinstance(node, ast.Call):
            f = node.func
            name = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else None)
            if name == "build_daily_briefing":
                calls.append({kw.arg for kw in node.keywords})
    return calls


def test_cron_and_app_build_daily_briefing_kwargs_stay_in_parity():
    app_calls = _brief_call_kwargs("app.py")
    cron_calls = _brief_call_kwargs("stock_analyzer/headless_alert_engine.py")
    assert app_calls, "found no build_daily_briefing call in app.py"
    assert len(cron_calls) == 1, (
        f"expected exactly one cron build_daily_briefing call, found {len(cron_calls)}"
    )
    app_kwargs = set().union(*app_calls)
    app_only = app_kwargs - cron_calls[0]
    assert app_only == _APP_ONLY_BRIEF_KWARGS, (
        f"app-only kwargs drifted. Unexpected: {sorted(app_only - _APP_ONLY_BRIEF_KWARGS)}; "
        f"no longer app-only: {sorted(_APP_ONLY_BRIEF_KWARGS - app_only)}. Wire a new "
        "kwarg into the cron call, or add it to _APP_ONLY_BRIEF_KWARGS WITH the "
        "reason it cannot change what the cron emails."
    )
    # trades_df specifically must never drift back into the app-only set.
    assert "trades_df" in cron_calls[0]


# ── compute_morning_picks — book_drift (F-252 follow-up, 2026-08-24) ────────
# The emailed picks' suggested sizes are computed from `portfolio_value`,
# which can silently disagree with the broker. Unlike the interactive app,
# the email carries no drift banner today -- these tests cover the new
# headless call site that computes one via broker_sync.decide_drift_banner.

def _run_morning_picks_with_drift(holdings_df=None, trades_df=None,
                                   snapshot=None, snapshot_side_effect=None,
                                   decide_drift_return=None):
    ctx = {
        "ok": True, "errors": [], "port_df": pd.DataFrame({"Ticker": ["AAPL"], "Market Value": [1000.0]}),
        "held_data": {"AAPL": {}}, "fragility": None, "spy_6mo": None, "spy_1y": None, "vix": None,
        # Default to a realistic non-None holdings_df (the D-G held-ticker set
        # is now built from this, not held_data.keys()) -- only the one test
        # that explicitly asserts on the raw object passed to decide_drift_
        # banner supplies its own.
        "holdings_df": holdings_df if holdings_df is not None else pd.DataFrame({"Ticker": ["AAPL"]}),
        "trades_df": trades_df,
    }
    brief = {"grow_today": {"tone": "bull", "new_picks": [{"ticker": "NVDA"}], "sp500_pct": 1.0,
                            "sector_blocked_picks": [], "macro_blocked_picks": [],
                            "composite_skipped": [], "composite_unavailable": []}}
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.data.fetch_market_indices", return_value=[]), \
         patch("stock_analyzer.headless_alert_engine.load_bundle", return_value={}), \
         patch("stock_analyzer.data.curate_news_items", return_value=[]), \
         patch("stock_analyzer.macro_calendar.build_macro_calendar", return_value=[]), \
         patch("stock_analyzer.headless_alert_engine.build_daily_briefing", return_value=brief), \
         patch("stock_analyzer.headless_alert_engine.db.load_broker_position_snapshot",
               return_value=snapshot, side_effect=snapshot_side_effect) as _mock_snap, \
         patch("stock_analyzer.headless_alert_engine.broker_sync.decide_drift_banner",
               return_value=decide_drift_return) as _mock_decide:
        result = hae.compute_morning_picks(TODAY, scanner_results=_scanner_df(["NVDA"]))
    return result, _mock_snap, _mock_decide


def test_morning_picks_book_drift_none_when_no_broker_snapshot():
    """No SnapTrade capture yet (or not configured) -> book_drift stays None,
    the fail-safe direction for a push surface, not 'no drift'."""
    result, _, mock_decide = _run_morning_picks_with_drift(snapshot=None)
    assert result["book_drift"] is None
    mock_decide.assert_not_called()   # no snapshot -> nothing to diff


def test_morning_picks_book_drift_computed_when_snapshot_present():
    result, _, mock_decide = _run_morning_picks_with_drift(
        snapshot={"positions": {"AAPL": 10}, "captured_at": "2026-07-27T12:00:00+00:00"},
        decide_drift_return={"state": "drift", "impact": {"overstated": 500.0}},
    )
    assert result["book_drift"]["state"] == "drift"
    mock_decide.assert_called_once()


def test_morning_picks_book_drift_uses_raw_holdings_df_not_port_df():
    """The exact trap this feature exists to avoid: diffing the int()-truncated
    port_df instead of the raw holdings_df fabricates a permanent phantom
    drift on any fractional broker lot. Assert the call site passes ctx's raw
    holdings_df object, not ctx's port_df."""
    _raw_holdings = pd.DataFrame({"Ticker": ["AAPL"], "Shares": [10.5]})
    result, _, mock_decide = _run_morning_picks_with_drift(
        holdings_df=_raw_holdings,
        snapshot={"positions": {"AAPL": 10.5}, "captured_at": "2026-07-27T12:00:00+00:00"},
        decide_drift_return={"state": "none"},
    )
    _, called_holdings_df = mock_decide.call_args[0][:2]
    assert called_holdings_df is _raw_holdings


def test_morning_picks_book_drift_failure_isolated_from_picks():
    """A SnapTrade/DB fault computing book_drift must never abort pick
    computation or the email -- picks still flow through, book_drift is None."""
    result, _, _ = _run_morning_picks_with_drift(
        snapshot_side_effect=RuntimeError("SnapTrade unreachable"),
    )
    assert result["book_drift"] is None
    assert result["picks"] == [{"ticker": "NVDA"}]


# ── compute_morning_picks — net_capital threading (F-255, 2026-08-25) ──────
# This module resolves the SAME margin.resolve_net_capital the interactive app
# uses (from db.load_account_cash_or_none + the ctx's gross portfolio_value) and must
# pass the result straight through to build_daily_briefing so the emailed
# buy-list respects the SEPARATE net-capital cap too. Only the passthrough is
# tested here -- resolve_net_capital's own logic is already fully covered in
# tests/test_margin.py.

def _run_morning_picks_capturing_bdb(account_cash_rec={}, load_account_cash_side_effect=None):
    ctx = {
        "ok": True, "errors": [], "port_df": pd.DataFrame({"Ticker": ["AAPL"], "Market Value": [1000.0]}),
        "held_data": {"AAPL": {}}, "fragility": None, "spy_6mo": None, "spy_1y": None, "vix": None,
        "holdings_df": pd.DataFrame({"Ticker": ["AAPL"]}),
    }
    brief = {"grow_today": {"tone": "bull", "new_picks": [], "sp500_pct": 1.0,
                            "sector_blocked_picks": [], "macro_blocked_picks": [],
                            "composite_skipped": [], "composite_unavailable": []}}
    mock_bdb = MagicMock(return_value=brief)
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.data.fetch_market_indices", return_value=[]), \
         patch("stock_analyzer.headless_alert_engine.load_bundle", return_value={}), \
         patch("stock_analyzer.data.curate_news_items", return_value=[]), \
         patch("stock_analyzer.macro_calendar.build_macro_calendar", return_value=[]), \
         patch("stock_analyzer.headless_alert_engine.db.load_account_cash_or_none",
               return_value=account_cash_rec, side_effect=load_account_cash_side_effect), \
         patch("stock_analyzer.headless_alert_engine.build_daily_briefing", mock_bdb):
        hae.compute_morning_picks(TODAY, scanner_results=_scanner_df(["NVDA"]))
    return mock_bdb


def test_morning_picks_net_capital_none_when_no_account_cash_record():
    """No manually-entered cash record -> resolve_net_capital returns
    (None, 'unlevered'); build_daily_briefing must receive net_capital=None,
    the byte-identical-to-pre-F-255 default."""
    mock_bdb = _run_morning_picks_capturing_bdb(account_cash_rec={})  # {} = read fine, no row
    assert mock_bdb.call_args.kwargs["net_capital"] is None


def test_morning_picks_net_capital_threaded_when_levered_and_fresh():
    """A fresh, levered cash record resolves to gross_book + cash_balance and
    that exact value must reach build_daily_briefing's net_capital kwarg."""
    from datetime import datetime, timezone
    _acct = {
        "cash_balance": -400.0,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    mock_bdb = _run_morning_picks_capturing_bdb(account_cash_rec=_acct)
    # ctx's port_df Market Value sums to 1000.0 (the gross book); a fresh -400
    # debit resolves to net_capital = 1000.0 - 400.0 = 600.0.
    assert mock_bdb.call_args.kwargs["net_capital"] == 600.0


def test_morning_picks_net_capital_none_when_unlevered():
    """A cash record with a non-negative balance is not a margin debit --
    resolve_net_capital returns (None, 'unlevered') and the cap stays inert."""
    from datetime import datetime, timezone
    _acct = {"cash_balance": 500.0, "updated_at": datetime.now(timezone.utc).isoformat()}
    mock_bdb = _run_morning_picks_capturing_bdb(account_cash_rec=_acct)
    assert mock_bdb.call_args.kwargs["net_capital"] is None


def test_morning_picks_net_capital_none_on_load_account_cash_failure():
    """A DB fault resolving account cash must never abort pick computation --
    net_capital degrades to None (cap inert), matching the fail-safe posture
    of every other optional input in this function."""
    mock_bdb = _run_morning_picks_capturing_bdb(
        load_account_cash_side_effect=RuntimeError("db down"),
    )
    assert mock_bdb.call_args.kwargs["net_capital"] is None


# ── compute_morning_picks — ETF held-ticker set (ETF-support Phase 2b, ─────
# Opus-review follow-up) ─────────────────────────────────────────────────────
# The D-G same-index-duplicate screen-out must be built from the RAW
# holdings list (ctx["holdings_df"]), never held_data.keys() -- held_data
# only contains tickers whose price bundle load SUCCEEDED (_build_context
# silently drops a bundle-load failure). A held ticker whose bundle fails to
# load must still correctly trigger D-G screen-out for its group siblings.

def test_morning_picks_etf_dg_screen_out_survives_held_bundle_load_failure():
    ctx = {
        "ok": True, "errors": [],
        "port_df": pd.DataFrame({"Ticker": [], "Market Value": []}),
        "held_data": {},   # SPY's bundle load failed -- empty, even though SPY is held
        "fragility": None, "spy_6mo": None, "spy_1y": None, "vix": None,
        "holdings_df": pd.DataFrame({"Ticker": ["SPY"]}),   # the RAW, true holdings
    }
    mock_bdb = MagicMock(return_value={"grow_today": {
        "tone": "bull", "new_picks": [], "sp500_pct": 1.0,
        "sector_blocked_picks": [], "macro_blocked_picks": [],
        "composite_skipped": [], "composite_unavailable": [],
    }})
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.data.fetch_market_indices", return_value=[]), \
         patch("stock_analyzer.headless_alert_engine.load_bundle", return_value={}), \
         patch("stock_analyzer.data.curate_news_items", return_value=[]), \
         patch("stock_analyzer.macro_calendar.build_macro_calendar", return_value=[]), \
         patch("stock_analyzer.reference_data.resolve_universe_or_none",
               return_value=({"Broad Market": ["SPY", "VOO"]}, "2026-01-01", None)), \
         patch("stock_analyzer.headless_alert_engine.build_daily_briefing", mock_bdb):
        hae.compute_morning_picks(TODAY, scanner_results=_scanner_df(["NVDA"]))
    etf_candidates = mock_bdb.call_args.kwargs["etf_candidates"]
    assert etf_candidates is not None
    voo = next((c for c in etf_candidates if c.get("ticker") == "VOO"), None)
    assert voo is not None
    assert voo.get("kind") == "held_group"
    assert "SPY" in voo.get("reason", "")
    # SPY itself (the held member) must NOT appear as a candidate at all.
    assert not any(c.get("ticker") == "SPY" for c in etf_candidates)


# ── compute_eod ────────────────────────────────────────────────────────────

def test_compute_eod_ctx_not_ok_short_circuits():
    with patch("stock_analyzer.headless_alert_engine._build_context",
               return_value={"ok": False, "errors": ["no holdings"]}):
        result = hae.compute_eod(TODAY)
    assert result["snapshot_rows"] == []
    assert result["pullback"] is None
    assert result["errors"] == ["no holdings"]


def test_compute_eod_snapshot_rows_filters_invalid_price_or_shares():
    ctx = {
        "ok": True, "errors": [],
        "port_df": pd.DataFrame([
            {"Ticker": "AAPL", "Price": 200.0, "Shares": 10},
            {"Ticker": "ZERO", "Price": 0.0, "Shares": 5},
            {"Ticker": "NOSHARES", "Price": 50.0, "Shares": 0},
            {"Ticker": "NONE", "Price": None, "Shares": 5},
        ]),
        "held_data": {}, "fragility": None, "spy_6mo": None,
    }
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx):
        result = hae.compute_eod(TODAY)
    assert result["snapshot_rows"] == [{"ticker": "AAPL", "shares": 10.0, "close_price": 200.0}]


def test_compute_eod_attaches_pullback_reading():
    ctx = {
        "ok": True, "errors": [],
        "port_df": pd.DataFrame([{"Ticker": "AAPL", "Price": 200.0, "Shares": 10}]),
        "held_data": {}, "fragility": {"mult": 1.2, "severity": "elevated", "exposed": []},
        "spy_6mo": _spy([100.0, 95.0]),
    }
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx):
        result = hae.compute_eod(TODAY, pullback_threshold=-3.0)
    assert result["pullback"]["index_pct"] == -5.0
    assert result["pullback"]["severity"] == "elevated"


def test_compute_eod_pullback_none_on_calm_market():
    ctx = {
        "ok": True, "errors": [],
        "port_df": pd.DataFrame([{"Ticker": "AAPL", "Price": 200.0, "Shares": 10}]),
        "held_data": {}, "fragility": None,
        "spy_6mo": _spy([100.0, 100.5]),
    }
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx):
        result = hae.compute_eod(TODAY, pullback_threshold=-3.0)
    assert result["pullback"] is None


def test_compute_eod_held_tickers_mirrors_build_context_not_held_data():
    """compute_eod's own "held_tickers" key must carry _build_context's raw
    list through unchanged -- deliberately NOT derived from held_data's keys
    (held_data has already lost a ticker whose bundle failed). Constructed so
    the two genuinely differ, otherwise this test proves nothing."""
    ctx = {
        "ok": True, "errors": [],
        "port_df": pd.DataFrame([{"Ticker": "AAPL", "Price": 200.0, "Shares": 10}]),
        "held_data": {"AAPL": {}},   # missing "BAD" -- its bundle failed
        "held_tickers": ["AAPL", "BAD"],
        "fragility": None, "spy_6mo": None,
    }
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx):
        result = hae.compute_eod(TODAY)
    assert result["held_tickers"] == ["AAPL", "BAD"]
    assert list(result["held_data"].keys()) == ["AAPL"]


# ── compute_watchlist_entries: sector_gate_context parity (Hole 1 fix, ───────
# sector_gate_spec.md, 2026-09-30) ────────────────────────────────────────────
# The cron lane used to sum the RAW provider sector label (bundle["sector"])
# against port_df["Sector"], which is curated via portfolio.resolve_sector —
# so a curated-mapped ticker's weight landed in the wrong bucket and the hard
# >= SECTOR_CEILING downgrade could never fire. Both tests below pass `ctx`
# directly (compute_watchlist_entries' own documented short-circuit) so only
# the per-ticker loop itself is exercised, not a real _build_context.

_MAPPED_TICKER = "NVDA"       # real TICKER_SECTORS -> "Semiconductors" mapping
_MAPPED_SECTOR = "Semiconductors"


def _watchlist_bundle(**overrides):
    base = {
        "total": 80.0, "rec": {"label": "Strong Buy"}, "current_price": 100.0,
        "entry_lo": 95.0, "entry_hi": 100.0, "stop": 90.0,
        "targets": {"base": 130.0}, "earnings": None,
        # Raw PROVIDER label -- deliberately NOT the curated "Semiconductors"
        # bucket. The pre-fix code summed THIS against port_df["Sector"].
        "sector": "Technology",
        "fundamentals_available": True, "val_available": True,
        # B3 (entry timing C1): a calm 60-bar frame (price stretch ~0) so the wired stretch check
        # clears; a bundle with no `df` is held as `stretch_unread`, by design
        "df": pd.DataFrame(
            {"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0},
            index=pd.bdate_range(end=TODAY - timedelta(days=1), periods=60)),
    }
    base.update(overrides)
    return base


@contextlib.contextmanager
def _prior_day_reads(prior_recs):
    with patch("stock_analyzer.headless_alert_engine.db.load_recommendations_or_none",
               return_value=prior_recs if prior_recs is not None else pd.DataFrame()), \
         patch("stock_analyzer.headless_alert_engine.db.load_budget_allocations_or_none",
               side_effect=lambda day: {}):
        yield


def _watchlist_patches(bundle, *, exit_signals=None, prior_recs=None, save_side_effect=None):
    return [
        patch("stock_analyzer.headless_alert_engine.db.load_holdings_or_none",
              return_value=pd.DataFrame({"Ticker": []})),
        # Readable, empty trade log: the sold-today check (2026-10-11 audit
        # follow-up) fails CLOSED on None, so it must be stubbed explicitly.
        patch("stock_analyzer.headless_alert_engine.db.load_trades_or_none",
              return_value=pd.DataFrame()),
        patch("stock_analyzer.headless_alert_engine.fetch_risk_free_rate", return_value=0.045),
        patch("stock_analyzer.headless_alert_engine.load_bundle", return_value=bundle),
        patch("stock_analyzer.headless_alert_engine.db.load_exit_signals_or_none",
              return_value=exit_signals if exit_signals is not None else pd.DataFrame()),
        # D-B reads the prior day's recs AND its allocations (a day-aware, readable-and-empty fake):
        # one entry here keeps the callers' positional `patches[0..6]` indexing intact.
        _prior_day_reads(prior_recs),
        patch("stock_analyzer.headless_alert_engine.db.save_recommendations",
              side_effect=save_side_effect) if save_side_effect else
        patch("stock_analyzer.headless_alert_engine.db.save_recommendations",
              return_value={"error": None}),
    ]


def test_compute_watchlist_entries_mapped_semis_at_ceiling_absent_from_qualifying_and_email():
    """A curated-mapped ticker whose curated sector is already AT the hard
    ceiling must be downgraded to NEAR_ENTRY -- absent from both the
    enter_now capture ('qualifying') and the emailed 'entries' list."""
    port_df = pd.DataFrame([{
        "Ticker": "HELD1", "Sector": _MAPPED_SECTOR,
        "Weight (%)": 40.0, "Gate Weight (%)": 40.0, "Market Value": 40000.0,
    }])
    ctx = {"ok": True, "errors": [], "port_df": port_df,
           "spy_6mo": None, "port_risk": {"beta": 1.0}}
    bundle = _watchlist_bundle()
    captured_rows: list = []

    def _fake_save(rows):
        captured_rows.extend(rows)
        return {"error": None}

    patches = _watchlist_patches(bundle, save_side_effect=_fake_save)
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
        result = hae.compute_watchlist_entries(today=TODAY, watchlist=[_MAPPED_TICKER], ctx=ctx)

    assert result["entries"] == []
    assert captured_rows == []


def test_compute_watchlist_entries_enter_now_capture_uses_curated_sector():
    """build_enter_now_rows must receive the CURATED sector (sector_map keyed
    from sector_gate_context's resolved value), never the raw provider label
    that was previously stored."""
    port_df = pd.DataFrame([{
        "Ticker": "HELD1", "Sector": "Healthcare",
        "Weight (%)": 2.0, "Gate Weight (%)": 2.0, "Market Value": 2000.0,
    }])
    ctx = {"ok": True, "errors": [], "port_df": port_df,
           "spy_6mo": None, "port_risk": {"beta": 1.0}}
    bundle = _watchlist_bundle()
    captured_rows: list = []

    def _fake_save(rows):
        captured_rows.extend(rows)
        return {"error": None}

    patches = _watchlist_patches(bundle, save_side_effect=_fake_save)
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
        result = hae.compute_watchlist_entries(today=TODAY, watchlist=[_MAPPED_TICKER], ctx=ctx)

    assert len(result["entries"]) == 1
    assert result["entries"][0]["ticker"] == _MAPPED_TICKER
    assert captured_rows, "expected an enter_now capture row"
    assert captured_rows[0]["sector"] == _MAPPED_SECTOR
    assert captured_rows[0]["sector"] != "Technology"  # the raw provider label


def test_compute_watchlist_entries_app_cron_parity_same_helper_same_ctx():
    """App (app.py) and cron (this module) must classify a ticker identically
    because both call sector_fit.sector_gate_context -- verified here by
    calling the helper directly with the SAME inputs the cron loop builds and
    confirming it matches what the loop actually used for its gate decision."""
    from stock_analyzer.sector_fit import sector_gate_context
    # the fit reads the raw market-value share of the frame (RiskAdvisorElevatedVsRoom), so the
    # book carries the rest of itself as an Other row
    port_df = pd.DataFrame([
        {"Ticker": "HELD1", "Sector": _MAPPED_SECTOR,
         "Weight (%)": 40.0, "Gate Weight (%)": 40.0, "Market Value": 40000.0},
        {"Ticker": "HELD2", "Sector": "Other",
         "Weight (%)": 60.0, "Gate Weight (%)": 60.0, "Market Value": 60000.0},
    ])
    direct_ctx = sector_gate_context(_MAPPED_TICKER, "Technology", port_df)
    assert direct_ctx["sector"] == _MAPPED_SECTOR
    assert direct_ctx["classified"] is True
    assert direct_ctx["label_source"] == "curated"
    assert direct_ctx["weight_pct"] == 40.0

    ctx = {"ok": True, "errors": [], "port_df": port_df,
           "spy_6mo": None, "port_risk": {"beta": 1.0}}
    bundle = _watchlist_bundle()
    patches = _watchlist_patches(bundle)
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
        result = hae.compute_watchlist_entries(today=TODAY, watchlist=[_MAPPED_TICKER], ctx=ctx)

    # Same hard-breach outcome the directly-computed context predicts.
    assert result["entries"] == []


def test_compute_eod_gross_book_uses_raw_shares_not_truncated_rows():
    """2026-10-12: build_portfolio_df stores int(shares) but Market Value is
    price x RAW shares. compute_eod must report the true book (the same total
    the live app uses) while snapshot_rows keeps the truncated P&L baseline."""
    ctx = {
        "ok": True, "errors": [],
        "port_df": pd.DataFrame([
            {"Ticker": "AAPL", "Price": 200.0, "Shares": 10, "Shares Exact": 10.6,
             "Market Value": 2120.0},   # 10.6 sh
            {"Ticker": "BKNG", "Price": 4800.0, "Shares": 0, "Shares Exact": 0.4,
             "Market Value": 1920.0},   # 0.4 sh
        ]),
        "held_data": {}, "fragility": None, "spy_6mo": None,
    }
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx):
        result = hae.compute_eod(TODAY)
    assert result["gross_book"] == 4040.0
    # The P&L baseline is deliberately unchanged (daily_pnl relies on it).
    assert result["snapshot_rows"] == [{"ticker": "AAPL", "shares": 10.0, "close_price": 200.0}]


def test_compute_eod_gross_book_is_none_when_no_book_and_no_market_value():
    # No Ticker/Price columns -> no book can be built, and no Market Value
    # fallback either (N1: the book sum is the primary path now).
    ctx = {"ok": True, "errors": [],
           "port_df": pd.DataFrame([{"Shares": 10}]),
           "held_data": {}, "fragility": None, "spy_6mo": None}
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx):
        result = hae.compute_eod(TODAY)
    assert result["gross_book"] is None


def test_compute_eod_all_nan_market_value_is_none_not_a_zero_book():
    """Second line of defence (review 2026-10-12): an all-NaN Market Value must
    report None (fall back), never 0.0 -- compute_account_snapshot accepts 0.0
    as a real value and would record a fabricated empty book."""
    ctx = {"ok": True, "errors": [],
           "port_df": pd.DataFrame([{"Ticker": "AAPL", "Price": float("nan"), "Shares": 10,
                                     "Market Value": float("nan")}]),
           "held_data": {}, "fragility": None, "spy_6mo": None}
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx):
        result = hae.compute_eod(TODAY)
    assert result["gross_book"] is None


def test_compute_eod_mixed_nan_market_value_skips_the_nan_row():
    """skipna is intended: a NaN-priced holding is caught upstream by the EOD
    lane's partial-outage guard (3A'), which skips the account row before an
    understated gross_book could be written."""
    ctx = {"ok": True, "errors": [],
           "port_df": pd.DataFrame([
               {"Ticker": "AAPL", "Price": 200.0, "Shares": 10, "Market Value": 2000.0},
               {"Ticker": "BAD", "Price": float("nan"), "Shares": 5, "Market Value": float("nan")}]),
           "held_data": {}, "fragility": None, "spy_6mo": None}
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx):
        result = hae.compute_eod(TODAY)
    assert result["gross_book"] == 2000.0


# ── IndexDayChangeSiblings: the EOD pullback is a ONE-session move on tonight's bar ────────

def _spy_days(days, closes, tz="America/New_York"):
    idx = pd.DatetimeIndex([pd.Timestamp(d) for d in days])
    return pd.DataFrame({"Close": closes}, index=idx.tz_localize(tz) if tz else idx)


_FRAG = {"mult": 1.5, "severity": "high", "exposed": ["OKTA"]}


@pytest.mark.parametrize("days, today, state", [
    # H: Tue 12-22, tonight's bar present -> reads
    (["2026-12-21", "2026-12-22"], date(2026, 12, 22), "fired"),
    # H+2 Thu 12-24 08:00 run: the last bar is still 12-23 -> tonight's bar isn't there
    (["2026-12-18", "2026-12-21", "2026-12-23"], date(2026, 12, 24), "unread"),
    # H+2 with the 12-24 bar: pair 12-23 -> 12-24 is one session -> reads
    (["2026-12-23", "2026-12-24"], date(2026, 12, 24), "fired"),
    # Sunday 12-20 forced run: expected session is Fri 12-18
    (["2026-12-17", "2026-12-18"], date(2026, 12, 20), "fired"),
    # Fri 12-25 holiday run: expected session is Thu 12-24 (half day)
    (["2026-12-23", "2026-12-24"], date(2026, 12, 25), "fired"),
    # Fri 2027-01-15 -> Tue 2027-01-19 (MLK Monday, no bar) is one session
    (["2027-01-15", "2027-01-19"], date(2027, 1, 19), "fired"),
    # DST: Fri 2027-03-12 -> Mon 2027-03-15 and Fri 2027-11-05 -> Mon 2027-11-08, ET-midnight bars
    (["2027-03-12", "2027-03-15"], date(2027, 3, 15), "fired"),
    (["2027-11-05", "2027-11-08"], date(2027, 11, 8), "fired"),
])
def test_pullback_read_time_context_matrix(days, today, state):
    r = hae.pullback_read(_spy_days(days, [100.0, 95.0] if len(days) == 2 else [100.0, 100.0, 95.0]),
                          _FRAG, -3.0, today=today)
    assert r["state"] == state
    assert (r["pullback"] is not None) is (state == "fired")
    assert (r["cause"] is not None) is (state == "unread")


def test_pullback_read_dst_bars_stamped_in_utc_are_read_in_et():
    # 04:00Z / 05:00Z are ET midnight on either side of the DST change; 00:00Z labels are the
    # evening before in ET and must not read as a one-session pair
    et = _spy_days(["2027-03-12", "2027-03-15"], [100.0, 95.0]).tz_convert("UTC")
    assert hae.pullback_read(et, _FRAG, -3.0, today=date(2027, 3, 15))["state"] == "fired"
    utc_mid = _spy_days(["2026-12-18", "2026-12-21"], [100.0, 95.0], tz="UTC")
    assert hae.pullback_read(utc_mid, _FRAG, -3.0, today=date(2026, 12, 21))["state"] == "unread"


def test_pullback_read_flap_unread_then_read_then_unread():
    hole = _spy_days(["2026-12-18", "2026-12-21", "2026-12-23"], [100.0, 100.0, 95.0])
    full = _spy_days(["2026-12-21", "2026-12-22", "2026-12-23"], [100.0, 100.0, 95.0])
    t = date(2026, 12, 23)
    assert [hae.pullback_read(x, _FRAG, -3.0, today=t)["state"] for x in (hole, full, hole)] \
        == ["unread", "fired", "unread"]


def test_pullback_read_wording_of_the_three_causes():
    t = date(2026, 12, 23)
    gap = hae.pullback_read(_spy_days(["2026-12-18", "2026-12-21", "2026-12-23"],
                                      [100.0, 100.0, 95.0]), _FRAG, -3.0, today=t)
    assert gap["cause"] == "Yahoo has no SPY close for Tue Dec 22, so tonight's move isn't one session"
    lag = hae.pullback_read(_spy_days(["2026-12-21", "2026-12-22"], [100.0, 95.0]),
                            _FRAG, -3.0, today=t)
    assert lag["cause"] == "Yahoo has no SPY close for Wed Dec 23 yet"
    assert hae.pullback_read(None, _FRAG, -3.0, today=t)["cause"] == \
        "SPY's 6-month history couldn't be read"


def test_pullback_read_without_today_skips_the_lag_leg_only():
    lagging = _spy_days(["2026-12-21", "2026-12-22"], [100.0, 95.0])
    assert hae.pullback_read(lagging, _FRAG, -3.0)["state"] == "fired"
    holed = _spy_days(["2026-12-18", "2026-12-21", "2026-12-23"], [100.0, 100.0, 95.0])
    assert hae.pullback_read(holed, _FRAG, -3.0)["state"] == "unread"      # adjacency still on


def test_pullback_read_clear_and_fired_carry_the_framing():
    spy = _spy_days(["2026-12-22", "2026-12-23"], [100.0, 99.0])
    assert hae.pullback_read(spy, _FRAG, -3.0, today=date(2026, 12, 23)) == \
        {"state": "clear", "pullback": None, "cause": None}
    fired = hae.pullback_read(_spy_days(["2026-12-22", "2026-12-23"], [100.0, 95.0]),
                              _FRAG, -3.0, today=date(2026, 12, 23))["pullback"]
    assert fired["index_pct"] == -5.0 and fired["book_implied_pct"] == -7.5


def test_compute_eod_reports_the_pullback_check_state():
    def _ctx(spy):
        return {"ok": True, "errors": [],
                "port_df": pd.DataFrame([{"Ticker": "AAPL", "Price": 200.0, "Shares": 10}]),
                "held_data": {}, "fragility": {"mult": 1.2, "severity": "elevated", "exposed": []},
                "spy_6mo": spy}
    today = date(2026, 12, 23)
    for spy, state in ((_spy_days(["2026-12-22", "2026-12-23"], [100.0, 95.0]), "fired"),
                       (_spy_days(["2026-12-22", "2026-12-23"], [100.0, 100.5]), "clear"),
                       (_spy_days(["2026-12-18", "2026-12-21", "2026-12-23"],
                                  [100.0, 100.0, 95.0]), "unread"),
                       (None, "unread")):
        with patch("stock_analyzer.headless_alert_engine._build_context", return_value=_ctx(spy)):
            res = hae.compute_eod(today, pullback_threshold=-3.0)
        assert res["pullback_check"]["state"] == state
        assert (res["pullback"] is not None) is (state == "fired")
        assert (res["pullback_check"]["cause"] is not None) is (state == "unread")


def test_compute_eod_early_return_carries_a_none_pullback_check():
    with patch("stock_analyzer.headless_alert_engine._build_context",
               return_value={"ok": False, "errors": ["no holdings"]}):
        res = hae.compute_eod(TODAY)
    assert "pullback_check" in res and res["pullback_check"] is None

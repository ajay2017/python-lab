"""R6 C5 (EOD saved-copy writers) and C6 (cron / thesis tidy).

C5: on a partial price outage (`_partial_outage`: some held name unpriced, a
saved-copy `eod_withheld` name, or unknown coverage, meaning the held list is
absent, `_unpriced is None`) the EOD lane no longer writes the rec_events capture,
the per-ticker vol forecast skips a withheld name, and no PORTFOLIO aggregate row
is written. A clean night is unchanged. Named residual, not fixed here: the
`held_coverage_unverified` case (coverage None, held list real) withholds nothing,
so a saved-copy price may still be recorded that night; it goes red instead.

C6: the weekly thesis lane skips a name whose evidence is empty (no review, no
save); `thesis_advisor.evidence_is_empty` reads a float NaN as absent; the broker
lane reports BOTH failure lines when the SnapTrade activities fetch and the trades
read both fail (a single failure keeps its single line).
"""
import datetime

import numpy as np
import pandas as pd
import pytest

import cron_runner as cr
from stock_analyzer import thesis_advisor as ta
from tests.test_broker_txn_sync_cron import _run as _broker_run
from tests.test_cron_eod_write_failure_propagation import (
    NOW, _partial_payload, _patch_defaults, _payload, _spy_book_writes)
from tests.test_cron_lane_write_failure_rc import _spy_notify

NAN = float("nan")

_SKIP_LINE = ("rec_events: skipped — partial price outage "
              "(same rule as the risk row's book metrics) (date=2026-09-21).")


# ── C5 leg (2): rec_events capture ───────────────────────────────────────────

def _spy_save_rec_events(monkeypatch):
    saved = []
    monkeypatch.setattr(cr.db, "save_rec_events",
                        lambda rows, *_a, **_k: saved.append(rows) or {"saved": len(rows), "error": None})
    return saved


def test_partial_outage_skips_rec_events_capture_and_logs_it(monkeypatch, capsys):
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: _partial_payload())
    calls = _spy_book_writes(monkeypatch)
    saved = _spy_save_rec_events(monkeypatch)
    rc = cr._run_eod(NOW, force=True)
    out = capsys.readouterr().out
    assert rc == 1
    assert calls["rec_events"] == 0, "the capture is not even built"
    assert saved == []
    assert _SKIP_LINE in out
    # the partial-outage failure line already names the recovery; no EXTRA
    # failure entry for rec_events (entries are joined with "; ")
    entries = cr._LAST_LANE_FAILURE_DETAIL.split("; ")
    assert not [e for e in entries if e.startswith("rec_events")]
    assert [e for e in entries if e.startswith("partial_price_outage")]
    assert len(entries) == 1
    # the one line names every record the outage withholds and the recovery
    d = cr._LAST_LANE_FAILURE_DETAIL
    assert "account snapshot skipped" in d
    assert "risk-row book metrics withheld" in d
    assert "rec_events capture skipped" in d
    assert "vol-forecast PORTFOLIO row skipped" in d
    assert "re-run the eod lane the same evening with ALERT_FORCE=1" in d


def test_unknown_coverage_also_skips_rec_events(monkeypatch, capsys):
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: _payload(
        held_data={"AAPL": {}}, held_tickers=None))
    calls = _spy_book_writes(monkeypatch)
    saved = _spy_save_rec_events(monkeypatch)
    assert cr._run_eod(NOW, force=True) == 1
    assert calls["rec_events"] == 0 and saved == []
    assert _SKIP_LINE in capsys.readouterr().out


def test_saved_copy_withheld_name_skips_rec_events(monkeypatch, capsys):
    def _p(**_k):
        p = _payload(snapshot_rows=[{"ticker": "AAPL", "shares": 10, "close_price": 200.0}],
                     held_tickers=["AAPL", "MSFT"])
        p["eod_withheld"] = ["MSFT"]      # priced from a saved copy, withheld by the engine
        return p
    _patch_defaults(monkeypatch, compute_eod=_p)
    calls = _spy_book_writes(monkeypatch)
    saved = _spy_save_rec_events(monkeypatch)
    assert cr._run_eod(NOW, force=True) == 1
    assert calls["rec_events"] == 0 and saved == []
    assert _SKIP_LINE in capsys.readouterr().out


def test_clean_night_still_captures_and_writes_rec_events(monkeypatch, capsys):
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: _payload(
        snapshot_rows=[{"ticker": "AAPL", "shares": 10, "close_price": 200.0}]))
    saved = _spy_save_rec_events(monkeypatch)
    monkeypatch.setattr(cr, "build_rec_event_rows", lambda *_a, **_k: [{"ticker": "AAPL"}])
    assert cr._run_eod(NOW, force=True) == 0
    assert saved == [[{"ticker": "AAPL"}]]
    out = capsys.readouterr().out
    assert "rec_events written (1 row(s), date=2026-09-21)." in out
    assert "rec_events: skipped" not in out


# ── C5 legs (3) and (4): the vol forecast ────────────────────────────────────

def _closes(seed, n=40):
    rng = np.random.default_rng(seed)
    return pd.DataFrame({"Close": 100 * np.cumprod(1 + rng.normal(0, 0.02, n))})


def _vol_payload(extra_withheld=None, with_bbb=True):
    held = {"AAA": {"df": _closes(1)}}
    snap = [{"ticker": "AAA", "shares": 10, "close_price": 100.0}]
    if with_bbb:
        held["BBB"] = {"df": _closes(2)}
        snap.append({"ticker": "BBB", "shares": 10, "close_price": 100.0})
    p = {"held_data": held, "snapshot_rows": snap}
    if extra_withheld is not None:
        p["eod_withheld"] = extra_withheld
    return p


def _vol_run(monkeypatch, payload, **kw):
    rows = []
    monkeypatch.setattr(cr.db, "save_model_predictions_batch",
                        lambda r: rows.extend(r) or True)
    res = cr._write_live_vol_predictions(datetime.datetime(2026, 9, 21), payload, "bull", **kw)
    assert res["error"] is None
    return rows


def test_withheld_name_gets_no_vol_row_and_stays_out_of_the_aggregate(monkeypatch):
    rows = _vol_run(monkeypatch, _vol_payload(extra_withheld=[" bbb "]))
    assert [r["ticker"] for r in rows] == ["AAA", "PORTFOLIO"]
    # the aggregate is the priced-only one: identical to a book that never held BBB
    ref = _vol_run(monkeypatch, _vol_payload(with_bbb=False))
    pf = next(r for r in rows if r["ticker"] == "PORTFOLIO")
    pf_ref = next(r for r in ref if r["ticker"] == "PORTFOLIO")
    assert pf["predicted_value"] == pf_ref["predicted_value"]
    assert pf["baseline_value"] == pf_ref["baseline_value"]


def test_without_a_withheld_list_every_priced_name_still_writes(monkeypatch):
    for extra in (None, [], "not-a-list"):
        rows = _vol_run(monkeypatch, _vol_payload(extra_withheld=extra))
        assert [r["ticker"] for r in rows] == ["AAA", "BBB", "PORTFOLIO"], extra


def test_partial_outage_writes_ticker_rows_but_no_portfolio_row(monkeypatch):
    rows = _vol_run(monkeypatch, _vol_payload(), partial_outage=True)
    assert [r["ticker"] for r in rows] == ["AAA", "BBB"]
    assert all(r["scope"] == "ticker" for r in rows)


def test_default_partial_outage_false_keeps_the_portfolio_row(monkeypatch):
    rows = _vol_run(monkeypatch, _vol_payload())
    assert [r["ticker"] for r in rows] == ["AAA", "BBB", "PORTFOLIO"]
    assert [r["ticker"] for r in _vol_run(monkeypatch, _vol_payload(), partial_outage=False)] \
        == ["AAA", "BBB", "PORTFOLIO"]


def _spy_vol(monkeypatch):
    seen = []

    def _fake(now_et, payload, regime_tag, **kw):
        seen.append(kw)
        return {"candidates": 0, "saved": 0, "error": None}
    monkeypatch.setattr(cr, "_write_live_vol_predictions", _fake)
    return seen


def test_eod_passes_partial_outage_and_logs_the_skip_once(monkeypatch, capsys):
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: _partial_payload())
    seen = _spy_vol(monkeypatch)
    cr._run_eod(NOW, force=True)
    assert seen == [{"partial_outage": True}]
    out = capsys.readouterr().out
    assert out.count("vol_forecast_ewma: PORTFOLIO row skipped — partial price outage "
                     "(date=2026-09-21)") == 1


def test_eod_clean_night_passes_partial_outage_false_and_no_skip_line(monkeypatch, capsys):
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: _payload(
        snapshot_rows=[{"ticker": "AAPL", "shares": 10, "close_price": 200.0}]))
    seen = _spy_vol(monkeypatch)
    assert cr._run_eod(NOW, force=True) == 0
    assert seen == [{"partial_outage": False}]
    assert "PORTFOLIO row skipped" not in capsys.readouterr().out


# ── C6 (2): a float NaN is absent evidence ───────────────────────────────────

def _ev(technical=None, fundamentals=None, news=None):
    return {"technical": technical if technical is not None else {},
            "fundamentals": fundamentals if fundamentals is not None else {},
            "news_headlines": news if news is not None else []}


def test_nan_only_evidence_is_empty():
    ev = _ev(technical={"above_sma50": None, "rsi": NAN, "momentum_1m_pct": NAN},
             fundamentals={"revenue_growth": NAN, "profit_margin": NAN, "earnings_trend": None})
    assert ta.evidence_is_empty(ev) is True
    assert ta.evidence_is_empty(ta.bundle_evidence(
        {"financials": {"revenue_growth": NAN, "profit_margins": NAN}})) is True


def test_numpy_nan_is_empty_too():
    assert ta.evidence_is_empty(_ev(technical={"rsi": np.float64("nan")})) is True


def test_one_real_float_among_nans_is_evidence():
    assert ta.evidence_is_empty(_ev(technical={"rsi": NAN},
                                    fundamentals={"revenue_growth": 12.5})) is False
    assert ta.evidence_is_empty(_ev(technical={"rsi": 0.0})) is False      # 0.0 is a reading
    assert ta.evidence_is_empty(_ev(technical={"above_sma50": False})) is False


def test_none_only_evidence_is_still_empty():
    assert ta.evidence_is_empty(_ev(technical={"rsi": None},
                                    fundamentals={"revenue_growth": None})) is True


def test_nan_legs_but_a_headline_is_not_empty():
    assert ta.evidence_is_empty(_ev(technical={"rsi": NAN}, news=["Earnings beat"])) is False


# ── C6 (1): the weekly thesis lane skips an empty-evidence name ──────────────

_THESIS_NOTIFIED: dict = {}


def _thesis_run(monkeypatch, held_data, tickers, spy_batch=None):
    import stock_analyzer.headless_alert_engine as hae

    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")
    monkeypatch.setattr(hae, "_build_context", lambda today: {
        "ok": True, "errors": [], "held_data": held_data,
        "holdings_df": pd.DataFrame({"Ticker": list(tickers),
                                     "Shares": [10.0] * len(tickers)})})
    monkeypatch.setattr(cr.db, "load_trades", lambda: pd.DataFrame([
        {"ticker": t, "action": "BUY", "user_thesis": f"thesis {t}", "shares": 10.0,
         "traded_at": "2026-09-01T10:00:00+00:00"} for t in tickers]))
    monkeypatch.setattr(cr.db, "load_thesis_reviews",
                        lambda: pd.DataFrame(columns=["ticker", "reviewed_at"]))
    monkeypatch.setattr(cr.db, "load_thesis_erosion_cache_batch", lambda *_a, **_k: {})
    coverage_reads = []
    monkeypatch.setattr(cr.db, "load_analyst_coverage",
                        lambda **kw: coverage_reads.append(kw["ticker"]) or pd.DataFrame())
    reviewed, saved = [], []

    def _batch(positions, **_kw):
        if spy_batch is not None:
            spy_batch.append(positions)
        reviewed.extend(p["ticker"] for p in positions)
        return [{"ticker": p["ticker"], "status": "intact"} for p in positions]
    monkeypatch.setattr(ta, "run_batch_review", _batch)
    monkeypatch.setattr(cr.db, "save_thesis_review",
                        lambda rec: saved.append((rec["ticker"], rec.get("evidence_snapshot"))) or True)
    _THESIS_NOTIFIED["calls"] = _spy_notify(monkeypatch)
    now_et = cr.datetime.now(cr._ET).replace(hour=19, minute=0, second=0, microsecond=0)
    rc = cr._run_thesis(now_et, force=True)
    return rc, reviewed, saved, coverage_reads


def test_empty_evidence_name_gets_no_review_and_no_save_while_others_review(monkeypatch, capsys):
    held = {
        "EMPTY": {"headlines": []},                                  # nothing loaded
        "NANCO": {"financials": {"revenue_growth": NAN}},            # NaN-only evidence
        "REAL":  {"headlines": [{"headline": "Big news"}]},
    }
    rc, reviewed, saved, cov = _thesis_run(monkeypatch, held, ["EMPTY", "NANCO", "REAL"])
    out = capsys.readouterr().out
    assert rc == 0
    assert reviewed == ["REAL"]
    assert [t for t, _ in saved] == ["REAL"]
    assert saved[0][1] is not None, "the reviewed name keeps its evidence snapshot"
    assert "thesis review: EMPTY skipped — no evidence loaded (no review, no save)" in out
    assert "thesis review: NANCO skipped — no evidence loaded (no review, no save)" in out
    assert "REAL skipped" not in out
    assert cov == ["REAL"], "the analyst-coverage read happens only after the evidence check"


def test_every_name_empty_is_a_blind_run_not_a_healthy_one(monkeypatch, capsys):
    rc, reviewed, saved, _ = _thesis_run(
        monkeypatch, {"EMPTY": {"headlines": []}}, ["EMPTY"])
    assert rc == 1
    assert reviewed == [] and saved == []
    assert "thesis_blind: no evidence loaded for any of 1 position(s), 0 reviews" \
        == cr._LAST_LANE_FAILURE_DETAIL
    assert _THESIS_NOTIFIED["calls"] == [("thesis", cr._LAST_LANE_FAILURE_DETAIL)]
    out = capsys.readouterr().out
    assert "thesis review: EMPTY skipped" in out
    assert "thesis: skipped 1 position(s) with no evidence: EMPTY" in out


def test_batch_review_is_not_called_with_an_empty_list(monkeypatch):
    calls = []
    _thesis_run(monkeypatch, {"EMPTY": {"headlines": []}}, ["EMPTY"], spy_batch=calls)
    assert calls == [], "no LLM batch call when no position has evidence"


def test_summary_line_names_the_skipped_names_when_another_reviews(monkeypatch, capsys):
    held = {"EMPTY": {"headlines": []}, "NANCO": {"financials": {"revenue_growth": NAN}},
            "REAL": {"headlines": [{"headline": "Big news"}]}}
    rc, reviewed, _saved, _ = _thesis_run(monkeypatch, held, ["EMPTY", "NANCO", "REAL"])
    assert rc == 0 and reviewed == ["REAL"]
    assert cr._LAST_LANE_FAILURE_DETAIL is None
    out = capsys.readouterr().out
    assert "thesis: skipped 2 position(s) with no evidence: EMPTY, NANCO" in out


def test_no_summary_line_when_nothing_was_skipped(monkeypatch, capsys):
    rc, *_ = _thesis_run(monkeypatch, {"REAL": {"headlines": [{"headline": "n"}]}}, ["REAL"])
    assert rc == 0
    assert "with no evidence" not in capsys.readouterr().out


# ── C6 (4)/(5): broker transaction step failure reporting ────────────────────

def _both_wrapper(monkeypatch, fetch_none):
    """`_broker_run` installs its own get_account_activities stub (which can't
    return None); re-patch it right before the lane runs."""
    orig = cr._run_broker

    def _wrapped(now_et, force):
        if fetch_none:
            monkeypatch.setattr(cr.snaptrade_client, "get_account_activities",
                                lambda *_a, **_k: None)
        return orig(now_et, force)
    monkeypatch.setattr(cr, "_run_broker", _wrapped)


def test_both_the_fetch_and_the_trades_read_failing_reports_both(monkeypatch):
    _both_wrapper(monkeypatch, fetch_none=True)
    rc, rec = _broker_run(monkeypatch, trades=None, classify_none=True)
    assert rc == 1
    assert rec["classify"] == [] and rec["save_pending"] == []
    d = rec["detail"]
    assert "transactions: trades table unreadable" in d
    assert "transactions: SnapTrade activities unavailable" in d
    assert d.count("transactions:") == 2


def test_trades_read_failure_alone_keeps_its_single_line(monkeypatch):
    rc, rec = _broker_run(monkeypatch, trades=None)
    assert rc == 1
    d = rec["detail"]
    assert "trades table unreadable" in d
    assert "activities unavailable" not in d
    assert d.count("transactions:") == 1


def test_activities_fetch_failure_alone_keeps_its_single_line(monkeypatch):
    _both_wrapper(monkeypatch, fetch_none=True)
    rc, rec = _broker_run(monkeypatch, trades=pd.DataFrame(), classify_none=True)
    assert rc == 1
    d = rec["detail"]
    assert "transactions: SnapTrade activities unavailable" in d
    assert "trades table unreadable" not in d
    assert d.count("transactions:") == 1


# ── C6 fix round: bundle_evidence no longer invents readings from NaN ────────

def _frame(n, close_start=100.0, sma=NAN, rsi=NAN):
    return pd.DataFrame({
        "Close": [close_start + i for i in range(n)],
        "SMA_50": [sma] * n,
        "RSI": [rsi] * n,
    })


def test_all_nan_financials_and_nothing_else_is_empty_evidence():
    ev = ta.bundle_evidence({"financials": {
        "revenue_growth": NAN, "profit_margins": NAN, "earnings_growth": NAN}})
    assert ev["fundamentals"]["earnings_trend"] is None
    assert ev["fundamentals"]["revenue_growth"] is None
    assert ev["fundamentals"]["profit_margin"] is None
    assert ta.evidence_is_empty(ev) is True


def test_infinite_earnings_growth_is_not_a_trend_either():
    ev = ta.bundle_evidence({"financials": {"earnings_growth": float("inf")}})
    assert ev["fundamentals"]["earnings_trend"] is None


def test_short_frame_with_nan_sma50_and_rsi_reads_none_not_false():
    t = ta.bundle_evidence({"df": _frame(3)})["technical"]
    assert t["above_sma50"] is None
    assert t["rsi"] is None


def test_nan_last_rsi_with_earlier_real_readings_is_none():
    df = _frame(5, sma=90.0, rsi=55.0)
    df.loc[df.index[-1], "RSI"] = NAN
    t = ta.bundle_evidence({"df": df})["technical"]
    assert t["rsi"] is None
    assert t["above_sma50"] is True


def test_real_sma50_still_gives_a_bool_both_ways():
    above = ta.bundle_evidence({"df": _frame(5, close_start=100.0, sma=50.0, rsi=60.0)})["technical"]
    below = ta.bundle_evidence({"df": _frame(5, close_start=10.0, sma=500.0, rsi=40.0)})["technical"]
    assert above["above_sma50"] is True and above["rsi"] == 60.0
    assert below["above_sma50"] is False and below["rsi"] == 40.0


def test_real_negative_earnings_growth_still_reads_contracting():
    ev = ta.bundle_evidence({"financials": {"earnings_growth": -0.08}})
    assert ev["fundamentals"]["earnings_trend"] == "contracting ~8% YoY"
    assert ta.evidence_is_empty(ev) is False


# ── fix round 2: the prompt renderers never turn an unknown SMA reading into "below" ──

def _review_prompt(tech):
    return ta._format_prompt("AAPL", "my thesis", {"technical": tech})


def _authoring_prompt(tech):
    return ta._format_authoring_prompt("AAPL", {"technical": tech})


_RENDERERS = [
    pytest.param(_review_prompt, "Technical:", id="review"),
    pytest.param(_authoring_prompt, "Entry timing (NOT the thesis):", id="authoring"),
]


@pytest.mark.parametrize("render,label", _RENDERERS)
def test_unknown_sma_with_a_real_rsi_omits_the_moving_average_sentence(render, label):
    out = render({"above_sma50": None, "rsi": 55.0, "momentum_1m_pct": None})
    assert "moving average" not in out
    assert "RSI 55" in out
    assert label in out


@pytest.mark.parametrize("render,label", _RENDERERS)
def test_every_technical_value_none_leaves_the_technical_line_out(render, label):
    out = render({"above_sma50": None, "rsi": None, "momentum_1m_pct": None})
    assert label not in out
    assert "moving average" not in out


@pytest.mark.parametrize("render,label", _RENDERERS)
def test_known_sma_sentences_are_unchanged(render, label):
    assert "Price is above the 50-day moving average." in render(
        {"above_sma50": True, "rsi": 55.0})
    assert "Price is below the 50-day moving average." in render(
        {"above_sma50": False, "rsi": 55.0})


def test_review_prompt_true_false_lines_are_byte_identical_to_before():
    assert "Technical: Price is above the 50-day moving average. RSI 55 (neutral)." in \
        _review_prompt({"above_sma50": True, "rsi": 55.0})
    assert "Technical: Price is below the 50-day moving average. RSI 75 (overbought (>70)). " \
        "1-month price change: +2.5%." in _review_prompt(
            {"above_sma50": False, "rsi": 75.0, "momentum_1m_pct": 2.5})


def test_authoring_prompt_true_false_lines_are_byte_identical_to_before():
    assert "Entry timing (NOT the thesis): Price is above the 50-day moving average. RSI 60." in \
        _authoring_prompt({"above_sma50": True, "rsi": 60.0})
    assert ("Entry timing (NOT the thesis): Price is below the 50-day moving average. "
            "RSI 40. 1-month change -3.0%.") in _authoring_prompt(
        {"above_sma50": False, "rsi": 40.0, "momentum_1m_pct": -3.0})


# ── non-numeric last RSI: that reading is None, the leg survives ──────────────

def test_object_dtype_rsi_with_a_none_last_value_gives_rsi_none_not_a_lost_leg():
    df = pd.DataFrame({
        "Close": [100.0, 101.0, 102.0],
        "SMA_50": [90.0, 90.0, 90.0],
        "RSI": pd.Series([55.0, 56.0, None], dtype=object),
    })
    t = ta.bundle_evidence({"df": df})["technical"]
    assert t["rsi"] is None
    assert t["above_sma50"] is True

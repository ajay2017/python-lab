"""Thesis lane coverage logging (ThesisReviewStuckOct11, owner 2026-12-08).

Log-only: which held names the weekly run could not review and why (no thesis,
price bundle failed, LLM call dropped). The partial-drop rule, rc and
_LAST_LANE_FAILURE_DETAIL are unchanged.
"""
import pandas as pd
import pytest

from stock_analyzer import llm
from stock_analyzer import thesis_advisor as ta
from stock_analyzer import thesis_review_status as trs

pytestmark = pytest.mark.fast


# ── run_batch_review(dropped=...) ──────────────────────────────────────────────

def _ok(text="Some prose.\nVerdict: INTACT"):
    return llm.LLMResult(text=text, stop_reason="end_turn", error=None,
                         model="m", usage=None)


def _fake_complete(by_ticker_marker):
    """Pick the reply by which ticker appears in the prompt."""
    def _complete(role, **kw):
        prompt = kw["messages"][0]["content"]
        for marker, result in by_ticker_marker.items():
            if marker in prompt:
                return result
        raise AssertionError("no fake reply for prompt")
    return _complete


def _positions():
    return [
        {"ticker": "GOODCO", "trade_date": "2026-09-01", "user_thesis": "grows", "inputs": {}},
        {"ticker": "CUTCO", "trade_date": "2026-09-01", "user_thesis": "grows", "inputs": {}},
        {"ticker": "BUSYCO", "trade_date": "2026-09-01", "user_thesis": "grows", "inputs": {}},
    ]


def _replies():
    return {
        "GOODCO": _ok(),
        "CUTCO": llm.LLMResult(text=None, stop_reason="max_tokens",
                               error="reply cut off at max_tokens", model="m",
                               usage=None, truncated=True),
        "BUSYCO": llm.LLMResult(text=None, stop_reason=None, error="overloaded " + "x" * 200,
                                model="m", usage=None, status_code=529),
    }


def test_batch_review_reports_dropped_names_with_reasons(monkeypatch):
    monkeypatch.setattr(ta.llm, "complete", _fake_complete(_replies()))
    dropped: list = []
    results = ta.run_batch_review(_positions(), api_key="k", dropped=dropped)
    assert [r["ticker"] for r in results] == ["GOODCO"]
    assert [t for t, _ in dropped] == ["CUTCO", "BUSYCO"]
    reasons = dict(dropped)
    assert reasons["CUTCO"] == "reply cut off at max_tokens"
    assert reasons["BUSYCO"].startswith("HTTP 529 overloaded")
    assert len(reasons["BUSYCO"]) <= 80


def test_batch_review_without_dropped_is_identical(monkeypatch):
    monkeypatch.setattr(ta.llm, "complete", _fake_complete(_replies()))
    a = ta.run_batch_review(_positions(), api_key="k")
    b = ta.run_batch_review(_positions(), api_key="k", dropped=[])
    strip = lambda rs: [{k: v for k, v in r.items() if k != "reviewed_at"} for r in rs]
    assert strip(a) == strip(b) and len(a) == 1


def test_review_thesis_public_contract_is_unchanged(monkeypatch):
    monkeypatch.setattr(ta.llm, "complete", _fake_complete(_replies()))
    assert ta.review_thesis("CUTCO", "grows", {}, "k") is None
    assert ta.review_thesis("GOODCO", "grows", {}, "k")["status"] == "INTACT"


def test_reason_for_each_drop_kind(monkeypatch):
    assert ta._review_thesis_with_reason("A", "  ", {}, "k") == (None, "no thesis text")
    assert ta._review_thesis_with_reason("A", "t", {}, "") == (None, "no API key")

    def _raise(*_a, **_k):
        raise ValueError("secret-key-text")
    monkeypatch.setattr(ta.llm, "complete", _raise)
    res, why = ta._review_thesis_with_reason("A", "t", {}, "k")
    assert res is None and why == "exception ValueError" and "secret" not in why


# ── lane_coverage ──────────────────────────────────────────────────────────────

def test_lane_coverage_classifies_held_names():
    cov = trs.lane_coverage(
        held=["AAPL", "SPY", "NVDA", "TSLA"],
        reviewable=["AAPL", "SPY", "TSLA"],
        thesis_tickers=["AAPL", "NVDA", "TSLA"],
        ctx_errors=["NVDA: bundle load failed (HTTP 429)", "SPY 6mo fetch failed"],
    )
    assert cov["no_thesis"] == ["SPY"]
    assert cov["bundle_failed"] == [("NVDA", "bundle load failed (HTTP 429)")]
    assert cov["other_errors"] == ["SPY 6mo fetch failed"]


def test_lane_coverage_no_reason_recorded():
    cov = trs.lane_coverage(["NVDA"], [], ["NVDA"], [])
    assert cov["bundle_failed"] == [("NVDA", "dropped (no reason recorded)")]


def test_lane_coverage_normalises_case_and_whitespace():
    cov = trs.lane_coverage([" aapl", "spy "], ["AAPL"], ["Spy"], None)
    assert cov == {"no_thesis": ["AAPL"],
                   "bundle_failed": [("SPY", "dropped (no reason recorded)")],
                   "other_errors": []}


@pytest.mark.parametrize("bad", [None, 5, object()])
def test_lane_coverage_never_raises(bad):
    cov = trs.lane_coverage(bad, bad, bad, bad)
    assert cov == {"no_thesis": [], "bundle_failed": [], "other_errors": []}


# ── _run_thesis harness ────────────────────────────────────────────────────────

def _harness(monkeypatch, cr, *, held, reviewable, thesis_for, errors=(), batch=None,
             dropped_to_report=(), trades=None):
    import stock_analyzer.headless_alert_engine as hae
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")
    monkeypatch.setattr(hae, "_build_context", lambda today: {
        "ok": True,
        "held_data": {t: {"history": pd.DataFrame(), "info": {}, "headlines": [{"headline": "news"}],
                          "total": 50.0} for t in reviewable},
        "port_df": pd.DataFrame([{"Ticker": t, "Score": 50.0} for t in reviewable]),
        "holdings_df": pd.DataFrame({"Ticker": held, "Shares": [10.0] * len(held)}),
        "errors": list(errors),
    })
    monkeypatch.setattr(cr.db, "load_trades", lambda: pd.DataFrame(
        trades if trades is not None else [
            {"ticker": t, "action": "BUY", "user_thesis": f"{t} thesis", "shares": 10.0,
             "traded_at": "2026-09-01T10:00:00+00:00"} for t in thesis_for]))
    monkeypatch.setattr(cr.db, "load_thesis_reviews",
                        lambda: pd.DataFrame(columns=["ticker", "reviewed_at"]))
    monkeypatch.setattr(cr.db, "load_analyst_coverage", lambda **_kw: pd.DataFrame())
    monkeypatch.setattr(cr.db, "load_thesis_erosion_cache_batch", lambda t, d: {})
    monkeypatch.setattr(cr.db, "save_thesis_review", lambda rec: True)
    now_et = cr.datetime.now(cr._ET).replace(hour=12, minute=0, second=0, microsecond=0)

    def _batch(positions, **kw):
        if kw.get("dropped") is not None:
            kw["dropped"].extend(dropped_to_report)
        names = batch if batch is not None else [p["ticker"] for p in positions]
        return [{"ticker": t, "trade_date": "2026-09-01", "status": "INTACT",
                 "summary": "ok", "reviewed_at": now_et.isoformat(),
                 "inputs_hash": "x"} for t in names]
    monkeypatch.setattr(ta, "run_batch_review", _batch)
    logs = []
    monkeypatch.setattr(cr, "_log", lambda m: logs.append(m))
    monkeypatch.setattr(cr, "_notify_failure", lambda *_a, **_k: None)
    return now_et, logs


def test_run_thesis_logs_the_three_coverage_lines(monkeypatch):
    import cron_runner as cr
    now_et, logs = _harness(
        monkeypatch, cr,
        held=["AAPL", "SPY", "NVDA"], reviewable=["AAPL", "SPY"],
        thesis_for=["AAPL", "NVDA"],
        errors=["NVDA: bundle load failed (HTTP 429)", "SPY 6mo fetch failed"])
    assert cr._run_thesis(now_et, force=True) == 0
    assert "thesis: held, no thesis on any BUY (not reviewed): SPY" in logs
    assert ("thesis: held with a thesis, price data failed (not reviewed): "
            "NVDA [bundle load failed (HTTP 429)]") in logs
    assert any(m.startswith("thesis: context notes (1): SPY 6mo fetch failed") for m in logs)


def test_run_thesis_drops_a_rebought_name_whose_new_position_has_no_thesis(monkeypatch):
    # N1 C2 (ThesisRebuyOldThesis): NVDA bought 11-09 with a thesis, fully sold
    # 11-12, re-bought 12-02..12-07 with none. It must NOT be reviewed against the
    # 11-09 thesis; AAPL (thesis on its own current buy) is reviewed as before.
    import cron_runner as cr
    trades = [
        {"id": 1, "ticker": "NVDA", "action": "BUY", "shares": 10.0, "price": 100.0,
         "user_thesis": "old NVDA thesis", "traded_at": "2026-11-09T15:00:00+00:00"},
        {"id": 2, "ticker": "NVDA", "action": "SELL", "shares": 10.0, "price": 110.0,
         "user_thesis": None, "traded_at": "2026-11-12T15:00:00+00:00"},
        {"id": 3, "ticker": "NVDA", "action": "BUY", "shares": 5.0, "price": 120.0,
         "user_thesis": None, "traded_at": "2026-12-02T15:00:00+00:00"},
        {"id": 4, "ticker": "NVDA", "action": "BUY", "shares": 5.0, "price": 125.0,
         "user_thesis": None, "traded_at": "2026-12-07T15:00:00+00:00"},
        {"id": 5, "ticker": "AAPL", "action": "BUY", "shares": 10.0, "price": 200.0,
         "user_thesis": "AAPL thesis", "traded_at": "2026-12-01T15:00:00+00:00"},
    ]
    now_et, logs = _harness(
        monkeypatch, cr, held=["AAPL", "NVDA"], reviewable=["AAPL", "NVDA"],
        thesis_for=[], trades=trades)
    seen = []
    real_batch = ta.run_batch_review

    def _spy(positions, **kw):
        seen.extend((p["ticker"], p["user_thesis"], p["trade_date"]) for p in positions)
        return real_batch(positions, **kw)
    monkeypatch.setattr(ta, "run_batch_review", _spy)
    assert cr._run_thesis(now_et, force=True) == 0
    assert [s[0] for s in seen] == ["AAPL"]
    assert seen[0][1:] == ("AAPL thesis", "2026-12-01")
    assert ("thesis: held, no thesis for this holding (not reviewed): "
            "NVDA (last thesis: 11-09 buy, closed 11-12)") in logs
    assert not any("no thesis on any BUY" in m for m in logs)


def test_run_thesis_names_a_held_name_whose_episode_cannot_be_found(monkeypatch):
    # The journal shows NVDA fully sold (holdings say 10): no open episode, so no
    # thesis is used and the name is logged as couldn't-check, never reviewed.
    import cron_runner as cr
    trades = [
        {"id": 1, "ticker": "NVDA", "action": "BUY", "shares": 10.0, "price": 100.0,
         "user_thesis": "old NVDA thesis", "traded_at": "2026-11-09T15:00:00+00:00"},
        {"id": 2, "ticker": "NVDA", "action": "SELL", "shares": 10.0, "price": 110.0,
         "user_thesis": None, "traded_at": "2026-11-12T15:00:00+00:00"},
    ]
    now_et, logs = _harness(monkeypatch, cr, held=["NVDA"], reviewable=["NVDA"],
                            thesis_for=[], trades=trades)
    assert cr._run_thesis(now_et, force=True) == 0
    assert ("thesis: held, couldn't check which thesis belongs to this holding "
            "(not reviewed): NVDA") in logs
    # N1 C2b review: thesis BUYs exist for a held name but none is for its current
    # holding, so the summary must NOT say nobody has a thesis yet.
    assert "thesis: no held name has a thesis for its current holding — skip." in logs
    assert "thesis: no open positions have a user thesis yet — skip." not in logs


def test_run_thesis_keeps_the_true_no_thesis_wording_when_no_buy_has_one(monkeypatch):
    import cron_runner as cr
    trades = [{"id": 1, "ticker": "SPY", "action": "BUY", "shares": 10.0, "price": 500.0,
               "user_thesis": None, "traded_at": "2026-12-01T15:00:00+00:00"}]
    now_et, logs = _harness(monkeypatch, cr, held=["SPY"], reviewable=["SPY"],
                            thesis_for=[], trades=trades)
    assert cr._run_thesis(now_et, force=True) == 0
    assert "thesis: held, no thesis on any BUY (not reviewed): SPY" in logs
    assert "thesis: no open positions have a user thesis yet — skip." in logs
    assert not any("no held name has a thesis" in m for m in logs)


def test_run_thesis_quiet_when_everything_is_covered(monkeypatch):
    import cron_runner as cr
    now_et, logs = _harness(monkeypatch, cr, held=["AAPL"], reviewable=["AAPL"],
                            thesis_for=["AAPL"])
    assert cr._run_thesis(now_et, force=True) == 0
    assert not any("held, no thesis" in m or "price data failed" in m
                   or "context notes" in m or "review dropped" in m for m in logs)


def test_run_thesis_partial_llm_drop_is_logged_and_stays_green(monkeypatch):
    import cron_runner as cr
    now_et, logs = _harness(
        monkeypatch, cr, held=["AAPL", "TSLA"], reviewable=["AAPL", "TSLA"],
        thesis_for=["AAPL", "TSLA"], batch=["AAPL"],
        dropped_to_report=[("TSLA", "reply cut off at max_tokens")])
    assert cr._run_thesis(now_et, force=True) == 0
    assert ("thesis: review dropped (not saved; lane stays green): "
            "TSLA [reply cut off at max_tokens]") in logs
    assert cr._LAST_LANE_FAILURE_DETAIL is None


def test_run_thesis_coverage_failure_never_changes_rc(monkeypatch):
    import cron_runner as cr
    from stock_analyzer import thesis_review_status
    now_et, logs = _harness(monkeypatch, cr, held=["AAPL"], reviewable=["AAPL"],
                            thesis_for=["AAPL"])
    def _boom(*_a, **_k):
        raise RuntimeError("x")
    monkeypatch.setattr(thesis_review_status, "lane_coverage", _boom)
    assert cr._run_thesis(now_et, force=True) == 0
    assert "thesis: coverage log FAILED — continuing" in logs

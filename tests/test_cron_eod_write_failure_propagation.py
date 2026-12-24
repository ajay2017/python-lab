"""Regression guard for the 2026-09-21 app-review's Defect #2: `_run_eod`
used to return 0 unconditionally (unless the ENTIRE run was blocked by a
full DB outage), so a heartbeat of "ok" could coexist with any of its
several independent writes (account_daily_snapshot, portfolio_risk_
snapshot, rec_events, sentiment_snapshot, daily_regime, model_predictions)
having silently failed. `_run_eod` now accumulates real failures into a
`failures` list (mirroring `_run_maintenance`'s own established pattern)
and returns 1 -- with `_LAST_LANE_FAILURE_DETAIL` set -- when any genuine
failure occurred, while still returning 0 on a day where every step
legitimately had nothing to write (0 qualifying rec_events rows, no held
tickers for sentiment, etc.) — those must NEVER be misread as a failure.
"""
import datetime

import pytest

import cron_runner as cr

NOW = datetime.datetime(2026, 9, 21, 17, 30)


def _payload(**overrides):
    payload = {
        "snapshot_rows": [],
        "port_df": None,
        "port_risk": None,
        "held_data": {},
        "pullback": None,
        "built_at": "2026-09-21T17:30:00",
        "errors": [],
    }
    payload.update(overrides)
    # N1 C4: compute_eod always returns the provenance pair. Defaults mirror a
    # healthy run (max id read, book = the priced rows); a missing pair would
    # (correctly) flip the heartbeat, so it is opt-out via overrides.
    payload.setdefault("journal_max_trade_id", 1)
    payload.setdefault("book_positions", {
        r["ticker"]: {"shares": r["shares"], "close": r["close_price"]}
        for r in payload["snapshot_rows"]})
    # Default: the book is exactly what got priced (no partial outage), the
    # same shape compute_eod returns on a healthy run. Tests exercising the
    # 2026-10-12 partial-outage guard pass held_tickers explicitly.
    # Mirrors compute_eod exactly: on a non-ok `reason` it returns early with
    # NO held_tickers key (review blocking #1 -- an always-injected default
    # hid an all-cash book failing the lane).
    if "held_tickers" not in overrides and "reason" not in overrides:
        payload["held_tickers"] = [r["ticker"] for r in payload["snapshot_rows"]]
    return payload


def _patch_defaults(monkeypatch, **overrides):
    """Every dependency defaults to a clean success/no-op so a test only
    needs to override the one thing it's exercising."""
    defaults = {
        "compute_eod": lambda **_k: _payload(),
        "compute_account_snapshot": lambda *_a, **_k: {"gross_book": 0.0, "leverage": None},
        "build_portfolio_risk_snapshot": lambda *_a, **_k: {"portfolio_beta": None, "top_sector": None},
        "build_rec_event_rows": lambda *_a, **_k: [],
        "_write_live_vol_predictions": lambda *_a, **_k: {"candidates": 0, "saved": 0, "error": None},
        "_mature_vol_predictions": lambda *_a, **_k: {"candidates": 0, "saved": 0, "error": None},
        "_write_live_earnings_predictions": lambda *_a, **_k: {
            "candidates": 0, "saved": 0, "error": None,
            "skip_unknown_timing": 0, "skip_survivorship": 0,
        },
        "_mature_earnings_predictions": lambda *_a, **_k: {
            "candidates": 0, "matured": 0, "withdrawn": 0, "error": None,
        },
        "_notify_failure": lambda *_a, **_k: None,
    }
    defaults.update(overrides)
    for name, fn in defaults.items():
        monkeypatch.setattr(cr, name, fn)
    # N1 C5: the automatic account-row repair is its own tested unit
    # (test_account_snapshot_autorepair.py); default it to a clean no-op here.
    monkeypatch.setattr(cr._acct_autorepair, "run_auto_repair",
                        lambda *_a, **_k: {"ok": True, "since": "x", "checked": 0, "applied": [],
                                          "failed": [], "refusals": [], "error": None})
    monkeypatch.setattr(cr.db, "load_account_cash", lambda: None)
    monkeypatch.setattr(cr.db, "save_account_daily_snapshot", lambda *_a, **_k: True)
    monkeypatch.setattr(cr.db, "save_portfolio_risk_snapshot", lambda *_a, **_k: True)
    monkeypatch.setattr(cr.db, "load_trades", lambda: None)
    monkeypatch.setattr(cr.db, "save_rec_events", lambda *_a, **_k: {"saved": 0, "error": None})
    monkeypatch.setattr(cr.db, "save_daily_snapshot", lambda *_a, **_k: True)
    monkeypatch.setattr(cr.db, "save_sentiment_snapshot", lambda *_a, **_k: True)
    monkeypatch.setattr(cr.db, "save_daily_regime", lambda *_a, **_k: True)
    monkeypatch.setattr(
        "stock_analyzer.reference_data.resolve_universe_or_none",
        lambda name: ({}, "ok", None),
    )
    monkeypatch.setattr(
        "stock_analyzer.macro_calendar.detect_macro_regime",
        lambda *_a, **_k: {"regime": "neutral"},
    )


def _run(monkeypatch, **overrides):
    _patch_defaults(monkeypatch, **overrides)
    return cr._run_eod(NOW, force=True)


# ── Clean run ────────────────────────────────────────────────────────────────

def test_all_writes_succeed_returns_zero(monkeypatch):
    assert _run(monkeypatch) == 0
    assert cr._LAST_LANE_FAILURE_DETAIL is None


def test_everything_legitimately_empty_still_returns_zero(monkeypatch):
    """A day with no holdings, no qualifying recs, no held tickers for
    sentiment -- every step has nothing to do, none of that is a failure."""
    rc = _run(monkeypatch, compute_eod=lambda **_k: _payload(
        snapshot_rows=[], held_data={}, port_df=None,
    ))
    assert rc == 0
    assert cr._LAST_LANE_FAILURE_DETAIL is None


# ── daily_snapshot ───────────────────────────────────────────────────────────

def test_daily_snapshot_write_failure_sets_rc(monkeypatch):
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: _payload(
        snapshot_rows=[{"ticker": "AAPL", "shares": 10, "close_price": 200.0}],
    ))
    monkeypatch.setattr(cr.db, "save_daily_snapshot", lambda *_a, **_k: False)
    rc = cr._run_eod(NOW, force=True)
    assert rc == 1
    assert "daily_snapshot" in cr._LAST_LANE_FAILURE_DETAIL


def test_daily_snapshot_no_positions_is_not_a_failure(monkeypatch):
    """rows=[] (no holdings) must never be conflated with a write failure --
    save_daily_snapshot is never even called in that case."""
    called = []
    _patch_defaults(monkeypatch)
    monkeypatch.setattr(cr.db, "save_daily_snapshot", lambda *_a, **_k: called.append(1) or False)
    rc = cr._run_eod(NOW, force=True)
    assert rc == 0
    assert called == []


# ── account_daily_snapshot ───────────────────────────────────────────────────

def test_account_daily_snapshot_write_failure_sets_rc(monkeypatch):
    _patch_defaults(monkeypatch)
    monkeypatch.setattr(cr.db, "save_account_daily_snapshot", lambda *_a, **_k: False)
    rc = cr._run_eod(NOW, force=True)
    assert rc == 1
    assert "account_daily_snapshot" in cr._LAST_LANE_FAILURE_DETAIL


def test_account_daily_snapshot_exception_sets_rc(monkeypatch):
    _patch_defaults(monkeypatch, compute_account_snapshot=lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("boom")))
    rc = cr._run_eod(NOW, force=True)
    assert rc == 1
    assert "account_daily_snapshot" in cr._LAST_LANE_FAILURE_DETAIL


# ── portfolio_risk_snapshot ──────────────────────────────────────────────────

def test_portfolio_risk_snapshot_write_failure_sets_rc(monkeypatch):
    _patch_defaults(monkeypatch)
    monkeypatch.setattr(cr.db, "save_portfolio_risk_snapshot", lambda *_a, **_k: False)
    rc = cr._run_eod(NOW, force=True)
    assert rc == 1
    assert "portfolio_risk_snapshot" in cr._LAST_LANE_FAILURE_DETAIL


# ── held_tickers pass-through / correlation-claim-verification follow-on
# (2026-10-09, "screens disclose, records withhold") ────────────────────────

def test_h8_cron_forwards_held_tickers_not_held_data_keys(monkeypatch):
    """H8 — the cron must pass held_tickers=payload["held_tickers"] straight
    through to build_portfolio_risk_snapshot, never held_data's own keys.
    held_data deliberately lacks "BAD" (its bundle failed upstream) while
    held_tickers names both — the two genuinely differ here, otherwise this
    test would pass even if the cron were wired to the wrong source."""
    captured = {}

    def _capture(snapshot_date, port_df, port_risk, held_data,
                 held_tickers=None, diagnostics=None):
        captured["held_tickers"] = held_tickers
        captured["held_data_keys"] = list((held_data or {}).keys())
        if isinstance(diagnostics, dict):
            diagnostics.update(corr_unchecked=None, corr_n_obs=None, corr_withheld=False)
        return {"portfolio_beta": None, "top_sector": None}

    _patch_defaults(
        monkeypatch,
        compute_eod=lambda **_k: _payload(
            held_data={"AAPL": {}}, held_tickers=["AAPL", "BAD"],
        ),
        build_portfolio_risk_snapshot=_capture,
    )
    rc = cr._run_eod(NOW, force=True)
    # Since 2026-10-12 (3A') an unpriced holding is a partial price outage:
    # the lane fails. The forwarding contract this test pins is unchanged.
    assert rc == 1
    assert "partial_price_outage" in cr._LAST_LANE_FAILURE_DETAIL
    assert captured["held_tickers"] == ["AAPL", "BAD"]
    assert captured["held_data_keys"] == ["AAPL"]
    assert captured["held_tickers"] != captured["held_data_keys"]


def test_h9_withheld_correlation_is_not_a_failure_but_is_logged(monkeypatch, capsys):
    """H9 — a day whose correlation reading is withheld as unverified must
    still return rc=0, must NOT add "portfolio_risk_snapshot" to the
    failures list (a legitimately conditional outcome is not a failure, per
    that lane's own established convention), and must log exactly why."""
    def _withheld_build(snapshot_date, port_df, port_risk, held_data,
                         held_tickers=None, diagnostics=None):
        if isinstance(diagnostics, dict):
            diagnostics.update(
                corr_unchecked=["BAD"], corr_n_obs=0, corr_withheld=True,
            )
        return {"portfolio_beta": 1.1, "top_sector": "Tech"}

    # Every holding priced (2026-10-12): an UNPRICED holding is now a partial
    # price outage and fails the lane on its own (see the 3A' tests below).
    # What stays non-failing is F-292's other case -- the book is fully
    # priced but the correlation reading is still withheld (e.g. a thin
    # overlapping sample). That is the case this test now pins.
    _patch_defaults(
        monkeypatch,
        compute_eod=lambda **_k: _payload(
            snapshot_rows=[{"ticker": "AAPL", "shares": 10, "close_price": 200.0},
                           {"ticker": "BAD", "shares": 5, "close_price": 50.0}],
            held_tickers=["AAPL", "BAD"],
        ),
        build_portfolio_risk_snapshot=_withheld_build,
    )
    rc = cr._run_eod(NOW, force=True)
    out = capsys.readouterr().out

    assert rc == 0
    assert cr._LAST_LANE_FAILURE_DETAIL is None
    assert "withheld" in out
    assert "BAD" in out


# ── rec_events ───────────────────────────────────────────────────────────────

def test_rec_events_zero_qualifying_rows_is_not_a_failure(monkeypatch):
    rc = _run(monkeypatch, build_rec_event_rows=lambda *_a, **_k: [])
    assert rc == 0


def test_rec_events_write_failure_when_rows_present_sets_rc(monkeypatch):
    _patch_defaults(monkeypatch, build_rec_event_rows=lambda *_a, **_k: [{"ticker": "AAPL"}])
    monkeypatch.setattr(cr.db, "save_rec_events", lambda *_a, **_k: {"saved": 0, "error": "offline"})
    rc = cr._run_eod(NOW, force=True)
    assert rc == 1
    assert "rec_events" in cr._LAST_LANE_FAILURE_DETAIL


def test_rec_events_generator_exception_sets_rc(monkeypatch):
    rc = _run(monkeypatch, build_rec_event_rows=lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert rc == 1
    assert "rec_events" in cr._LAST_LANE_FAILURE_DETAIL


# ── sentiment_snapshot ───────────────────────────────────────────────────────

def test_sentiment_snapshot_no_held_data_is_not_a_failure(monkeypatch):
    rc = _run(monkeypatch, compute_eod=lambda **_k: _payload(held_data={}))
    assert rc == 0


def test_sentiment_snapshot_only_malformed_bundles_is_not_a_failure(monkeypatch):
    """held_data is non-empty but every bundle is malformed (non-dict) --
    _snap_sentiment_rows ends up empty, which is legitimate, not a DB
    failure (save_sentiment_snapshot itself returns False for both cases,
    so this must be checked BEFORE calling it)."""
    called = []
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: _payload(held_data={"AAPL": "not-a-dict"}))
    monkeypatch.setattr(cr.db, "save_sentiment_snapshot", lambda *_a, **_k: called.append(1) or False)
    rc = cr._run_eod(NOW, force=True)
    assert rc == 0
    assert called == []


def test_sentiment_snapshot_write_failure_when_rows_present_sets_rc(monkeypatch):
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: _payload(
        # A real reading needs a scored headline: since 2026-10-14 a bundle with
        # headlines=[] is a fabricated neutral and is withheld as None.
        held_data={"AAPL": {"avg_sent": 0.1, "s_score": 0.2,
                            "headlines": [{"title": "x", "score": 0.1}]}},
    ))
    monkeypatch.setattr(cr.db, "save_sentiment_snapshot", lambda *_a, **_k: False)
    rc = cr._run_eod(NOW, force=True)
    assert rc == 1
    assert "sentiment_snapshot" in cr._LAST_LANE_FAILURE_DETAIL


def test_sentiment_snapshot_no_usable_reading_is_not_a_failure(monkeypatch):
    """2026-09-21 reviewer finding on this same fix: a bundle IS present and
    dict-shaped, but carries no VADER reading (avg_sent=None) AND Finnhub
    has nothing either (bullish_pct=None) -- db.save_sentiment_snapshot()
    would itself drop this row internally (db.py:1682-1684) and return
    False, indistinguishable from a real DB failure by return value alone.
    Must be filtered out BEFORE calling save, or a low-news day + a Finnhub
    outage would over-alert a healthy DB as "failed" -- same false-positive
    direction as the malformed-bundle case above, different trigger."""
    called = []
    monkeypatch.setattr(
        "stock_analyzer.news_sentiment.fetch_sentiment_for_tickers",
        lambda tickers: {t: {} for t in tickers},
    )
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: _payload(
        held_data={"AAPL": {"avg_sent": None, "s_score": None, "headlines": []}},
    ))
    monkeypatch.setattr(cr.db, "save_sentiment_snapshot", lambda *_a, **_k: called.append(1) or False)
    rc = cr._run_eod(NOW, force=True)
    assert rc == 0
    assert called == []


# ── daily_regime ─────────────────────────────────────────────────────────────

def test_daily_regime_write_failure_sets_rc(monkeypatch):
    _patch_defaults(monkeypatch)
    monkeypatch.setattr(cr.db, "save_daily_regime", lambda *_a, **_k: False)
    rc = cr._run_eod(NOW, force=True)
    assert rc == 1
    assert "daily_regime" in cr._LAST_LANE_FAILURE_DETAIL


def test_daily_regime_detection_exception_sets_rc(monkeypatch):
    _patch_defaults(monkeypatch)
    monkeypatch.setattr(
        "stock_analyzer.macro_calendar.detect_macro_regime",
        lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("FRED down")),
    )
    rc = cr._run_eod(NOW, force=True)
    assert rc == 1
    assert "daily_regime" in cr._LAST_LANE_FAILURE_DETAIL


# ── model_predictions (4 independent sub-steps) ─────────────────────────────

def test_model_predictions_zero_candidates_is_not_a_failure(monkeypatch):
    rc = _run(monkeypatch)
    assert rc == 0


def test_model_predictions_live_vol_error_sets_rc(monkeypatch):
    rc = _run(monkeypatch, _write_live_vol_predictions=lambda *_a, **_k: {
        "candidates": 3, "saved": 0, "error": "db offline",
    })
    assert rc == 1
    assert "model_predictions (live)" in cr._LAST_LANE_FAILURE_DETAIL


def test_model_predictions_maturation_vol_error_sets_rc(monkeypatch):
    rc = _run(monkeypatch, _mature_vol_predictions=lambda *_a, **_k: {
        "candidates": 2, "saved": 0, "error": "db offline",
    })
    assert rc == 1
    assert "model_predictions (maturation)" in cr._LAST_LANE_FAILURE_DETAIL


def test_model_predictions_earnings_live_error_sets_rc(monkeypatch):
    rc = _run(monkeypatch, _write_live_earnings_predictions=lambda *_a, **_k: {
        "candidates": 1, "saved": 0, "error": "db offline",
        "skip_unknown_timing": 0, "skip_survivorship": 0,
    })
    assert rc == 1
    assert "model_predictions (earnings, live)" in cr._LAST_LANE_FAILURE_DETAIL


def test_model_predictions_earnings_maturation_error_sets_rc(monkeypatch):
    rc = _run(monkeypatch, _mature_earnings_predictions=lambda *_a, **_k: {
        "candidates": 1, "matured": 0, "withdrawn": 0, "error": "db offline",
    })
    assert rc == 1
    assert "model_predictions (earnings, maturation)" in cr._LAST_LANE_FAILURE_DETAIL


def test_model_predictions_exception_sets_rc(monkeypatch):
    rc = _run(monkeypatch, _write_live_vol_predictions=lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert rc == 1
    assert "model_predictions (live)" in cr._LAST_LANE_FAILURE_DETAIL


# ── Aggregation / notification ──────────────────────────────────────────────

def test_multiple_failures_all_recorded_in_detail(monkeypatch):
    _patch_defaults(monkeypatch)
    monkeypatch.setattr(cr.db, "save_account_daily_snapshot", lambda *_a, **_k: False)
    monkeypatch.setattr(cr.db, "save_daily_regime", lambda *_a, **_k: False)
    rc = cr._run_eod(NOW, force=True)
    assert rc == 1
    assert "account_daily_snapshot" in cr._LAST_LANE_FAILURE_DETAIL
    assert "daily_regime" in cr._LAST_LANE_FAILURE_DETAIL


def test_notify_failure_called_once_on_failure_never_on_success(monkeypatch):
    calls = []
    _patch_defaults(monkeypatch, _notify_failure=lambda *a, **k: calls.append(a))
    monkeypatch.setattr(cr.db, "save_daily_regime", lambda *_a, **_k: False)
    rc = cr._run_eod(NOW, force=True)
    assert rc == 1
    assert len(calls) == 1
    assert calls[0][0] == "eod"

    calls.clear()
    cr._LAST_LANE_FAILURE_DETAIL = None
    rc2 = _run(monkeypatch, _notify_failure=lambda *a, **k: calls.append(a))
    assert rc2 == 0
    assert calls == []


def test_h8b_none_held_tickers_is_forwarded_not_substituted(monkeypatch):
    """A None held_tickers must reach the builder AS None, never swapped for
    held_data's keys.

    Opus review 2026-10-09: an `or list(held_data)` fallback in the cron
    SURVIVED every other test, because in all currently-reachable states the
    two behave identically -- on the ok path held_tickers is always a
    non-empty list, and on not-ok paths held_data is absent too. So the
    comment in cron_runner claiming the missing `or` protects something was
    asserting an untested property.

    This constructs the state that `or` would actually corrupt: None
    held_tickers alongside a NON-empty held_data. Under an `or` fallback the
    builder would receive ["AAPL"] and verify a reading whose expected set was
    never known -- i.e. silently re-introducing the circularity this whole
    commit exists to remove. Forwarding None instead makes
    correlation_unchecked return None and the reading is withheld, which is
    the honest answer.
    """
    captured = {}

    def _capture(snapshot_date, port_df, port_risk, held_data,
                 held_tickers=None, diagnostics=None):
        captured["held_tickers"] = held_tickers
        captured["held_data_keys"] = list((held_data or {}).keys())
        if isinstance(diagnostics, dict):
            diagnostics.update(corr_unchecked=None, corr_n_obs=None, corr_withheld=True)
        return {"portfolio_beta": 1.1, "top_sector": "Tech"}

    _patch_defaults(
        monkeypatch,
        compute_eod=lambda **_k: _payload(
            held_data={"AAPL": {}}, held_tickers=None,
        ),
        build_portfolio_risk_snapshot=_capture,
    )
    rc = cr._run_eod(NOW, force=True)
    # 2026-10-12 (3A'): an unknown book can't be verified as fully priced.
    assert rc == 1
    assert "coverage unverified" in cr._LAST_LANE_FAILURE_DETAIL
    # The control: held_data really is non-empty, so an `or` fallback would
    # have had something to substitute. Without this, the assertion below
    # could pass simply because there was nothing to fall back to.
    assert captured["held_data_keys"] == ["AAPL"]
    assert captured["held_tickers"] is None, (
        "cron substituted a fallback for a None held_tickers -- that silently "
        "restores the held_data circularity this commit removes."
    )


# ── 2026-10-11 audit D-M1: a price-provider outage must not write a fake book ─
#
# On `no_bundles` / `empty_port_df` the holdings WERE read but could not be
# priced, so `snapshot_rows` is [] exactly as on a genuinely empty book. Steps
# 1b-1d used to run anyway and persist gross_book=0 / net_equity=-debit as a
# real day of leverage history, with the lane reporting green.

def _spy_book_writes(monkeypatch):
    calls = {"account": 0, "risk": 0, "rec_events": 0}
    monkeypatch.setattr(cr, "compute_account_snapshot",
                        lambda *_a, **_k: calls.__setitem__("account", calls["account"] + 1)
                        or {"gross_book": 0.0, "leverage": None})
    monkeypatch.setattr(cr, "build_portfolio_risk_snapshot",
                        lambda *_a, **_k: calls.__setitem__("risk", calls["risk"] + 1)
                        or {"portfolio_beta": None, "top_sector": None})
    monkeypatch.setattr(cr, "build_rec_event_rows",
                        lambda *_a, **_k: calls.__setitem__("rec_events", calls["rec_events"] + 1)
                        or [])
    return calls



@pytest.mark.parametrize("reason", ["no_bundles", "empty_port_df"])
def test_price_outage_skips_book_writes_and_fails_the_lane(monkeypatch, reason):
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: _payload(
        reason=reason, errors=["no holdings could be loaded"],
    ))
    calls = _spy_book_writes(monkeypatch)
    saved = []
    monkeypatch.setattr(cr.db, "save_account_daily_snapshot",
                        lambda *a, **_k: saved.append(a) or True)
    rc = cr._run_eod(NOW, force=True)
    assert rc == 1
    assert calls == {"account": 0, "risk": 0, "rec_events": 0}
    assert saved == []
    assert f"price_outage: {reason}" in cr._LAST_LANE_FAILURE_DETAIL


def test_no_holdings_is_a_real_book_and_still_writes(monkeypatch):
    """An all-cash account is a genuine state, not an outage: the account
    snapshot must still be written and the lane stays green."""
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: _payload(
        reason="no_holdings", errors=["no holdings"],
    ))
    calls = _spy_book_writes(monkeypatch)
    rc = cr._run_eod(NOW, force=True)
    assert rc == 0
    assert cr._LAST_LANE_FAILURE_DETAIL is None
    assert calls == {"account": 1, "risk": 1, "rec_events": 1}


def test_normal_run_still_reaches_every_book_write(monkeypatch):
    """No reason on the payload (the ordinary path) must be unaffected."""
    _patch_defaults(monkeypatch)
    calls = _spy_book_writes(monkeypatch)
    assert cr._run_eod(NOW, force=True) == 0
    assert calls == {"account": 1, "risk": 1, "rec_events": 1}



# ── 2026-10-12 (D-M1 review follow-up, owner decision 3A'): PARTIAL outage ──
#
# Some holdings read fine but could not be priced. Skip the account row
# (gross_book is NOT NULL; an understated book must not be stored), blank
# the risk row's book-derived fields, fail the lane.

def _partial_payload(**overrides):
    return _payload(
        snapshot_rows=[{"ticker": "AAPL", "shares": 10, "close_price": 200.0}],
        held_tickers=["AAPL", "MSFT"],
        **overrides,
    )


def test_partial_outage_skips_account_row_blanks_risk_book_fields_and_fails(monkeypatch):
    saved_risk = []
    _patch_defaults(
        monkeypatch,
        compute_eod=lambda **_k: _partial_payload(),
        build_portfolio_risk_snapshot=lambda *_a, **_k: {
            "portfolio_beta": 1.4, "top_sector": "Tech", "top_sector_pct": 80.0,
            "max_single_name_pct": 60.0, "avg_pairwise_corr": None,
            "diversification_score": None, "corr_coverage_n": 120,
        },
    )
    acct_called = []
    monkeypatch.setattr(cr, "compute_account_snapshot",
                        lambda *_a, **_k: acct_called.append(1) or {"gross_book": 2000.0, "leverage": 9.9})
    monkeypatch.setattr(cr.db, "save_portfolio_risk_snapshot",
                        lambda row: saved_risk.append(dict(row)) or True)
    rc = cr._run_eod(NOW, force=True)
    assert rc == 1
    assert "partial_price_outage" in cr._LAST_LANE_FAILURE_DETAIL
    assert "MSFT" in cr._LAST_LANE_FAILURE_DETAIL
    assert acct_called == [], "an understated account row must not even be built"
    assert len(saved_risk) == 1
    row = saved_risk[0]
    for k in ("portfolio_beta", "top_sector", "top_sector_pct", "max_single_name_pct"):
        assert row[k] is None, k
    assert row["corr_coverage_n"] == 120, "a true fact about the inputs is kept"


def test_fully_priced_book_still_writes_account_and_risk_rows(monkeypatch):
    saved_risk = []
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: _payload(
        snapshot_rows=[{"ticker": "AAPL", "shares": 10, "close_price": 200.0}],
        held_tickers=["aapl "],          # case / whitespace normalised
    ))
    acct_called = []
    monkeypatch.setattr(cr, "compute_account_snapshot",
                        lambda *_a, **_k: acct_called.append(1) or {"gross_book": 2000.0, "leverage": 1.0})
    monkeypatch.setattr(cr, "build_portfolio_risk_snapshot",
                        lambda *_a, **_k: {"portfolio_beta": 1.1, "top_sector": "Tech"})
    monkeypatch.setattr(cr.db, "save_portfolio_risk_snapshot",
                        lambda row: saved_risk.append(dict(row)) or True)
    assert cr._run_eod(NOW, force=True) == 0
    assert acct_called == [1]
    assert saved_risk[0]["portfolio_beta"] == 1.1


def test_partial_outage_detail_caps_a_long_ticker_list(monkeypatch):
    held = [f"T{i}" for i in range(12)]
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: _payload(
        snapshot_rows=[], held_tickers=held))
    assert cr._run_eod(NOW, force=True) == 1
    assert "12 holding(s) unpriced" in cr._LAST_LANE_FAILURE_DETAIL
    assert "..." in cr._LAST_LANE_FAILURE_DETAIL
    # sorted as text: T0, T1, T10, T11, T2..T5 are the first 8 shown
    assert "T5" in cr._LAST_LANE_FAILURE_DETAIL and "T9" not in cr._LAST_LANE_FAILURE_DETAIL


def test_real_no_holdings_payload_still_writes_and_stays_green(monkeypatch):
    """The exact shape compute_eod returns for an all-cash book: no
    held_tickers key. Must NOT read as 'coverage unverified' (blocking #1)."""
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: {
        "snapshot_rows": [], "pullback": None, "built_at": "x",
        "errors": ["no holdings"], "reason": "no_holdings",
        "journal_max_trade_id": 1, "book_positions": {}})
    calls = _spy_book_writes(monkeypatch)
    assert cr._run_eod(NOW, force=True) == 0
    assert cr._LAST_LANE_FAILURE_DETAIL is None
    assert calls["account"] == 1


@pytest.mark.parametrize("reason", ["no_bundles", "empty_port_df"])
def test_real_total_outage_payload_counts_once_not_as_partial(monkeypatch, reason):
    """No held_tickers key, as compute_eod returns it. Exactly one
    price_outage entry; the partial guard must not double-count."""
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: {
        "snapshot_rows": [], "pullback": None, "built_at": "x",
        "errors": ["no holdings could be loaded"], "reason": reason})
    assert cr._run_eod(NOW, force=True) == 1
    detail = cr._LAST_LANE_FAILURE_DETAIL
    assert detail.count("price_outage") == 1
    assert "partial_price_outage" not in detail


def test_sub_one_share_lot_priced_in_port_df_is_not_a_partial_outage(monkeypatch):
    """build_portfolio_df stores int(shares), so a 0.4-share lot drops out of
    snapshot_rows although it WAS priced. The priced set must come from
    port_df (blocking #2), or a DRIP remnant would go red every day."""
    import pandas as pd
    port_df = pd.DataFrame([{"Ticker": "AAPL", "Price": 200.0, "Shares": 10},
                            {"Ticker": "BKNG", "Price": 4800.0, "Shares": 0}])
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: _payload(
        snapshot_rows=[{"ticker": "AAPL", "shares": 10, "close_price": 200.0}],
        held_tickers=["AAPL", "BKNG"], port_df=port_df))
    calls = _spy_book_writes(monkeypatch)
    assert cr._run_eod(NOW, force=True) == 0
    assert calls["account"] == 1


def test_a_holding_with_no_price_in_port_df_is_still_a_partial_outage(monkeypatch):
    import pandas as pd
    port_df = pd.DataFrame([{"Ticker": "AAPL", "Price": 200.0, "Shares": 10},
                            {"Ticker": "BKNG", "Price": float("nan"), "Shares": 1}])
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: _payload(
        snapshot_rows=[{"ticker": "AAPL", "shares": 10, "close_price": 200.0}],
        held_tickers=["AAPL", "BKNG"], port_df=port_df))
    assert cr._run_eod(NOW, force=True) == 1
    assert "BKNG" in cr._LAST_LANE_FAILURE_DETAIL


def test_eod_passes_the_true_gross_book_to_the_account_snapshot(monkeypatch):
    """The cron must forward compute_eod's gross_book (raw-share Market Value),
    not let compute_account_snapshot re-sum the truncated rows."""
    seen = {}
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: _payload(
        snapshot_rows=[{"ticker": "AAPL", "shares": 10, "close_price": 200.0}],
        gross_book=2120.0))
    monkeypatch.setattr(cr, "compute_account_snapshot",
                        lambda *_a, **k: seen.update(k) or {"gross_book": k.get("gross_book"), "leverage": None})
    assert cr._run_eod(NOW, force=True) == 0
    assert seen.get("gross_book") == 2120.0


# ── 2026-10-14: the snapshot sweep's held set (write_guards review) ─────────

def _capture_snapshot(monkeypatch):
    seen = {}
    monkeypatch.setattr(cr.db, "save_daily_snapshot",
                        lambda d, rows, **k: seen.update(k, rows=[r["ticker"] for r in rows]) or True)
    return seen


def test_snapshot_sweep_gets_the_holdings_list_not_the_priced_rows(monkeypatch):
    """held_tickers must be compute_eod's holdings-table list. Rows lack the
    unpriced MSFT; passing a set built from rows would sweep MSFT as sold --
    the MU 2026-06-25 defect."""
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: _payload(
        snapshot_rows=[{"ticker": "AAPL", "shares": 10, "close_price": 200.0}],
        held_tickers=["AAPL", "MSFT"]))
    seen = _capture_snapshot(monkeypatch)
    cr._run_eod(NOW, force=True)
    assert seen["rows"] == ["AAPL"]
    assert seen["held_tickers"] == ["AAPL", "MSFT"]


def test_snapshot_sweep_held_set_unknown_is_forwarded_as_none(monkeypatch):
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: _payload(
        snapshot_rows=[{"ticker": "AAPL", "shares": 10, "close_price": 200.0}],
        held_tickers=None))
    seen = _capture_snapshot(monkeypatch)
    cr._run_eod(NOW, force=True)
    assert "held_tickers" in seen and seen["held_tickers"] is None


# ── 2026-10-14: no-headline sentiment is withheld, not stored as neutral ────

def _capture_sentiment(monkeypatch, finnhub):
    saved = []
    monkeypatch.setattr("stock_analyzer.news_sentiment.fetch_sentiment_for_tickers",
                        lambda tickers: {t: dict(finnhub) for t in tickers})
    monkeypatch.setattr(cr.db, "save_sentiment_snapshot",
                        lambda d, rows: saved.extend(rows) or True)
    return saved


def test_no_headline_vader_is_null_but_a_finnhub_reading_is_kept(monkeypatch):
    """analyze_news([]) gives avg_sent 0.0 -> s_score 50.0. That fabricated
    neutral used to be written as a measured VADER reading (170 prod rows)."""
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: _payload(
        held_data={"AAPL": {"avg_sent": 0.0, "s_score": 50.0, "headlines": []}}))
    saved = _capture_sentiment(monkeypatch, {"bullish_pct": 0.6})
    assert cr._run_eod(NOW, force=True) == 0
    assert len(saved) == 1
    assert saved[0]["vader_compound"] is None and saved[0]["vader_score"] is None
    assert saved[0]["bullish_pct"] == 0.6 and saved[0]["headline_count"] == 0


def test_no_headline_and_no_finnhub_writes_nothing_and_is_not_a_failure(monkeypatch):
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: _payload(
        held_data={"AAPL": {"avg_sent": 0.0, "s_score": 50.0, "headlines": []}}))
    saved = _capture_sentiment(monkeypatch, {})
    assert cr._run_eod(NOW, force=True) == 0
    assert saved == []


def test_scored_headlines_still_record_vader(monkeypatch):
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: _payload(
        held_data={"AAPL": {"avg_sent": 0.0, "s_score": 50.0,
                            "headlines": [{"title": "flat news", "score": 0.0}]}}))
    saved = _capture_sentiment(monkeypatch, {})
    assert cr._run_eod(NOW, force=True) == 0
    # A genuinely neutral SCORED day is a real 0.0, not withheld.
    assert saved[0]["vader_compound"] == 0.0 and saved[0]["vader_score"] == 50.0


# ── IndexDayChangeSiblings: an unread pullback check is logged, never "no pullback" ───────

def _run_pullback(monkeypatch, capsys, **payload_kw):
    sent, saved = [], []
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: _payload(**payload_kw))
    monkeypatch.setattr(cr, "_send_email", lambda *a, **k: sent.append(a) or True)
    monkeypatch.setattr(cr, "_dedup_state_or_log", lambda *_a, **_k: {})
    # only the pullback dedup row counts (other lanes' state writes are not this check's)
    monkeypatch.setattr(cr.db, "save_alert_state",
                        lambda *a, **k: saved.append((a, k)) or True)
    rc = cr._run_eod(NOW, force=True)
    saved = [c for c in saved if "pullback" in c[0] or "pullback" in c[1].values()]
    return rc, capsys.readouterr().out, sent, saved


@pytest.mark.parametrize("cause", [
    "Yahoo has no SPY close for Tue Dec 22, so tonight's move isn't one session",
    "Yahoo has no SPY close for Wed Dec 23 yet",
    "SPY's 6-month history couldn't be read",
])
def test_unread_pullback_check_logs_the_cause_sends_nothing_and_keeps_the_lane_green(
        monkeypatch, capsys, cause):
    rc, out, sent, saved = _run_pullback(
        monkeypatch, capsys, pullback_check={"state": "unread", "cause": cause})
    assert rc == 0 and cr._LAST_LANE_FAILURE_DETAIL is None          # failures unchanged
    assert f"pullback check not run: {cause}; no pullback email tonight." in out
    assert "no qualifying pullback today" not in out
    assert "pullback=unread" in out and "pullback_sent=False" in out
    assert sent == [] and saved == []                                # no send, no state save


def test_a_clear_pullback_check_still_logs_no_qualifying_pullback(monkeypatch, capsys):
    rc, out, sent, saved = _run_pullback(
        monkeypatch, capsys, pullback_check={"state": "clear", "cause": None})
    assert rc == 0 and "no qualifying pullback today." in out
    assert "pullback check not run" not in out and "pullback=unread" not in out


def test_a_run_that_priced_no_holdings_says_the_check_did_not_run(monkeypatch, capsys):
    rc, out, _sent, _saved = _run_pullback(monkeypatch, capsys, pullback_check=None)
    assert "pullback check not run: this run priced no holdings; no pullback email tonight." in out
    assert "pullback=unread" not in out


def test_an_older_payload_without_the_key_keeps_the_old_line(monkeypatch, capsys):
    rc, out, _sent, _saved = _run_pullback(monkeypatch, capsys)          # no pullback_check key
    assert "no qualifying pullback today." in out and "pullback check not run" not in out

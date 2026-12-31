"""CronBetaUnreadAppReads step 1: the wiring of `beta_unread_why` into the cron scan log.

Log only. The engine payloads carry one additive key, the cron prints one line from it, and no
hold, size or decision key changes with it.
"""
import ast
import copy
import inspect
from unittest.mock import patch

import pandas as pd
import pytest

import cron_runner as cr
from stock_analyzer import beta_read_cause as brc
from stock_analyzer import headless_alert_engine as hae
from tests.test_r7_c3_unpriced_share import (
    HIGH_TICK, _book, _cron_ctx, _risk, _run_picks, _run_watchlist)

pytestmark = pytest.mark.fast


# ── source pins: the key is in both payloads, the cron calls the logger ───────
def test_both_engine_payloads_carry_the_key():
    picks_src = inspect.getsource(hae.compute_morning_picks)
    wl_src = inspect.getsource(hae.compute_watchlist_entries)
    assert '"beta_unread_why": _beta_unread_why' in picks_src
    assert '"beta_unread_why": _beta_unread_why' in wl_src
    # the four early returns of the Watchlist payload carry it as None (WatchlistHeldSetIgnoresBroker
    # added the `held_unreadable` return: same None-valued keys as the other couldn't-build returns)
    assert wl_src.count('"beta_unread_why": None') == 4
    assert "_beta_read_cause.why(" in picks_src and "_beta_read_cause.why(" in wl_src


def test_the_cron_logs_the_watchlist_and_both_picks_lanes():
    scan = inspect.getsource(cr._run_scan)
    intraday = inspect.getsource(cr._run_intraday)
    assert '_log_beta_unread(_wle_payload, "watchlist")' in scan
    assert '_log_beta_unread(payload, "picks")' in scan
    assert '_log_beta_unread(payload, "picks")' in intraday


def test_the_scan_logs_the_picks_line_after_the_outage_guard():
    scan = inspect.getsource(cr._run_scan)
    assert scan.index('if payload.get("reason") == "db_unavailable"') < \
        scan.index('_log_beta_unread(payload, "picks")')


def test_the_logger_touches_no_failures_and_compares_no_constant():
    fn = ast.parse(inspect.getsource(cr._log_beta_unread)).body[0]
    fn.body = fn.body[1:]                       # drop the docstring (it names "failures")
    code = ast.dump(fn)
    assert "failures" not in code and "_notify" not in code and "Return" not in code
    assert "constants" not in code


# ── the logger ────────────────────────────────────────────────────────────────
def test_the_logger_logs_one_line_for_a_str(monkeypatch):
    got = []
    monkeypatch.setattr(cr, "_log", got.append)
    cr._log_beta_unread({"beta_unread_why": "the S&P 500 6-month history couldn't be read"},
                        "watchlist")
    assert got == ["watchlist: book beta unread: the S&P 500 6-month history couldn't be read"]
    got.clear()
    cr._log_beta_unread({"beta_unread_why": "x"}, "picks")
    assert got == ["picks: book beta unread: x"]


@pytest.mark.parametrize("payload", [
    None, "x", 5, [], {}, {"beta_unread_why": None}, {"beta_unread_why": ""},
    {"beta_unread_why": "   "}, {"beta_unread_why": 5}, {"beta_unread_why": ["a"]}])
def test_the_logger_is_silent_for_none_or_a_malformed_payload(monkeypatch, payload):
    got = []
    monkeypatch.setattr(cr, "_log", got.append)
    cr._log_beta_unread(payload, "picks")
    assert got == []


def test_the_logger_never_raises_even_with_a_broken_log(monkeypatch):
    def boom(_m):
        raise RuntimeError("log boom")
    monkeypatch.setattr(cr, "_log", boom)
    cr._log_beta_unread({"beta_unread_why": "x"}, "watchlist")


# ── the engine, driven end to end ─────────────────────────────────────────────
def test_picks_say_why_when_unpriced_holdings_blank_the_beta():
    rows, pdf = _book(15_000.0)
    picks = _run_picks(_cron_ctx(_risk(1.2), rows, pdf), HIGH_TICK)
    assert picks["beta_unread_why"].startswith("holdings without a price are")
    assert "NVDA" in picks["beta_unread_why"]


def test_picks_are_silent_when_the_beta_was_read():
    rows, pdf = _book(5_000.0)
    picks = _run_picks(_cron_ctx(_risk(1.2), rows, pdf), HIGH_TICK)
    assert picks["beta_unread_why"] is None


def test_picks_name_a_missing_return_series():
    rows, pdf = _book(5_000.0)
    picks = _run_picks(_cron_ctx(None, rows, pdf), HIGH_TICK)
    assert picks["beta_unread_why"] == (
        "the book's return series couldn't be built (no coverage could be built)")


def test_watchlist_says_why_when_unpriced_holdings_blank_the_beta():
    rows, pdf = _book(15_000.0)
    wl, _seen = _run_watchlist(_cron_ctx(_risk(1.2), rows, pdf), rows, HIGH_TICK)
    assert wl["beta_read"] is False
    assert wl["beta_unread_why"].startswith("holdings without a price are")


def test_watchlist_is_silent_when_the_beta_was_read():
    rows, pdf = _book(5_000.0)
    wl, _seen = _run_watchlist(_cron_ctx(_risk(1.2), rows, pdf), rows, HIGH_TICK)
    assert wl["beta_read"] is True and wl["beta_unread_why"] is None


def test_watchlist_names_a_book_that_could_not_be_built():
    rows, _pdf = _book(5_000.0)
    ctx = {"ok": False, "reason": "empty_port_df", "errors": ["no priced holdings"]}
    wl, _seen = _run_watchlist(ctx, rows, HIGH_TICK)
    assert wl["beta_unread_why"] == "the book couldn't be built (empty_port_df)"


def test_watchlist_is_silent_for_a_flat_book():
    rows, _pdf = _book(5_000.0)
    ctx = {"ok": False, "reason": "no_holdings", "errors": ["no holdings"]}
    wl, _seen = _run_watchlist(ctx, rows, HIGH_TICK)
    assert wl["beta_read"] is True and wl["beta_unread_why"] is None


def test_the_early_watchlist_returns_carry_the_key_as_none():
    with patch.object(hae.db, "load_watchlist_or_none", return_value=[]):
        out = hae.compute_watchlist_entries(ctx={"ok": False, "reason": "x", "errors": []})
    assert out["beta_unread_why"] is None
    with patch.object(hae.db, "load_watchlist_or_none", return_value=None):
        out = hae.compute_watchlist_entries(ctx={"ok": False, "reason": "x", "errors": []})
    assert out["beta_unread_why"] is None and out["reason"] == "db_unavailable"
    with patch.object(hae.db, "load_watchlist_or_none", return_value=["AAA"]), \
            patch.object(hae.db, "load_holdings_or_none", return_value=None):
        out = hae.compute_watchlist_entries(ctx={"ok": False, "reason": "x", "errors": []})
    assert out["beta_unread_why"] is None and out["reason"] == "db_unavailable"


# ── no decision changes ───────────────────────────────────────────────────────
_WL_DECISION_KEYS = ("entries", "reason", "gate_degraded", "still_ready", "entries_unchecked",
                     "n_ready_new", "fit_read", "beta_read", "fit_state", "checks_held",
                     "group_held", "stretch_held")


def test_the_watchlist_decision_keys_do_not_depend_on_the_cause_helper():
    rows, pdf = _book(15_000.0)
    ctx = _cron_ctx(_risk(1.2), rows, pdf)
    with_cause, _ = _run_watchlist(copy.copy(ctx), rows, HIGH_TICK)
    with patch.object(hae._beta_read_cause, "why", return_value=None):
        without_cause, _ = _run_watchlist(copy.copy(ctx), rows, HIGH_TICK)
    assert with_cause["beta_unread_why"] and without_cause["beta_unread_why"] is None
    for k in _WL_DECISION_KEYS:
        assert with_cause[k] == without_cause[k], k


def test_the_picks_decision_keys_do_not_depend_on_the_cause_helper():
    rows, pdf = _book(15_000.0)
    ctx = _cron_ctx(_risk(1.2), rows, pdf)
    with_cause = _run_picks(copy.copy(ctx), HIGH_TICK)
    with patch.object(hae._beta_read_cause, "why", return_value=None):
        without_cause = _run_picks(copy.copy(ctx), HIGH_TICK)
    assert with_cause["beta_unread_why"] and without_cause["beta_unread_why"] is None
    assert with_cause["fit_state"] == without_cause["fit_state"]
    assert with_cause["diag"] == without_cause["diag"]
    assert [p.get("ticker") for p in with_cause["picks"]] == \
        [p.get("ticker") for p in without_cause["picks"]]


def test_the_helper_never_changes_the_beta_fit_result():
    bf = {"portfolio_beta": None,
          "fit_state": {"state": "ready", "unpriced_sectors": {"Tech"}, "unpriced": {"NVDA": "Tech"}},
          "beta_unpriced": {"names": ["NVDA"], "unknown": [], "pct": 15.0, "combined_pct": 15.0}}
    risk = {"beta": None, "coverage": {"state": "full"}}
    cov = {"state": "full", "left_out": [{"ticker": "T", "reason": "no_prices", "weight_pct": 1.0}]}
    snap = copy.deepcopy((bf, risk, cov))
    brc.why(ctx_ok=True, ctx_reason=None, port_risk=risk, risk_coverage=cov,
            spy_present=True, beta_fit_result=bf)
    brc.why(ctx_ok=False, ctx_reason="x", port_risk=risk, risk_coverage=cov,
            spy_present=False, beta_fit_result=bf)
    assert (bf, risk, cov) == snap


# ── the positive line: book beta read, a name's own beta unread ───────────────
_POS = {"beta_unread_why": None, "portfolio_beta": 1.58,
        "checks_held": {"beta_unknown": ["GNRC", "AMAT"]}}


def test_the_positive_line_text():
    assert cr._watchlist_beta_read_line(_POS) == (
        "watchlist: book beta read 1.58; the held names' own beta was unread (GNRC, AMAT)")


def test_the_positive_line_is_silent_without_beta_unknown_names():
    for ch in ({"beta_unknown": []}, {}, {"fit_unknown": ["A"]}, None, "x"):
        assert cr._watchlist_beta_read_line({**_POS, "checks_held": ch}) is None


def test_the_positive_line_is_silent_when_the_book_beta_cause_is_set():
    assert cr._watchlist_beta_read_line({**_POS, "beta_unread_why": "the S&P 500"}) is None


@pytest.mark.parametrize("beta", [None, float("nan"), float("inf"), True, "1.5"])
def test_the_positive_line_is_silent_without_a_numeric_book_beta(beta):
    assert cr._watchlist_beta_read_line({**_POS, "portfolio_beta": beta}) is None


@pytest.mark.parametrize("payload", [None, "x", 5, []])
def test_the_positive_line_is_silent_for_a_malformed_payload(payload):
    assert cr._watchlist_beta_read_line(payload) is None


def test_the_positive_logger_logs_and_never_raises(monkeypatch):
    got = []
    monkeypatch.setattr(cr, "_log", got.append)
    cr._log_watchlist_beta_read(_POS)
    assert got == ["watchlist: book beta read 1.58; the held names' own beta was unread "
                   "(GNRC, AMAT)"]
    got.clear()
    cr._log_watchlist_beta_read({**_POS, "beta_unread_why": "x"})
    cr._log_watchlist_beta_read(None)
    assert got == []

    def boom(_m):
        raise RuntimeError("log boom")
    monkeypatch.setattr(cr, "_log", boom)
    cr._log_watchlist_beta_read(_POS)


def test_the_scan_wires_the_positive_line_after_the_cause_line():
    scan = inspect.getsource(cr._run_scan)
    assert scan.index('_log_beta_unread(_wle_payload, "watchlist")') < \
        scan.index("_log_watchlist_beta_read(_wle_payload)")


def test_the_watchlist_payload_carries_portfolio_beta():
    wl_src = inspect.getsource(hae.compute_watchlist_entries)
    assert '"portfolio_beta": portfolio_beta' in wl_src
    assert wl_src.count('"portfolio_beta": None}') == 3
    rows, pdf = _book(5_000.0)
    wl, _seen = _run_watchlist(_cron_ctx(_risk(1.2), rows, pdf), rows, HIGH_TICK)
    assert wl["portfolio_beta"] == 1.2
    rows, pdf = _book(15_000.0)
    wl, _seen = _run_watchlist(_cron_ctx(_risk(1.2), rows, pdf), rows, HIGH_TICK)
    assert wl["portfolio_beta"] is None


def test_an_empty_spy_frame_is_an_unread_history_at_both_engine_sites():
    for fn in (hae.compute_morning_picks, hae.compute_watchlist_entries):
        assert '_beta_read_cause.spy_read(ctx.get("spy_6mo"))' in inspect.getsource(fn)
    rows, pdf = _book(5_000.0)
    ctx = _cron_ctx(_risk(None), rows, pdf)        # a book series exists, its beta is unread
    ctx["spy_6mo"] = pd.DataFrame()
    wl, _seen = _run_watchlist(ctx, rows, HIGH_TICK)
    assert wl["beta_unread_why"] == "the S&P 500 6-month history couldn't be read"
    ctx["spy_6mo"] = pd.DataFrame({"Close": [1.0, 2.0]})
    wl, _seen = _run_watchlist(ctx, rows, HIGH_TICK)
    assert wl["beta_unread_why"].startswith("the book has ")

"""R1-A A1 (WatchlistQuietFailures x3 + VelocityUnread): a sell / safety check that could
not be read fails its lane (red heartbeat + the existing failure email) instead of only
logging. The decisions are pure (`watchlist_lane_checks`); the engine hands the cron two
typed payload fields (`entries_unchecked`, `n_ready_new`, `enter_now_capture_error`) so the
cron never parses `errors` strings. No network, no DB."""
import ast
import pathlib

import pytest

from stock_analyzer import watchlist_lane_checks as wlc
from tests._ast_cache import parse_file_cached
from tests.test_watchlist_entries_headless import (
    _run_watchlist_entries, _wl_card, _prior_enter_now_df,
)

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _payload(unchecked=None, n=2, err=None):
    return {"entries": [], "entries_unchecked": unchecked, "n_ready_new": n,
            "enter_now_capture_error": err}


# ═════════════════════ lane_failures (pure) ═══════════════════════════════════
def test_each_unchecked_code_alone_names_its_check_and_the_count():
    assert wlc.lane_failures(_payload(["prior_ready_list"], 3), False) == [
        "watchlist_entries_unchecked -- could not read yesterday's Ready list; "
        "3 Ready name(s) were held out of the morning email this run"]
    assert wlc.lane_failures(_payload(["sell_calls"], 1), False) == [
        "watchlist_entries_unchecked -- could not read today's sell calls; "
        "1 Ready name(s) were held out of the morning email this run"]
    assert wlc.lane_failures(_payload(["trades"], 2), False) == [
        "watchlist_entries_unchecked -- could not read today's trades; "
        "2 Ready name(s) were held out of the morning email this run"]


def test_all_three_codes_join_in_the_payload_order_into_one_failure():
    out = wlc.lane_failures(_payload(["prior_ready_list", "sell_calls", "trades"], 4), False)
    assert out == [
        "watchlist_entries_unchecked -- could not read yesterday's Ready list, "
        "today's sell calls, today's trades; 4 Ready name(s) were held out of the "
        "morning email this run"]


def test_an_unknown_code_prints_as_itself():
    out = wlc.lane_failures(_payload(["sell_calls", "mystery"], 1), False)
    assert "today's sell calls, mystery;" in out[0]


def test_nothing_ready_means_nothing_held_out_so_no_failure():
    assert wlc.lane_failures(_payload(["prior_ready_list"], 0), False) == []


def test_capture_error_alone_is_one_failure():
    out = wlc.lane_failures(_payload(None, 0, "relation missing"), False)
    assert out == ["enter_now_capture_failed -- relation missing; tomorrow's newly "
                   "Ready list may repeat today's names"]


def test_both_failures_together_come_unchecked_first_then_capture():
    out = wlc.lane_failures(_payload(["trades"], 2, "boom"), False)
    assert len(out) == 2
    assert out[0].startswith("watchlist_entries_unchecked -- ")
    assert out[1].startswith("enter_now_capture_failed -- boom;")


def test_capture_error_is_truncated_to_120_chars():
    out = wlc.lane_failures(_payload(None, 0, "x" * 300), False)
    assert out[0].startswith("enter_now_capture_failed -- " + "x" * 120 + ";")
    assert "x" * 121 not in out[0]


def test_crashed_run_returns_nothing_because_the_crash_line_already_covers_it():
    assert wlc.lane_failures(_payload(["trades"], 2, "boom"), True) == []


@pytest.mark.parametrize("bad", [None, "x", 5, [], ["a"]])
def test_a_non_dict_payload_returns_nothing(bad):
    assert wlc.lane_failures(bad, False) == []


def test_checks_never_ran_payload_returns_nothing():
    # early-return payloads carry entries_unchecked=None (the cron handles those paths)
    assert wlc.lane_failures(_payload(None, 0, None), False) == []
    assert wlc.lane_failures({"entries": None, "reason": "db_unavailable"}, False) == []


@pytest.mark.parametrize("unchecked,n,err", [
    ("trades", 2, None),        # a str, not a list
    ([], 2, None),              # all read
    (["trades"], None, None),   # count missing
    (["trades"], "2", None),    # count not an int
    (["trades"], True, None),   # a bool is not a count
    (None, 0, ""),              # empty capture error
    (None, 0, 5),               # capture error not a str
])
def test_garbage_fields_never_raise_and_never_fail_the_lane(unchecked, n, err):
    assert wlc.lane_failures(_payload(unchecked, n, err), False) == []


# ═════════════════════ velocity_failure / watch_tickers (pure) ════════════════
def test_unread_history_with_watch_names_fails():
    assert wlc.velocity_failure(["A", "B"], True, None) == (
        "velocity_check_unread -- the exit-signals history could not be read; "
        "acceleration alerts for 2 WATCH name(s) may be missing this run")


def test_unread_history_without_watch_names_is_log_only():
    assert wlc.velocity_failure([], True, None) is None


def test_exception_with_watch_names_fails_with_type_and_trimmed_message():
    line = wlc.velocity_failure(["A"], False, ValueError("y" * 200))
    assert line == ("velocity_check_crashed -- ValueError: " + "y" * 80
                    + "; acceleration alerts for 1 WATCH name(s) may be missing this run")


def test_exception_without_watch_names_is_log_only():
    assert wlc.velocity_failure([], False, RuntimeError("boom")) is None


def test_clean_read_is_none():
    assert wlc.velocity_failure(["A"], False, None) is None
    assert wlc.velocity_failure([], False, None) is None


def test_a_crash_wins_over_the_unread_flag():
    assert wlc.velocity_failure(["A"], True, KeyError("k")).startswith(
        "velocity_check_crashed -- KeyError:")


def test_watch_tickers_keeps_only_watch_tier_rows_with_a_ticker():
    sigs = [{"ticker": "A", "tier": "WATCH"}, {"ticker": "B", "tier": "TRIM"},
            {"ticker": "", "tier": "WATCH"}, {"tier": "WATCH"}, "junk", None,
            {"ticker": "C", "tier": "WATCH"}]
    assert wlc.watch_tickers(sigs) == ["A", "C"]


@pytest.mark.parametrize("bad", [None, "x", 5, {}, ()])
def test_watch_tickers_of_a_non_list_is_empty_and_never_raises(bad):
    assert wlc.watch_tickers(bad) == []


# ═════════════════════ wiring (AST, no test imports the lane harness) ═════════
def _func(tree, name):
    for n in ast.walk(tree):
        if isinstance(n, ast.FunctionDef) and n.name == name:
            return n
    raise AssertionError(f"{name} not found")


def _calls(fn, attr):
    return [c for c in ast.walk(fn) if isinstance(c, ast.Call)
            and isinstance(c.func, ast.Attribute) and c.func.attr == attr]


_CRON = parse_file_cached(ROOT / "cron_runner.py")


def test_run_scan_extends_failures_with_lane_failures():
    fn = _func(_CRON, "_run_scan")
    lf = _calls(fn, "lane_failures")
    assert any(isinstance(c.func.value, ast.Name) and c.func.value.id == "watchlist_lane_checks"
               for c in lf), "scan lane must call watchlist_lane_checks.lane_failures"
    ext = [c for c in _calls(fn, "extend")
           if isinstance(c.func.value, ast.Name) and c.func.value.id == "failures"
           and any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                   and n.func.attr == "lane_failures" for n in ast.walk(c))]
    assert ext, "the lane_failures result must extend `failures`"


def test_run_scan_calls_lane_failures_after_the_watchlist_state_and_before_the_budget():
    fn = _func(_CRON, "_run_scan")
    seg = ast.get_source_segment(pathlib.Path(ROOT / "cron_runner.py").read_text(
        encoding="utf-8"), fn)
    a = seg.index("morning_email.watchlist_state(")
    b = seg.index("watchlist_lane_checks.lane_failures(")
    c = seg.index("run_daily_budget(")
    assert a < b < c


def test_run_premarket_computes_watch_tickers_before_the_velocity_try_and_uses_the_pure_fn():
    fn = _func(_CRON, "_run_premarket")
    assigns = [n for n in ast.walk(fn) if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "_watch_tickers" for t in n.targets)]
    assert len(assigns) == 1, "_watch_tickers must be assigned once"
    tries = [n for n in ast.walk(fn) if isinstance(n, ast.Try)
             and any(isinstance(h.name, str) and h.name == "_ve" for h in n.handlers)]
    assert len(tries) == 1
    assert assigns[0].lineno < tries[0].lineno, "must be assigned BEFORE the velocity try"
    vf = [c for c in _calls(fn, "velocity_failure")
          if isinstance(c.func.value, ast.Name) and c.func.value.id == "watchlist_lane_checks"]
    assert len(vf) >= 2, "both the unread and the crashed path must call velocity_failure"


# ═════════════════════ engine payload fields ══════════════════════════════════
def test_clean_run_reports_nothing_unchecked_and_no_capture_error():
    r = _run_watchlist_entries(watchlist=["NVDA"], cards={"NVDA": _wl_card("NVDA")})
    assert r["entries_unchecked"] == []
    assert r["n_ready_new"] == 1
    assert r["enter_now_capture_error"] is None


def test_prior_ready_list_unreadable_is_named():
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=None)
    assert r["entries"] == []
    assert r["entries_unchecked"] == ["prior_ready_list"]
    assert r["n_ready_new"] == 1


def test_prior_ready_list_raising_is_named_too():
    from unittest.mock import patch
    with patch("stock_analyzer.headless_alert_engine._prior_trading_day",
               side_effect=RuntimeError("cal")):
        r = _run_watchlist_entries(watchlist=["NVDA"])
    assert r["entries_unchecked"] == ["prior_ready_list"]


def test_sell_calls_unreadable_is_named_and_a_raise_is_too():
    r = _run_watchlist_entries(watchlist=["NVDA"], exit_signals_df=None,
                               prior_df=_prior_enter_now_df(["NVDA"]))
    assert r["entries_unchecked"] == ["sell_calls"]
    r2 = _run_watchlist_entries(watchlist=["NVDA"],
                                exit_signals_side_effect=RuntimeError("db down"))
    assert r2["entries_unchecked"] == ["sell_calls"]


def test_trades_unreadable_is_named():
    r = _run_watchlist_entries(watchlist=["NVDA"], trades_df=None)
    assert r["entries_unchecked"] == ["trades"]


def test_all_three_unreadable_come_in_the_fixed_order():
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=None, exit_signals_df=None,
                               trades_df=None)
    assert r["entries_unchecked"] == ["prior_ready_list", "sell_calls", "trades"]


def test_n_ready_new_counts_only_ready_names_not_already_held():
    r = _run_watchlist_entries(
        watchlist=["AAPL", "NVDA", "AMD"],
        held_rows=[{"Ticker": "AAPL", "Shares": 10, "Avg Cost ($)": 50.0}],
        cards={"AAPL": _wl_card("AAPL"), "NVDA": _wl_card("NVDA"),
               "AMD": _wl_card("AMD", action="WAIT")},
        prior_df=None)
    assert r["n_ready_new"] == 1           # NVDA only: AAPL held, AMD not Ready
    assert r["entries_unchecked"] == ["prior_ready_list"]


def test_n_ready_new_counts_a_name_a_sell_call_would_have_removed():
    # the sell-call read failed, so the engine cannot know NVDA is under a call:
    # it still counts as a Ready name that was held out
    r = _run_watchlist_entries(watchlist=["NVDA"], exit_signals_df=None)
    assert r["n_ready_new"] == 1


def test_capture_save_error_text_is_surfaced_and_the_errors_line_is_unchanged():
    r = _run_watchlist_entries(
        watchlist=["NVDA"],
        save_side_effect=lambda rows: {"attempted": len(rows), "saved": 0, "error": "x"})
    assert r["enter_now_capture_error"] == "x"
    assert "enter_now rec-log save error: x" in r["errors"]


def test_capture_exception_text_is_surfaced_and_the_errors_line_is_unchanged():
    def _boom(rows):
        raise RuntimeError("write blew up")
    r = _run_watchlist_entries(watchlist=["NVDA"], save_side_effect=_boom)
    assert r["enter_now_capture_error"] == "write blew up"
    assert "enter_now rec-log capture failed: write blew up" in r["errors"]


def test_a_capture_exception_with_an_empty_message_still_names_the_type():
    def _boom(rows):
        raise RuntimeError()
    r = _run_watchlist_entries(watchlist=["NVDA"], save_side_effect=_boom)
    assert r["enter_now_capture_error"] == "RuntimeError"


def test_no_enter_now_rows_means_no_capture_error():
    r = _run_watchlist_entries(watchlist=["NVDA"],
                               cards={"NVDA": _wl_card("NVDA", action="WAIT")})
    assert r["enter_now_capture_error"] is None
    assert r["n_ready_new"] == 0


def test_early_return_payloads_carry_the_keys_as_none_zero_none():
    from unittest.mock import patch
    for kw in ({"watchlist_side_effect": RuntimeError("boom")},
               {"holdings_side_effect": RuntimeError("boom")},
               {"watchlist": ()}):
        r = _run_watchlist_entries(**kw)
        assert r["entries_unchecked"] is None
        assert r["n_ready_new"] == 0
        assert r["enter_now_capture_error"] is None


def test_lane_failures_end_to_end_on_a_prior_lookup_outage():
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=None)
    out = wlc.lane_failures(r, False)
    assert len(out) == 1 and "yesterday's Ready list" in out[0]
    clean = _run_watchlist_entries(watchlist=["NVDA"])
    assert wlc.lane_failures(clean, False) == []


# ═════════════════ the real lanes (I/O-mocked harnesses of two existing test files) ═════
def _watch(*tickers):
    return [{"ticker": t, "tier": "WATCH", "composite_score": 60, "price": 200.0,
             "dd_from_peak_pct": -8.0, "pnl_pct": 5.0, "below_ma_count": 2,
             "rel_strength": 0.9} for t in tickers]


def test_premarket_unreadable_history_with_watch_names_fails_the_lane(monkeypatch):
    from tests.test_cron_lane_write_failure_rc import _pm_payload, _run_pm
    import cron_runner as cr
    rc, notified, _ = _run_pm(monkeypatch, _pm_payload(), signals_hist=None)
    assert rc == 1
    assert ("velocity_check_unread -- the exit-signals history could not be read; "
            "acceleration alerts for 1 WATCH name(s) may be missing this run"
            in cr._LAST_LANE_FAILURE_DETAIL)
    assert notified == [("premarket", cr._LAST_LANE_FAILURE_DETAIL)]


def test_premarket_unreadable_history_without_watch_names_stays_green(monkeypatch):
    from tests.test_cron_lane_write_failure_rc import _pm_payload, _run_pm
    rc, notified, _ = _run_pm(
        monkeypatch, _pm_payload(all_deterioration_signals=[], analyst_target_snapshots=[],
                                 score_history=[]), signals_hist=None)
    assert rc == 0 and notified == []


def test_premarket_velocity_crash_with_watch_names_fails_the_lane(monkeypatch):
    from tests.test_cron_lane_write_failure_rc import _pm_payload, _run_pm
    import cron_runner as cr
    rc, notified, _ = _run_pm(monkeypatch, _pm_payload(), signals_hist=RuntimeError("kaput"))
    assert rc == 1
    assert "velocity_check_crashed -- RuntimeError: kaput;" in cr._LAST_LANE_FAILURE_DETAIL


def test_premarket_velocity_failure_never_changes_the_protective_email(monkeypatch):
    """Same payload, readable-empty vs unreadable history: the emails sent are identical
    (the failure line is read only by the lane's failure notice)."""
    from tests.test_cron_lane_write_failure_rc import _pm_payload, _run_pm
    import cron_runner as cr
    import pandas as pd
    runs = []
    for hist in (pd.DataFrame(), None):
        sent = []
        real_set = monkeypatch.setattr

        def _set(obj, name, val=None, *a, _sent=sent, **k):
            if name == "_send_email":
                val = lambda *x, **y: _sent.append(x[1:]) or True   # noqa: E731
            return real_set(obj, name, val, *a, **k)
        monkeypatch.setattr = _set
        try:
            rc, _n, _s = _run_pm(monkeypatch, _pm_payload(split_withheld=["AAPL"]),
                                 signals_hist=hist)
        finally:
            monkeypatch.setattr = real_set
        runs.append((rc, sent))
    assert runs[0][1] and runs[0][1] == runs[1][1]
    assert runs[0][0] == 0 and runs[1][0] == 1


def test_scan_unchecked_check_with_ready_names_fails_the_lane_without_changing_the_email(
        monkeypatch):
    from tests.test_one_morning_email_cron import Run, _pick
    import cron_runner as cr
    base = Run(monkeypatch, [_pick("AAA")], [], still_ready=None)
    assert base.rc == 0
    flagged = Run(monkeypatch, [_pick("AAA")], [], still_ready=None, wle_extra={
        "entries_unchecked": ["sell_calls"], "n_ready_new": 2,
        "enter_now_capture_error": None})
    assert flagged.rc == 1
    assert ("watchlist_entries_unchecked -- could not read today's sell calls; "
            "2 Ready name(s) were held out of the morning email this run"
            in cr._LAST_LANE_FAILURE_DETAIL)
    assert flagged.sent == base.sent                   # the email itself is unchanged


def test_scan_unchecked_check_with_no_ready_names_stays_green(monkeypatch):
    from tests.test_one_morning_email_cron import Run
    r = Run(monkeypatch, [], [], still_ready=None, wle_extra={
        "entries_unchecked": ["trades"], "n_ready_new": 0, "enter_now_capture_error": None})
    assert r.rc == 0


def test_scan_capture_error_fails_the_lane(monkeypatch):
    from tests.test_one_morning_email_cron import Run
    import cron_runner as cr
    r = Run(monkeypatch, [], [], wle_extra={
        "entries_unchecked": [], "n_ready_new": 1, "enter_now_capture_error": "table gone"})
    assert r.rc == 1
    assert ("enter_now_capture_failed -- table gone; tomorrow's newly Ready list may "
            "repeat today's names") in cr._LAST_LANE_FAILURE_DETAIL


def test_scan_a_crashed_compute_adds_only_its_own_crash_line(monkeypatch):
    from tests.test_one_morning_email_cron import Run
    import cron_runner as cr
    r = Run(monkeypatch, [], [], wl_raises=True)
    assert r.rc == 1
    assert "watchlist_entries_unchecked" not in cr._LAST_LANE_FAILURE_DETAIL
    assert "watchlist_entries_crashed" in cr._LAST_LANE_FAILURE_DETAIL


# ═════════════════ n_ready_new counts the would-be-eligible set (fix round) ══════
def test_n_ready_new_ignores_a_name_that_is_also_todays_scanner_go_pick():
    r = _run_watchlist_entries(watchlist=["NVDA"], cards={"NVDA": _wl_card("NVDA")},
                               prior_df=None, scanner_go_tickers=["NVDA"])
    assert r["entries_unchecked"] == ["prior_ready_list"]
    assert r["n_ready_new"] == 0
    assert wlc.lane_failures(r, False) == []        # nothing a failed check held out


def test_n_ready_new_ignores_a_protective_name_only_when_that_read_worked():
    from tests.test_watchlist_entries_headless import _today_signals_df
    ok = _run_watchlist_entries(
        watchlist=["NVDA", "AMD"], prior_df=None,
        exit_signals_df=_today_signals_df(["NVDA"]))
    assert ok["n_ready_new"] == 1                    # NVDA is under a sell call; AMD counts
    failed = _run_watchlist_entries(
        watchlist=["NVDA", "AMD"], exit_signals_df=None)
    assert failed["n_ready_new"] == 2                # unknown: both could have been held out


def test_n_ready_new_ignores_a_name_sold_today_when_the_journal_read_worked():
    from tests.test_watchlist_entries_headless import _sold_today_df
    r = _run_watchlist_entries(
        watchlist=["NVDA", "AMD"], prior_df=None, trades_df=_sold_today_df(["NVDA"]))
    assert r["n_ready_new"] == 1

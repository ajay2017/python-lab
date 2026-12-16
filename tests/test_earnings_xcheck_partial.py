"""FmpXcheckRailway (docs/plans/2026-11-30-fix-specs.md §1; docs/bug-register.md).

The 2026-11-30 09:49 scan read the FMP earnings cross-check as failed: FMP's free plan
answered the 30-day past window with HTTP 402 (a 14-day one was accepted, owner probe
~11:00 ET), and one failed call failed the whole index, so FMP's confirmed upcoming
dates were thrown away too, and the log said only "FMP_API_KEY not set, or the call
failed". These tests pin the fix:
  (a) the past window is 14 days (`EARNINGS_REPORTED_CLEAR_DAYS` 30 -> 14, owner);
  (b) a failed PAST call keeps the future half (index state "partial": upcoming dates
      used, no `reported` reads, so a recent past date still holds as past_unchecked);
      a failed FUTURE call still fails the whole index;
  (c) the error names the real cause (status / type), never the key or the URL query;
  (d) one retry, only for a transient error (429 / 5xx / timeout / connection), never
      for a 402 or a missing key;
  (e) a Data Health line when the index is failed or partial (display only).
"""
from __future__ import annotations

import importlib.util
from datetime import date, timedelta
from pathlib import Path

import pytest
import requests

from stock_analyzer import constants as C
from stock_analyzer import earnings_date as ed
from stock_analyzer import earnings_xcheck as ex
from stock_analyzer.providers import orchestrator as orch
from stock_analyzer.providers.base import DataProvider, ProviderUnavailable

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
APP = (ROOT / "app.py").read_text(encoding="utf-8")
TODAY = date(2026, 11, 30)          # a Monday: the day of the live failure


def _d(offset: int, today: date = TODAY) -> str:
    return (today + timedelta(days=offset)).isoformat()


def _rows(*triples):
    return [{"ticker": t, "date": d, "when": "", "eps_actual": e} for t, d, e in triples]


def _http_exc(code: int, secret: str = "SECRET") -> ProviderUnavailable:
    """What `fmp_provider._get_json` raises on an HTTP error: a ProviderUnavailable whose
    text is requests' own (URL + query included, key masked by the provider; here left
    unmasked on purpose to prove the cross-check never prints it) and whose __cause__ is
    the requests.HTTPError carrying the response."""
    resp = requests.Response()
    resp.status_code = code
    url = (f"https://financialmodelingprep.com/stable/earnings-calendar"
           f"?from=2026-10-31&to=2026-11-29&apikey={secret}")
    inner = requests.HTTPError(f"{code} Client Error: x for url: {url}", response=resp)
    outer = ProviderUnavailable(f"{code} Client Error: x for url: {url}")
    outer.__cause__ = inner
    return outer


def _timeout_exc() -> ProviderUnavailable:
    inner = requests.Timeout("Read timed out. (read timeout=10)")
    outer = ProviderUnavailable("Read timed out. (read timeout=10)")
    outer.__cause__ = inner
    return outer


def _install(monkeypatch, past=(), future=(), past_errs=(), fut_errs=()):
    """A fake seam: each window raises its queued errors in order, then answers rows.
    Returns (calls, pauses)."""
    calls, pauses = [], []
    queues = {"past": list(past_errs), "future": list(fut_errs)}

    def _fetch(frm, to):
        calls.append((frm, to))
        which = "future" if frm == TODAY.isoformat() else "past"
        if queues[which]:
            raise queues[which].pop(0)
        return list(future) if which == "future" else list(past)

    monkeypatch.setattr(ex, "_fetch_rows", _fetch)
    monkeypatch.setattr(ex, "_pause", lambda s: pauses.append(s))
    return calls, pauses


# ═══ (a) the 14-day past window ══════════════════════════════════════════════

def test_reported_clear_days_is_the_owner_value_14():
    assert C.EARNINGS_REPORTED_CLEAR_DAYS == 14


def test_retry_pause_is_a_short_plumbing_constant():
    p = C.EARNINGS_XCHECK_RETRY_PAUSE_SEC
    assert isinstance(p, (int, float)) and not isinstance(p, bool)
    assert 0 < p <= 5


def test_the_past_call_asks_for_14_days_back_to_yesterday(monkeypatch):
    calls, _ = _install(monkeypatch)
    ex.calendar_index(TODAY)
    assert calls == [("2026-11-16", "2026-11-29"), ("2026-11-30", _d(90))]


def test_a_report_15_days_back_no_longer_reads_reported_it_still_passes():
    # Yahoo's date IS that 15-day-old report: outside the new reported window and also
    # outside the 14-day hold, so it passes as reported_unconfirmed (label change only).
    r = ed.resolve(is_fund=False, stale_copy=False, yahoo_dates=[_d(-15)],
                   yahoo_status="date", today=TODAY,
                   xcheck={"state": "ok", "upcoming": [], "reported": _d(-15)})
    assert r["state"] == "reported_unconfirmed"


@pytest.mark.parametrize("yahoo, status, want", [
    ([], "failed", ("failed", "read_failed")),          # Yahoo read failed, no dates
    ([_d(-10)], "date", ("failed", "past_unconfirmed")),  # Yahoo's past date differs
    ([], "no_date", ("no_date", None)),                  # still passes
])
def test_30_to_14_can_add_a_hold_never_lift_one(yahoo, status, want):
    # Reviewer finding (2026-11-30): an FMP report 20 days back passed as `reported` at
    # 30 days; at 14 it no longer clears, so these cases hold (tightening only).
    r = ed.resolve(is_fund=False, stale_copy=False, yahoo_dates=yahoo,
                   yahoo_status=status, today=TODAY,
                   xcheck={"state": "ok", "upcoming": [], "reported": _d(-20)})
    assert (r["state"], r["reason"]) == want


def test_reported_window_never_shorter_than_the_past_date_hold():
    # A shorter reported window than the hold would leave a gap where a real report
    # inside the hold window can never clear it.
    assert C.EARNINGS_REPORTED_CLEAR_DAYS >= C.EARNINGS_PAST_DATE_HOLD_DAYS


# ═══ (b) a failed past call keeps the future half ════════════════════════════

def test_a_402_on_the_past_call_keeps_the_upcoming_dates(monkeypatch):
    _install(monkeypatch,
             past=_rows(("NVDA", "2026-11-19", 1.3)),
             future=_rows(("SNOW", "2026-12-02", None), ("CRWD", "2026-12-01", None)),
             past_errs=[_http_exc(402)])
    idx = ex.calendar_index(TODAY)
    assert idx["state"] == "partial"
    assert idx["by_ticker"]["SNOW"] == {"upcoming": ["2026-12-02"], "reported": None}
    assert idx["by_ticker"]["CRWD"]["upcoming"] == ["2026-12-01"]
    assert all(v["reported"] is None for v in idx["by_ticker"].values())
    assert idx["counts"] == {"upcoming": 2, "reported": 0}
    assert idx["error"].startswith("past window:")
    assert "HTTP 402" in idx["error"]


def test_a_partial_index_feeds_upcoming_dates_but_never_a_reported_read():
    part = {"state": "partial", "by_ticker": {
        "SNOW": {"upcoming": ["2026-12-02"], "reported": None},
        "NVDA": {"upcoming": [], "reported": "2026-11-19"}}}   # defensive: never trusted
    assert ed.xcheck_for(part, "SNOW") == {"state": "partial", "upcoming": ["2026-12-02"],
                                           "reported": None, "when": {}}
    assert ed.xcheck_for(part, "NVDA")["reported"] is None
    assert ed.xcheck_for(part, "ZZZZ") == {"state": "partial", "upcoming": [],
                                           "reported": None, "when": {}}


def _res_partial(ticker, yahoo, index):
    return ed.resolve(is_fund=False, stale_copy=False, yahoo_dates=yahoo,
                      yahoo_status="date", xcheck=ed.xcheck_for(index, ticker), today=TODAY)


_PARTIAL = {"state": "partial", "by_ticker": {
    "SNOW": {"upcoming": ["2026-12-02"], "reported": None},
    "NVDA": {"upcoming": [], "reported": "2026-11-19"}}}


def test_resolve_on_a_partial_index_uses_the_fmp_upcoming_date():
    r = _res_partial("SNOW", [], _PARTIAL)
    assert (r["state"], r["date"], r["source"]) == ("date", "2026-12-02", "fmp")


def test_resolve_on_a_partial_index_holds_a_recent_past_date_as_unchecked():
    # NVDA's Yahoo date passed 11 days ago; the past half wasn't read, so the report
    # can't clear it: it stays held, reason past_unchecked (never `reported`).
    r = _res_partial("NVDA", ["2026-11-19"], _PARTIAL)
    assert (r["state"], r["reason"]) == ("failed", "past_unchecked")
    r = _res_partial("CRWD", ["2026-11-23"], _PARTIAL)
    assert (r["state"], r["reason"]) == ("failed", "past_unchecked")


def test_resolve_on_a_partial_index_passes_an_old_past_date_as_before():
    r = _res_partial("OLD", [_d(-C.EARNINGS_PAST_DATE_HOLD_DAYS - 1)], _PARTIAL)
    assert r["state"] == "reported_unconfirmed"


def test_a_failed_future_call_still_fails_the_whole_index(monkeypatch):
    _install(monkeypatch, past=_rows(("NVDA", "2026-11-19", 1.3)),
             fut_errs=[_http_exc(402)])
    idx = ex.calendar_index(TODAY)
    assert idx["state"] == "failed" and idx["by_ticker"] == {}
    assert "future window:" in idx["error"] and "HTTP 402" in idx["error"]


def test_both_calls_failing_names_both_windows(monkeypatch):
    _install(monkeypatch, past_errs=[_http_exc(402)], fut_errs=[_http_exc(401)])
    idx = ex.calendar_index(TODAY)
    assert idx["state"] == "failed"
    assert "future window:" in idx["error"] and "past window:" in idx["error"]


def test_a_partial_index_is_kept_only_for_the_fail_retry(monkeypatch):
    clk = [1000.0]
    calls, _ = _install(monkeypatch, past_errs=[_http_exc(402)])
    monkeypatch.setattr(ex, "_clock", lambda: clk[0])
    assert ex.calendar_index(TODAY)["state"] == "partial"
    n = len(calls)
    clk[0] += C.EARNINGS_XCHECK_FAIL_RETRY_SEC - 1
    ex.calendar_index(TODAY)
    assert len(calls) == n                      # still cached
    clk[0] += 2
    assert ex.calendar_index(TODAY)["state"] == "ok"   # the past window answers now
    assert len(calls) > n


# ═══ (c) the real cause, never the key ═══════════════════════════════════════

def test_the_error_names_the_status_and_never_the_key_or_the_query(monkeypatch):
    _install(monkeypatch, past_errs=[_http_exc(402)])
    err = ex.calendar_index(TODAY)["error"]
    assert "ProviderUnavailable" in err and "HTTP 402" in err
    assert "SECRET" not in err and "apikey" not in err and "?from" not in err


def test_an_error_without_a_status_is_stripped_of_any_query(monkeypatch):
    _install(monkeypatch, past_errs=[RuntimeError(
        "boom for url: https://h/earnings-calendar?from=a&to=b&apikey=SECRET")])
    err = ex.calendar_index(TODAY)["error"]
    assert "RuntimeError" in err and "boom" in err
    assert "SECRET" not in err and "apikey" not in err and "?from" not in err


def test_orchestrator_rows_or_raise(monkeypatch):
    def _prov(behaviour):
        class _Cal(DataProvider):
            name = "cal"

            def is_configured(self):
                return True

            def earnings_calendar(self, a, b):
                if isinstance(behaviour, Exception):
                    raise behaviour
                return behaviour
        return _Cal

    monkeypatch.setattr(C, "DATA_EARNINGS_CALENDAR_ORDER", ["cal"])
    orch.reset()
    monkeypatch.setattr(orch, "PROVIDER_REGISTRY", {"cal": _prov([{"ticker": "X"}])})
    assert orch.get_earnings_calendar_rows_or_raise("a", "b") == [{"ticker": "X"}]
    orch.reset()
    monkeypatch.setattr(orch, "PROVIDER_REGISTRY", {"cal": _prov([])})
    assert orch.get_earnings_calendar_rows_or_raise("a", "b") == []
    orch.reset()
    monkeypatch.setattr(orch, "PROVIDER_REGISTRY",
                        {"cal": _prov(ProviderUnavailable("FMP_API_KEY not set"))})
    with pytest.raises(ProviderUnavailable, match="FMP_API_KEY not set"):
        orch.get_earnings_calendar_rows_or_raise("a", "b")
    orch.reset()
    monkeypatch.setattr(orch, "PROVIDER_REGISTRY", {"cal": _prov({"not": "a list"})})
    with pytest.raises(RuntimeError):
        orch.get_earnings_calendar_rows_or_raise("a", "b")
    orch.reset()
    monkeypatch.setattr(C, "DATA_EARNINGS_CALENDAR_ORDER", ["missing"])
    with pytest.raises(RuntimeError, match="DATA_EARNINGS_CALENDAR_ORDER"):
        orch.get_earnings_calendar_rows_or_raise("a", "b")
    orch.reset()


def test_the_real_seam_passes_the_provider_error_through(monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "earnings_xcheck_fresh_p", ROOT / "stock_analyzer" / "earnings_xcheck.py")
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)

    def _raise(a, b):
        raise ProviderUnavailable("FMP_API_KEY not set")
    monkeypatch.setattr(orch, "get_earnings_calendar_rows_or_raise", _raise)
    monkeypatch.setattr(fresh, "_pause", lambda s: None)
    idx = fresh.calendar_index(TODAY)
    assert idx["state"] == "failed"
    assert "ProviderUnavailable: FMP_API_KEY not set" in idx["error"]
    monkeypatch.setattr(orch, "get_earnings_calendar_rows_or_raise", lambda a, b: [{"x": 1}])
    assert fresh._fetch_rows("a", "b") == [{"x": 1}]


# ═══ (d) one retry, transient errors only ════════════════════════════════════

@pytest.mark.parametrize("make", [lambda: _http_exc(429), lambda: _http_exc(503),
                                  lambda: _http_exc(500), _timeout_exc,
                                  lambda: requests.ConnectionError("reset")])
def test_a_transient_error_is_retried_once_after_the_pause(monkeypatch, make):
    calls, pauses = _install(monkeypatch, future=_rows(("SNOW", "2026-12-02", None)),
                             fut_errs=[make()])
    idx = ex.calendar_index(TODAY)
    assert idx["state"] == "ok"
    assert len(calls) == 3                       # past once, future twice
    assert pauses == [C.EARNINGS_XCHECK_RETRY_PAUSE_SEC]


def test_two_transient_failures_log_both_attempts(monkeypatch):
    calls, pauses = _install(monkeypatch, fut_errs=[_http_exc(503), _timeout_exc()])
    idx = ex.calendar_index(TODAY)
    assert idx["state"] == "failed" and len(calls) == 3 and len(pauses) == 1
    assert "attempt 1:" in idx["error"] and "attempt 2:" in idx["error"]
    assert "HTTP 503" in idx["error"]


@pytest.mark.parametrize("make", [lambda: _http_exc(402), lambda: _http_exc(401),
                                  lambda: _http_exc(403), lambda: _http_exc(404),
                                  lambda: ProviderUnavailable("FMP_API_KEY not set"),
                                  lambda: RuntimeError("no provider"),
                                  lambda: ValueError("HTTP 200 — empty response body")])
def test_a_plan_auth_or_config_error_is_never_retried(monkeypatch, make):
    calls, pauses = _install(monkeypatch, past_errs=[make()])
    ex.calendar_index(TODAY)
    assert len(calls) == 2 and pauses == []      # one call per window


def test_a_failed_retry_on_the_past_window_still_keeps_the_future_half(monkeypatch):
    _install(monkeypatch, future=_rows(("SNOW", "2026-12-02", None)),
             past_errs=[_http_exc(503), _http_exc(503)])
    idx = ex.calendar_index(TODAY)
    assert idx["state"] == "partial" and "SNOW" in idx["by_ticker"]


# ═══ log line + (e) Data Health line ═════════════════════════════════════════

def test_log_line_says_partial_and_which_half_failed(monkeypatch):
    _install(monkeypatch, future=_rows(("SNOW", "2026-12-02", None)),
             past_errs=[_http_exc(402)])
    idx = ex.calendar_index(TODAY)
    line = ex.log_line(idx)
    assert line.startswith("earnings cross-check: partial, 1 upcoming rows (fetched ")
    assert "past window couldn't be read" in line and "HTTP 402" in line
    assert f"last {C.EARNINGS_PAST_DATE_HOLD_DAYS} days read unconfirmed" in line


def test_health_line_is_none_for_ok_or_no_index(monkeypatch):
    assert ex.health_line(None) is None
    assert ex.health_line("garbage") is None
    _install(monkeypatch)
    assert ex.health_line(ex.calendar_index(TODAY)) is None


@pytest.mark.parametrize("state", ["failed", "partial"])
def test_health_line_for_a_failed_or_partial_index(state):
    idx = {"state": state, "error": "past window: ProviderUnavailable: HTTP 402"}
    line = ex.health_line(idx)
    assert isinstance(line, str) and line.startswith("Earnings cross-check:")
    assert "HTTP 402" in line
    assert f"last {C.EARNINGS_PAST_DATE_HOLD_DAYS} days" in line
    assert "new buys" in line
    # plain text for st.warning: no LaTeX dollars, no literal bold, and never the
    # ambiguous word "held" (AnalysisHeldWordClash)
    assert "$" not in line and "**" not in line and " held" not in line
    if state == "partial":
        assert "past" in line.lower()


def test_health_line_defaults_to_the_last_index(monkeypatch):
    _install(monkeypatch, past_errs=[_http_exc(402)])
    ex.calendar_index(TODAY)
    assert ex.health_line() == ex.health_line(ex.last_index())
    assert ex.health_line() is not None


def test_data_health_renders_the_cross_check_line():
    i = APP.index('Data Health", expanded=_ah_auto_expand')
    block = APP[i:i + 6000]
    assert "earnings_xcheck.health_line(" in block
    assert "st.warning(" in block

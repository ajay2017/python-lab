"""Report-day earnings #25, chunk 1 (docs/plans/report-day-earnings.md): the FMP report
timing ("bmo" before the open / "amc" after the close) rides the earnings cross-check
index and the resolved earnings stamp, so `report_window` can tell a before-open reporter
from an after-close one. Unknown timing stays "" (never assumed)."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from stock_analyzer import earnings_date as ed
from stock_analyzer import earnings_xcheck as ex

pytestmark = pytest.mark.fast

TODAY = date(2026, 12, 16)


def _d(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def _row(ticker, offset, when="", eps=None):
    return {"ticker": ticker, "date": _d(offset), "when": when, "eps_actual": eps}


def _install(monkeypatch, future=(), past=(), past_err=None):
    def _fetch(frm, to):
        if frm == TODAY.isoformat():
            return list(future)
        if past_err is not None:
            raise past_err
        return list(past)
    monkeypatch.setattr(ex, "_fetch_rows", _fetch)
    monkeypatch.setattr(ex, "_pause", lambda s: None)


# --- _timing_tag ---------------------------------------------------------------

@pytest.mark.parametrize("raw,want", [
    ("bmo", "bmo"), ("BMO", "bmo"), (" Before Market Open ", "bmo"), ("pre", "bmo"),
    ("premarket", "bmo"),
    ("amc", "amc"), ("AMC", "amc"), ("after market close", "amc"), ("post", "amc"),
    ("aftermarket", "amc"),
    ("dmh", ""), ("--", ""), ("", ""), (None, ""), ("whenever", ""), (5, ""),
])
def test_timing_tag_synonyms(raw, want):
    assert ex._timing_tag(raw) == want


# --- _build keeps / drops the tag -----------------------------------------------

def test_build_keeps_bmo_and_amc_and_drops_unknown(monkeypatch):
    _install(monkeypatch, future=[
        _row("AAA", 0, "bmo"), _row("BBB", 1, "amc"), _row("CCC", 2, "dmh"),
        _row("DDD", 3, ""), _row("EEE", 4, "--"), _row("FFF", 5, "Before Market Open")])
    idx = ex._build(TODAY)
    by = idx["by_ticker"]
    assert idx["state"] == "ok"
    assert by["AAA"]["when"] == {_d(0): "bmo"}
    assert by["BBB"]["when"] == {_d(1): "amc"}
    assert by["FFF"]["when"] == {_d(5): "bmo"}
    for t in ("CCC", "DDD", "EEE"):
        assert "when" not in by[t]
        assert by[t]["upcoming"]


def test_build_conflicting_tags_on_one_date_leave_no_entry(monkeypatch):
    _install(monkeypatch, future=[_row("AAA", 0, "bmo"), _row("AAA", 0, "amc")])
    by = ex._build(TODAY)["by_ticker"]
    assert "when" not in by["AAA"] and by["AAA"]["upcoming"] == [_d(0)]


def test_build_conflict_stays_dropped_with_a_third_agreeing_row(monkeypatch):
    _install(monkeypatch, future=[_row("AAA", 0, "bmo"), _row("AAA", 0, "amc"),
                                  _row("AAA", 0, "bmo")])
    assert "when" not in ex._build(TODAY)["by_ticker"]["AAA"]


def test_build_same_tag_twice_and_other_date_unaffected(monkeypatch):
    _install(monkeypatch, future=[_row("AAA", 0, "bmo"), _row("AAA", 0, "bmo"),
                                  _row("AAA", 1, "amc"), _row("AAA", 1, "bmo")])
    ent = ex._build(TODAY)["by_ticker"]["AAA"]
    assert ent["when"] == {_d(0): "bmo"}


def test_build_a_known_tag_beside_an_unknown_one_keeps_the_known(monkeypatch):
    _install(monkeypatch, future=[_row("AAA", 0, ""), _row("AAA", 0, "amc")])
    assert ex._build(TODAY)["by_ticker"]["AAA"]["when"] == {_d(0): "amc"}


def test_build_past_rows_carry_no_when(monkeypatch):
    _install(monkeypatch, future=[], past=[_row("AAA", -3, "bmo", eps=1.2)])
    ent = ex._build(TODAY)["by_ticker"]["AAA"]
    assert ent == {"upcoming": [], "reported": _d(-3)}


def test_partial_index_still_carries_when(monkeypatch):
    _install(monkeypatch, future=[_row("AAA", 2, "amc")], past_err=RuntimeError("402"))
    idx = ex._build(TODAY)
    assert idx["state"] == "partial"
    assert idx["by_ticker"]["AAA"]["when"] == {_d(2): "amc"}


# --- xcheck_for ---------------------------------------------------------------------

def test_xcheck_for_carries_when_for_ok_and_partial():
    for state in ("ok", "partial"):
        idx = {"state": state, "by_ticker": {
            "AAA": {"upcoming": [_d(0)], "reported": None, "when": {_d(0): "bmo"}}}}
        assert ed.xcheck_for(idx, "aaa")["when"] == {_d(0): "bmo"}
        assert ed.xcheck_for(idx, "ZZZ")["when"] == {}


def test_xcheck_for_filters_bad_when_entries():
    idx = {"state": "ok", "by_ticker": {"AAA": {
        "upcoming": [_d(0)], "reported": None,
        "when": {_d(0): "bmo", "junk": "amc", _d(1): "dmh", _d(2): "", _d(3): None}}}}
    assert ed.xcheck_for(idx, "AAA")["when"] == {_d(0): "bmo"}
    idx["by_ticker"]["AAA"]["when"] = "bmo"
    assert ed.xcheck_for(idx, "AAA")["when"] == {}


@pytest.mark.parametrize("bad", [None, {}, "x", {"state": "failed", "by_ticker": {}},
                                 {"state": "ok"}, {"state": "ok", "by_ticker": []}])
def test_xcheck_for_failed_states_return_empty_when(bad):
    out = ed.xcheck_for(bad, "AAA")
    assert out["state"] == "failed" and out["when"] == {}
    out["when"]["x"] = "bmo"                 # a fresh dict each time
    assert ed.xcheck_for(bad, "AAA")["when"] == {}


# --- resolve -----------------------------------------------------------------------

def _xc(upcoming, when=None, state="ok"):
    return {"state": state, "upcoming": list(upcoming), "reported": None,
            "when": dict(when or {})}


def _resolve(yahoo=(), xcheck=None, **kw):
    args = dict(is_fund=False, stale_copy=False, yahoo_dates=list(yahoo),
                yahoo_status="date" if yahoo else None,
                xcheck=xcheck if xcheck is not None else _xc([]), today=TODAY)
    args.update(kw)
    return ed.resolve(**args)


def test_resolve_fmp_date_chosen_keeps_bmo():
    r = _resolve(yahoo=[_d(3)], xcheck=_xc([_d(1)], {_d(1): "bmo"}))
    assert r["state"] == "date" and r["source"] == "fmp" and r["date"] == _d(1)
    assert r["when"] == "bmo"


def test_resolve_both_sources_same_date_keeps_the_tag():
    r = _resolve(yahoo=[_d(2)], xcheck=_xc([_d(2)], {_d(2): "amc"}))
    assert r["source"] == "both" and r["when"] == "amc"


def test_resolve_fmp_only_keeps_the_tag():
    r = _resolve(xcheck=_xc([_d(0)], {_d(0): "amc"}, state="partial"))
    assert r["source"] == "fmp" and r["when"] == "amc"


def test_resolve_yahoo_earlier_date_reads_unknown():
    r = _resolve(yahoo=[_d(1)], xcheck=_xc([_d(3)], {_d(3): "bmo"}))
    assert r["source"] == "yahoo" and r["date"] == _d(1) and r["when"] == ""


def test_resolve_yahoo_only_reads_unknown():
    assert _resolve(yahoo=[_d(1)])["when"] == ""
    # a failed cross-check can never carry a tag
    r = _resolve(yahoo=[_d(1)], xcheck={"state": "failed", "upcoming": [], "reported": None,
                                        "when": {_d(1): "bmo"}})
    assert r["when"] == ""


def test_resolve_tag_for_a_different_date_is_not_used():
    r = _resolve(xcheck=_xc([_d(2)], {_d(1): "bmo"}))
    assert r["date"] == _d(2) and r["when"] == ""


def test_resolve_legacy_xcheck_without_when_key():
    r = _resolve(xcheck={"state": "ok", "upcoming": [_d(1)], "reported": None})
    assert r["date"] == _d(1) and r["when"] == ""


def test_resolve_every_other_state_carries_empty_when():
    fund = _resolve(is_fund=True)
    stale = _resolve(stale_copy=True)
    reported = _resolve(xcheck={"state": "ok", "upcoming": [], "reported": _d(-3),
                                "when": {}})
    unconfirmed = _resolve(yahoo=[_d(-60)])
    no_date = _resolve(yahoo_status="no_date")
    failed = _resolve()
    for r, st in ((fund, "not_applicable"), (stale, "failed"), (reported, "reported"),
                  (unconfirmed, "reported_unconfirmed"), (no_date, "no_date"),
                  (failed, "failed")):
        assert r["state"] == st and r["when"] == ""
    assert ed.resolve(is_fund=False, stale_copy=False, yahoo_dates=[], yahoo_status=None,
                      xcheck=None, today="bad")["when"] == ""


# --- timing_for ---------------------------------------------------------------------

def _stamp(when="bmo", date_=None, state="date", **extra):
    s = {"state": state, "date": date_ or _d(0), "source": "fmp", "reason": None,
         "yahoo_date": None, "last_reported": None, "disagree": None}
    if when is not None:
        s["when"] = when
    s.update(extra)
    return {"earnings_resolved": s}


def test_timing_for_matching_date_returns_the_tag():
    assert ed.timing_for(_stamp("bmo"), _d(0)) == "bmo"
    assert ed.timing_for(_stamp("amc"), TODAY) == "amc"           # a date works too
    assert ed.timing_for(_stamp("amc"), _d(0) + " 16:00:00") == "amc"


def test_timing_for_other_date_reads_unknown():
    assert ed.timing_for(_stamp("bmo"), _d(1)) == ""


def test_timing_for_legacy_stamp_without_the_key_reads_unknown():
    assert ed.timing_for(_stamp(when=None), _d(0)) == ""


def test_timing_for_odd_values_read_unknown():
    for w in ("", "dmh", "BMO", None, 3):
        b = _stamp(when=None)
        b["earnings_resolved"]["when"] = w
        assert ed.timing_for(b, _d(0)) == ""


def test_timing_for_bad_inputs_never_raise():
    for bundle in (None, "x", 5, [], {}, {"earnings_resolved": "x"}):
        assert ed.timing_for(bundle, _d(0)) == ""
    assert ed.timing_for(_stamp("bmo"), None) == ""
    assert ed.timing_for(_stamp("bmo"), "junk") == ""


def test_timing_for_reported_or_other_state_reads_unknown():
    assert ed.timing_for(_stamp("bmo", state="reported"), _d(0)) == ""
    assert ed.timing_for(_stamp("bmo", state="failed"), _d(0)) == ""


def test_timing_for_after_a_real_resolve():
    r = _resolve(xcheck=_xc([_d(0)], {_d(0): "bmo"}))
    assert ed.timing_for({"earnings_resolved": r}, _d(0)) == "bmo"

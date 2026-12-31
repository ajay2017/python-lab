"""XcheckRateLimitCachedClean (H · failed-read money, P1; lane B ESDP spec v4 §1, adversarial
r2-r4 confirmed 2026-12-30): a rate-limited price cross-check was cached 5 minutes as a clean
check, so a held stop the two sources disagree on got 🔴 Act Today's house SELL as if checked.

`stock_analyzer.xcheck_read` is the one rule (app now, the cron's ESDP C1 later):
  1. always keep the rows that came back;
  2. a fault is only a rise in `rate_limits` (primary + validator) across THIS call; an
     unreadable counter is a fault; per-symbol errors are structural (the name is unchecked);
  3. a faulted read is used for the render but not cached (UncachedRead carrier);
  4. `{}` with held names: fault -> failed (None + caption); no fault -> ran_empty (cached).

app.py is never imported (its source is parsed). No network, no DB, no streamlit.
"""
from __future__ import annotations

import pathlib

import pytest

from stock_analyzer import xcheck_read as xr

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = (ROOT / "app.py").read_text(encoding="utf-8")

HELD = ["AAA", "BBB", "CCC"]


def _row():
    return {"prev_ok": True}


def _oc(rows, before=0, after=0, layer_on=True, held=HELD):
    return xr.outcome(rows, held, faults_before=before, faults_after=after, layer_on=layer_on)


# ── fault_count ───────────────────────────────────────────────────────────────────────
def test_fault_count_sums_rate_limits_only():
    stats = {"finnhub": {"rate_limits": 2, "errors": 9}, "yahoo_finance": {"rate_limits": 1, "errors": 4}}
    assert xr.fault_count(lambda s: stats[s], ["finnhub", "yahoo_finance"]) == 3


def test_fault_count_unreadable_is_none():
    def boom(_s):
        raise RuntimeError("x")
    assert xr.fault_count(boom, ["finnhub"]) is None
    assert xr.fault_count(lambda s: {"errors": 1}, ["finnhub"]) is None      # no rate_limits key
    assert xr.fault_count(lambda s: {"rate_limits": "2"}, ["finnhub"]) is None
    assert xr.fault_count(lambda s: {"rate_limits": 0}, []) is None          # no source to read


# ── outcome: the v4 §1 table ──────────────────────────────────────────────────────────
def test_layer_off():
    assert _oc({}, layer_on=False) == {"state": "off", "unchecked": [], "rate_limited": False}


def test_not_a_dict_is_failed():
    assert _oc(None)["state"] == "failed"
    assert _oc(["x"])["state"] == "failed"


def test_empty_with_fault_is_failed():
    oc = _oc({}, before=1, after=2)
    assert oc["state"] == "failed" and oc["rate_limited"] is True


def test_empty_without_fault_is_ran_empty_all_unchecked():
    oc = _oc({}, before=1, after=1)
    assert oc == {"state": "ran_empty", "unchecked": ["AAA", "BBB", "CCC"], "rate_limited": False}


def test_partial_with_fault_keeps_rows_and_is_rate_limited():
    oc = _oc({"AAA": _row()}, before=0, after=1)
    assert oc == {"state": "partial", "unchecked": ["BBB", "CCC"], "rate_limited": True}


def test_partial_without_fault_is_structural():
    oc = _oc({"AAA": _row(), "CCC": _row()}, before=4, after=4)
    assert oc == {"state": "partial", "unchecked": ["BBB"], "rate_limited": False}


def test_all_rows_present():
    rows = {t: _row() for t in HELD}
    assert _oc(rows) == {"state": "ran", "unchecked": [], "rate_limited": False}
    assert _oc(rows, before=0, after=1)["rate_limited"] is True


def test_unreadable_counter_is_a_fault_but_rows_are_kept():
    for before, after in ((None, 0), (0, None), (None, None)):
        oc = _oc({"AAA": _row()}, before=before, after=after)
        assert oc["state"] == "partial" and oc["rate_limited"] is True


def test_held_names_are_normalised_and_unchecked_sorted():
    oc = xr.outcome({"aaa": _row()}, ["ccc", " AAA ", "bbb"], faults_before=0, faults_after=0,
                    layer_on=True)
    assert oc["unchecked"] == ["BBB", "CCC"]


def test_no_held_names_empty_is_ran():
    assert _oc({}, held=[])["state"] == "ran"


# ── should_cache / carrier ────────────────────────────────────────────────────────────
def test_cache_decision():
    assert xr.cacheable(_oc({}, before=1, after=1)) is True          # ran_empty
    assert xr.cacheable(_oc({"AAA": _row()})) is True               # structural partial
    assert xr.cacheable(_oc({"AAA": _row()}, after=1)) is False      # rate-limited partial
    assert xr.cacheable(_oc({t: _row() for t in HELD}, after=1)) is False


def test_uncached_read_carries_the_result():
    exc = xr.UncachedRead({"rows": {"AAA": {}}, "measured_at": None})
    assert isinstance(exc, Exception) and exc.result["rows"] == {"AAA": {}}


# ── line (c) ──────────────────────────────────────────────────────────────────────────
def test_unchecked_line_names_or_any_holding():
    assert xr.unchecked_line([], HELD) is None
    assert xr.unchecked_line(None, HELD) is None
    assert (xr.unchecked_line(["BBB", "CCC"], HELD)
            == "No cross-check reading for BBB, CCC: their stop calls stand on the price "
               "history's close (🔴 Act Today).")
    assert (xr.unchecked_line(["AAA"], HELD)
            == "No cross-check reading for AAA: its stop call stands on the price "
               "history's close (🔴 Act Today).")
    assert (xr.unchecked_line(HELD, HELD)
            == "No cross-check reading for any holding: every stop call stands on the price "
               "history's close (🔴 Act Today).")


# ── the money case: a rate-limited partial keeps the measured name's dispute ──────────
def test_rate_limited_partial_keeps_the_dispute_record():
    """The kept rows go to stop_price_dispute.disputed_stops unchanged, so a measured
    disputed name keeps its S2b card (v3's "one fault voids all" would have sold it)."""
    rows = {"AAA": {"prev_ok": False}}
    oc = _oc(rows, before=0, after=1)
    assert oc["state"] == "partial" and "AAA" not in oc["unchecked"]


# ── app.py wiring (source text) ───────────────────────────────────────────────────────
def _fn_src(name: str) -> str:
    i = _APP.index(f"def {name}(")
    j = _APP.index("\ndef ", i + 10)
    return _APP[_APP.rfind("\n", 0, i - 60):j]


def test_ok_reads_faults_around_the_call_and_raises_the_carrier():
    src = _fn_src("_cached_price_xcheck_stamped_ok")
    assert "@st.cache_data(ttl=300" in src
    i_before = src.index("xcheck_read.fault_count(")
    i_call = src.index("crosscheck_prices(")
    i_after = src.index("xcheck_read.fault_count(", i_call)
    assert i_before < i_call < i_after
    assert "xcheck_read.outcome(" in src
    assert "xcheck_read.UncachedRead(" in src
    assert "xcheck_read.cacheable(" in src


def test_outer_wrapper_is_uncached_and_returns_the_carrier_result():
    i = _APP.index("def _cached_price_xcheck_stamped(")
    prev_line = _APP[:i].rstrip().splitlines()[-1].strip()
    assert not prev_line.startswith("@st.cache_data"), prev_line   # (b): no outer cache
    src = _fn_src("_cached_price_xcheck_stamped")
    assert "except xcheck_read.UncachedRead as" in src
    assert ".result" in src
    assert "return None" in src


def test_home_states_the_unchecked_line():
    assert "xcheck_read.unchecked_line(" in _APP

# ── Opus review round 1 ───────────────────────────────────────────────────────────────
def test_ok_never_caches_a_breaker_skip():
    """A paused check (provider cooldown) returns {} with no counter rise; it must raise before
    the call so st.cache_data never stores it as a real "ran_empty" answer."""
    src = _fn_src("_cached_price_xcheck_stamped_ok")
    i_pause = src.index("if crosscheck_validator_degraded():")
    assert i_pause < src.index("crosscheck_prices(")
    assert "raise RuntimeError(" in src[i_pause:src.index("crosscheck_prices(")]


def test_grow_reuses_homes_one_held_read():
    i = _APP.index("def _grow_pc_measure(")
    body = _APP[i:_APP.index("return _out", i)]
    assert "_held_entry = _xc_stamped" in body
    assert "_cached_price_xcheck_stamped(" not in body


def test_unchecked_line_is_its_own_if_not_hidden_by_a_banner():
    i = _APP.index("xcheck_read.unchecked_line(_xc_stamped.get(\"unchecked\"), held_tickers)):")
    line_start = _APP.rfind("\n", 0, _APP.rfind("if (not _xc_validator_down and not _xc_unread", 0, i)) + 1
    head = _APP[line_start:i]
    assert head.lstrip().startswith("if (not _xc_validator_down and not _xc_unread")
    assert "_xc_bad" not in head and "_xc_quiet" not in head

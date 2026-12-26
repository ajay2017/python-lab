"""XcheckGrowTodaySize C3a (docs/plans/xcheck-grow-today.md; C3 planner "C3a"): the pure engine pieces
the app wires in C3b. Nothing here imports app.py.

* `price_check_run` STAMPED mode (`make_reader(..., measure=...)`), `checked()` and the pure
  `memo_stale`: each name is judged on its OWN measurement stamp, never the reader's clock.
* `entry_rr_hold.price_held_today` / `in_lane(..., price_held=)`: a name Grow Today price-held is out
  of the lane FIRST, also after a trade bumped the epoch (no readable lane budget).
* `buy_decision.decide`: this surface's own DISPUTED read puts a NOT-HELD name out of Grow's lane, so
  the price hold, G-40 and the R:R bar all apply; a held name's output ignores the price check.
* `redeploy_buy_check.decide(price_check=)`: the dispute / unchecked legs, Grow's own held name reads
  none.
* `grow_price_held_view.lines`: the exact reserved / not-reserved strings.

Time-context matrix: a 09:28 pre-open gap read at 09:31, a 15:58 gap read at 16:02, a Saturday and
the 12-25 holiday stamp, the half-day close, DST day 2026-11-02, a cache from another ET day.
No network, no DB, no live clock, no streamlit.
"""
from __future__ import annotations

import ast
import datetime
import inspect
import pathlib
import sys
from datetime import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import buy_decision as bd
from stock_analyzer import entry_rr_hold as erh
from stock_analyzer import grow_price_held_view as gphv
from stock_analyzer import price_check_run as pcr
from stock_analyzer import price_dispute_hold as pdh
from stock_analyzer import redeploy_buy_check as rbc
from tests._ast_cache import shared_tree
from tests.test_buy_decision import EPOCH, NOW as BD_NOW, TICKER, TODAY, _book, _memo, _run, _sctx
from tests.test_entry_timing_c2 import _bd_bundle_for, _data
from tests.test_price_dispute_hold import AGREE, DISPUTED_PREV, UNCHECKED
from tests.test_redeploy_buy_check import _decide as _rbc_decide, _earn_bundle
from tests.test_redeploy_buy_check import T as TICKER_RBC

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
ET = ZoneInfo("America/New_York")
MON = (2026, 12, 28)


def _at(h, mi, ymd=MON):
    return dt(*ymd, h, mi, tzinfo=ET)


_PREV_BAD = {"prev_ok": False, "prev_gap_pct": 0.82}
_PREV_GOOD = {"prev_ok": True, "prev_gap_pct": 0.01}
_LIVE_BAD = {"live_ok": False, "live_gap_pct": 4.2}


class _Measure:
    """A measure callable: `table[name]` is that name's stamped entry (missing = omitted)."""

    def __init__(self, table=None, raises=None, ret="table"):
        self.table, self.raises, self.ret, self.calls = table or {}, raises, ret, []

    def __call__(self, names):
        self.calls.append(list(names))
        if self.raises is not None:
            raise self.raises
        if self.ret != "table":
            return self.ret
        return {n: self.table[n] for n in names if n in self.table}


def _entry(name, row, when):
    return {"rows": {name: row}, "measured_at": when}


def _never(*_a, **_k):
    raise AssertionError("the reader's own crosscheck / clock must not be used in STAMPED mode")


def _reader(m, *, paused=False, log=None):
    return pcr.make_reader(_never, _never, paused, log, measure=m)


# ═══════════════════ 1. the STAMPED reader ════════════════════════════════════════════
def test_each_name_is_judged_on_its_own_stamp_and_never_the_readers_clock():
    m = _Measure({"AAA": _entry("AAA", _PREV_BAD, _at(10, 0)),
                  "BBB": _entry("BBB", _PREV_GOOD, _at(10, 5))})
    r = _reader(m)
    r.prefetch(["AAA", "BBB"])
    assert m.calls == [["AAA", "BBB"]]
    a, b = r.state("AAA"), r.state("BBB")
    assert (a["state"], a["measured_at"]) == (pdh.DISPUTED, _at(10, 0))
    assert (b["state"], b["measured_at"]) == (pdh.AGREE, _at(10, 5))
    assert len(m.calls) == 1                                 # all memoised; _never() never ran


def test_a_pre_open_live_gap_read_after_the_open_stays_unchecked():
    # measured 09:28 (pre-open), read by the page at 09:31: the stamp decides, not the read time
    m = _Measure({"AAA": _entry("AAA", _LIVE_BAD, _at(9, 28))})
    assert _reader(m).state("AAA")["state"] == pdh.UNCHECKED
    # the same row stamped inside the session is a dispute (control: the row alone disputes)
    m2 = _Measure({"AAA": _entry("AAA", _LIVE_BAD, _at(9, 31))})
    assert _reader(m2).state("AAA")["state"] == pdh.DISPUTED


def test_a_live_gap_measured_at_1558_read_at_1602_stays_disputed():
    m = _Measure({"AAA": _entry("AAA", _LIVE_BAD, _at(15, 58))})
    st = _reader(m).state("AAA")
    assert st["state"] == pdh.DISPUTED and st["leg"] == "live" and st["measured_at"] == _at(15, 58)
    assert _reader(_Measure({"AAA": _entry("AAA", _LIVE_BAD, _at(16, 2))})).state(
        "AAA")["state"] == pdh.UNCHECKED                      # stamped after the close


@pytest.mark.parametrize("when", [_at(10, 30, (2026, 12, 26)),      # Saturday
                                  _at(10, 30, (2026, 12, 25)),      # the Christmas holiday
                                  _at(13, 5, (2026, 12, 24))])      # the half day, after its close
def test_a_live_gap_stamped_on_a_closed_clock_is_unchecked(when):
    m = _Measure({"AAA": _entry("AAA", _LIVE_BAD, when)})
    assert _reader(m).state("AAA")["state"] == pdh.UNCHECKED


def test_the_prior_close_leg_disputes_at_any_stamp_and_dst_day_reads_normally():
    for when in (_at(9, 28), _at(17, 0), _at(10, 30, (2026, 12, 26))):
        assert _reader(_Measure({"AAA": _entry("AAA", _PREV_BAD, when)})).state(
            "AAA")["state"] == pdh.DISPUTED
    dst = _at(10, 30, (2026, 11, 2))                          # the Monday after the fall-back
    assert _reader(_Measure({"AAA": _entry("AAA", _LIVE_BAD, dst)})).state(
        "AAA")["state"] == pdh.DISPUTED


def test_a_name_the_measure_omits_or_returns_none_for_is_unchecked():
    m = _Measure({"AAA": _entry("AAA", _PREV_BAD, _at(10, 0)), "NOPE": None})
    r = _reader(m)
    r.prefetch(["AAA", "NOPE", "MISSING"])
    assert [r.state(n)["state"] for n in ("AAA", "NOPE", "MISSING")] == [
        pdh.DISPUTED, pdh.UNCHECKED, pdh.UNCHECKED]
    assert r.disputed() == ["AAA"]


@pytest.mark.parametrize("ret", [None, [], "junk", 7])
def test_a_non_dict_measure_result_is_unchecked_for_every_name(ret):
    r = _reader(_Measure(ret=ret))
    r.prefetch(["AAA", "BBB"])
    assert r.state("AAA")["state"] == r.state("BBB")["state"] == pdh.UNCHECKED


def test_a_measure_that_raises_is_unchecked_and_not_retried():
    m = _Measure(raises=RuntimeError("batch down"))
    r = _reader(m)
    r.prefetch(["AAA", "BBB"])
    assert r.state("AAA")["state"] == r.state("BBB")["state"] == pdh.UNCHECKED
    assert m.calls == [["AAA", "BBB"]] and r.disputed() == []


def test_paused_makes_zero_measure_calls():
    m = _Measure({"AAA": _entry("AAA", _PREV_BAD, _at(10, 0))})
    r = _reader(m, paused=True)
    r.prefetch(["AAA"])
    assert r.state("AAA")["state"] == r.state("ZZZ")["state"] == pdh.UNCHECKED
    assert m.calls == []


def test_a_refill_name_costs_one_per_name_measure_call_and_dispute_logs_once():
    lines: list = []
    m = _Measure({"AAA": _entry("AAA", _PREV_BAD, _at(10, 0)),
                  "REF": _entry("REF", _PREV_BAD, _at(10, 1))})
    r = _reader(m, log=lines.append)
    r.prefetch(["AAA"])
    assert r.state("ref")["state"] == pdh.DISPUTED
    assert m.calls == [["AAA"], ["REF"]]
    r.state("AAA")
    assert [ln.split()[1] for ln in lines] == ["AAA", "REF"]


def test_checked_lists_every_name_read_whatever_its_state():
    m = _Measure({"ZED": _entry("ZED", _PREV_BAD, _at(10, 0)),
                  "AAA": _entry("AAA", _PREV_GOOD, _at(10, 0))})
    r = _reader(m)
    assert r.checked() == []
    r.prefetch(["ZED", "AAA", "NONE"])
    assert r.checked() == ["AAA", "NONE", "ZED"] and r.disputed() == ["ZED"]
    # the classic (crosscheck + clock) reader has it too
    c = pcr.make_reader(lambda names: {n: _PREV_GOOD for n in names}, lambda: _at(10, 0), False)
    c.prefetch(["BBB"])
    assert c.checked() == ["BBB"]


def test_the_classic_reader_is_unchanged_without_measure():
    calls: list = []

    def cc(names):
        calls.append(list(names))
        return {"AAA": _PREV_BAD}

    r = pcr.make_reader(cc, lambda: _at(10, 0), False)
    assert r.state("AAA")["state"] == pdh.DISPUTED and calls == [["AAA"]]


# ═══════════════════ 2. memo_stale ════════════════════════════════════════════════════
def _dispute(name, when=None):
    return _entry(name, _PREV_BAD, when or _at(10, 0))


def _agree(name):
    return _entry(name, _PREV_GOOD, _at(10, 0))


def test_a_dispute_that_appeared_or_cleared_makes_the_memo_stale():
    appeared = _Measure({"AAA": _dispute("AAA"), "BBB": _agree("BBB")})
    assert pcr.memo_stale(["AAA", "BBB"], [], appeared, False) is True
    cleared = _Measure({"AAA": _agree("AAA")})
    assert pcr.memo_stale(["AAA"], ["AAA"], cleared, False) is True
    swapped = _Measure({"AAA": _agree("AAA"), "BBB": _dispute("BBB")})
    assert pcr.memo_stale(["AAA", "BBB"], ["AAA"], swapped, False) is True


def test_an_unchanged_disputed_set_is_fresh_and_an_agree_unchecked_flap_is_not_stale():
    same = _Measure({"AAA": _dispute("AAA"), "BBB": _agree("BBB")})
    assert pcr.memo_stale(["AAA", "BBB"], ["AAA"], same, False) is False
    assert same.calls == [["AAA", "BBB"]]                     # one batch re-read
    # BBB agreed at build and now reads unchecked (no row), then the reverse: never stale
    assert pcr.memo_stale(["BBB"], [], _Measure({}), False) is False
    assert pcr.memo_stale(["BBB"], [], _Measure({"BBB": _agree("BBB")}), False) is False


def test_an_empty_checked_list_is_fresh_with_zero_calls():
    m = _Measure({"AAA": _dispute("AAA")})
    assert pcr.memo_stale([], [], m, False) is False
    assert pcr.memo_stale([], ["AAA"], m, False) is False
    assert m.calls == []


@pytest.mark.parametrize("checked", [None, "AAA", ("AAA",), {"AAA"}, 7])
def test_a_malformed_checked_list_is_stale(checked):
    assert pcr.memo_stale(checked, [], _Measure(), False) is True


def test_a_malformed_disputed_list_or_a_raising_measure_is_handled():
    assert pcr.memo_stale(["AAA"], None, _Measure(), False) is True          # nothing to compare
    boom = _Measure(raises=RuntimeError("down"))
    # the re-read fails -> unchecked -> no dispute now: a build that held a name is stale,
    # one that held nothing is not
    assert pcr.memo_stale(["AAA"], ["AAA"], boom, False) is True
    assert pcr.memo_stale(["AAA"], [], boom, False) is False
    assert pcr.memo_stale(["AAA"], [], lambda names: 1 / 0, False) is False  # never raises


def test_memo_stale_is_case_insensitive_and_paused_makes_zero_calls():
    m = _Measure({"AAA": _dispute("AAA")})
    assert pcr.memo_stale(["aaa", " AAA "], ["Aaa"], m, False) is False
    p = _Measure({"AAA": _dispute("AAA")})
    assert pcr.memo_stale(["AAA"], ["AAA"], p, True) is True                # held name can't be shown
    assert pcr.memo_stale(["AAA"], [], p, True) is False
    assert p.calls == []


# ═══════════════════ 3. price_held_today / in_lane ════════════════════════════════════
def _raw(day=TODAY, held=("AAA",), tickers=(TICKER,)):
    return {"day": day.isoformat(), "grow_tickers": list(tickers), "per_ticker": {},
            "price_held": list(held) if held is not None else None}


def test_price_held_today_reads_a_same_day_list_only():
    assert erh.price_held_today(_raw(held=("aaa", " Bbb "), tickers=()), TODAY) == frozenset({"AAA", "BBB"})
    assert erh.price_held_today(_raw(held=()), TODAY) == frozenset()          # checked, none
    assert erh.price_held_today(_raw(), TODAY + datetime.timedelta(days=1)) is None   # a stale cache
    assert erh.price_held_today(_raw(day=TODAY - datetime.timedelta(days=3)), TODAY) is None  # weekend
    assert erh.price_held_today(_raw(held=None), TODAY) is None
    assert erh.price_held_today({**_raw(), "price_held": "AAA"}, TODAY) is None
    assert erh.price_held_today({"day": TODAY.isoformat()}, TODAY) is None   # a pre-C1 cache
    for bad in (None, [], "x", 5):
        assert erh.price_held_today(bad, TODAY) is None
    assert erh.price_held_today(_raw(), None) is None


def test_in_lane_refuses_the_exemption_first_whatever_the_grow_list_or_allocation_says():
    alloc = {TICKER: {"source": "scan:morning", "released_at": None}}
    in_list = {"day": TODAY.isoformat(), "grow_tickers": [TICKER], "per_ticker": {}}
    assert erh.in_lane(TICKER, in_list, alloc, TODAY) is True
    assert erh.in_lane(TICKER, in_list, alloc, TODAY, price_held=frozenset({TICKER})) is False
    assert erh.in_lane(TICKER.lower(), in_list, alloc, TODAY, price_held={f" {TICKER.lower()} "}) is False
    # an unreadable lane budget and unreadable allocations: still False, not None
    assert erh.in_lane(TICKER, None, None, TODAY, price_held=frozenset({TICKER})) is False
    # another name in the set, or an empty / None set, changes nothing
    assert erh.in_lane(TICKER, in_list, alloc, TODAY, price_held=frozenset({"OTHER"})) is True
    assert erh.in_lane(TICKER, in_list, alloc, TODAY, price_held=frozenset()) is True
    assert erh.in_lane(TICKER, in_list, alloc, TODAY, price_held=None) is True
    assert erh.in_lane(TICKER, None, None, TODAY, price_held=None) is None


def test_after_an_epoch_bump_the_raw_cache_dispute_still_refuses_an_emailed_grow_pick():
    # a trade bumped the epoch: `lane_budget` reads None, an unreleased Grow allocation would say True
    raw = _raw(held=(TICKER,), tickers=())
    memo = _memo(epoch=EPOCH)
    assert erh.lane_budget(raw, memo, TODAY, EPOCH + 1) is None
    alloc = {TICKER: {"source": "scan:morning", "released_at": None}}
    assert erh.in_lane(TICKER, None, alloc, TODAY) is True                     # the gap, before C3a
    ph = erh.price_held_today(raw, TODAY)
    assert erh.in_lane(TICKER, None, alloc, TODAY, price_held=ph) is False
    # a cache from another day gives no price_held: the allocation reads as before
    old = erh.price_held_today(_raw(day=TODAY - datetime.timedelta(days=1), held=(TICKER,)), TODAY)
    assert old is None and erh.in_lane(TICKER, None, alloc, TODAY, price_held=old) is True


def test_a_malformed_price_held_never_raises():
    assert erh.in_lane(TICKER, None, None, TODAY, price_held=5) is None


def test_the_existing_budget_price_held_read_is_kept():
    b = {"day": TODAY.isoformat(), "grow_tickers": [TICKER], "price_held": [TICKER], "per_ticker": {}}
    assert erh.in_lane(TICKER, b, None, TODAY) is False


def test_price_held_for_adds_the_name_only_for_an_own_disputed_read_on_a_name_that_needs_the_check():
    assert erh.price_held_for(None, TODAY, "ant", DISPUTED_PREV, True) == frozenset({"ANT"})
    assert erh.price_held_for(None, TODAY, " ant ", DISPUTED_PREV, True) == frozenset({"ANT"})
    assert erh.price_held_for(None, TODAY, "ANT", DISPUTED_PREV, False) == frozenset()
    assert erh.price_held_for(None, TODAY, "ANT", DISPUTED_PREV, None) == frozenset()   # `is True`
    assert erh.price_held_for(None, TODAY, "ANT", DISPUTED_PREV, 1) == frozenset()
    for pc in (AGREE, UNCHECKED, None):
        assert erh.price_held_for(None, TODAY, "ANT", pc, True) == frozenset()


def test_price_held_for_unions_todays_cache_with_the_own_read_and_ignores_another_days_cache():
    cache = _raw(held=("aaa", "bbb"), tickers=())
    assert erh.price_held_for(cache, TODAY, "ANT", AGREE, True) == frozenset({"AAA", "BBB"})
    assert erh.price_held_for(cache, TODAY, "ANT", DISPUTED_PREV, True) == frozenset({"AAA", "BBB", "ANT"})
    old = _raw(day=TODAY - datetime.timedelta(days=1), held=("aaa",), tickers=())
    assert erh.price_held_for(old, TODAY, "ANT", AGREE, True) == frozenset()
    assert erh.price_held_for(old, TODAY, "ANT", DISPUTED_PREV, True) == frozenset({"ANT"})
    assert isinstance(erh.price_held_for(cache, TODAY, "ANT", AGREE, True), frozenset)


def test_price_held_for_with_a_malformed_price_check_reads_the_cache_set_only_and_never_raises():
    cache = _raw(held=("aaa",), tickers=())
    for bad in ("junk", 5, [], {"state": None}, {"state": "weird"}):
        assert erh.price_held_for(cache, TODAY, "ANT", bad, True) == frozenset({"AAA"})
        assert erh.price_held_for(None, TODAY, "ANT", bad, True) == frozenset()
    assert erh.price_held_for(object(), object(), "ANT", DISPUTED_PREV, True) == frozenset({"ANT"})
    assert erh.price_held_for(None, TODAY, "  ", DISPUTED_PREV, True) == frozenset()


def test_price_held_for_fails_closed_to_the_ticker_when_its_own_read_raises(monkeypatch):
    def _boom(*_a, **_k):
        raise RuntimeError("boom")
    monkeypatch.setattr(erh, "price_held_today", _boom)
    assert erh.price_held_for(_raw(), TODAY, "ant", AGREE, True) == frozenset({"ANT"})
    assert erh.in_lane("ANT", None, {"ANT": {"source": "scan:morning"}}, TODAY,
                       price_held=erh.price_held_for(_raw(), TODAY, "ant", AGREE, True)) is False


# ═══════════════════ 4. buy_decision ══════════════════════════════════════════════════
def _bdecide(data, *, book, price_check=None, epoch=EPOCH):
    run = _run()
    run["run_ctx"] = {**run["run_ctx"], "as_of": TODAY}
    return bd.decide(ticker=TICKER, bundle=_bd_bundle_for(data), sctx=_sctx(),
                     news_items=[{"title": "Fine quarter", "compound": 0.3}], book=book,
                     run=run, today=TODAY, now_et=BD_NOW, epoch=epoch, price_check=price_check)


def _lane_book(**over):
    return _book(budget={"day": TODAY.isoformat(), "grow_tickers": [TICKER], "per_ticker": {}},
                 allocs={}, **over)


_STRETCHED = _data(108.0)                       # 4.0 ATRs over a flat 100 average: G-40 holds it
_POOR_RR = _data(100.0, upside=12.0)            # 12 / 8 = 1.5:1: below the entry bar


def test_a_grow_lane_name_skips_g40_and_the_rr_bar_until_this_surface_reads_it_disputed():
    for data in (_STRETCHED, _POOR_RR):
        for pc in (None, AGREE, UNCHECKED):
            d = _bdecide(data, book=_lane_book(), price_check=pc)
            assert d["grow_lane"] is True and d["offer_size"] is True and d["holds"] == []


def test_an_own_disputed_read_applies_the_price_hold_g40_and_the_rr_bar():
    d = _bdecide(_data(100.0), book=_lane_book(), price_check=DISPUTED_PREV)
    assert d["grow_lane"] is False and d["offer_size"] is False
    assert d["hold"]["check"] == "price_dispute"
    st = _bdecide(_STRETCHED, book=_lane_book(), price_check=DISPUTED_PREV)
    assert st["grow_lane"] is False and st["hold"]["check"] == "stretch"      # a policy hold binds first
    assert "price_dispute" in {h["check"] for h in st["holds"]}
    rr = _bdecide(_POOR_RR, book=_lane_book(), price_check=DISPUTED_PREV)
    assert rr["grow_lane"] is False and "rr" in {h["check"] for h in rr["holds"]}
    assert "price_dispute" in {h["check"] for h in rr["holds"]}


def test_a_stretch_hold_the_lane_exemption_would_skip_clears_when_the_price_sources_agree():
    d = _bdecide(_STRETCHED, book=_lane_book(), price_check=DISPUTED_PREV)
    disp = next(h for h in d["holds"] if h["check"] == "price_dispute")
    assert d["hold"]["check"] == "stretch" and d["offer_size"] is False
    assert d["hold"]["clears_when"] == disp["clears_when"] == f"{TICKER}'s two price sources agree again"
    assert next(h for h in d["holds"] if h["check"] == "stretch")["clears_when"] == disp["clears_when"]
    assert any(h is d["hold"] for h in d["holds"]) and d["holds"].count(d["hold"]) == 1
    banner = bd._entry_elig.analysis_hold_banner(d)
    assert "Clears when: NEWT's two price sources agree again." in banner["body"]
    assert "price sources disagree" in banner["body"].split("Also:")[1]     # the dispute is listed once
    assert "ATRs" not in banner["body"].split("Clears when:")[1]


def test_a_poor_rr_name_with_an_own_dispute_is_bound_by_the_dispute_whose_clears_when_stands():
    d = _bdecide(_POOR_RR, book=_lane_book(), price_check=DISPUTED_PREV)
    assert d["hold"]["check"] == "price_dispute" and "rr" in {h["check"] for h in d["holds"]}
    assert d["hold"]["clears_when"] == f"{TICKER}'s two price sources agree again"


def test_a_stretch_hold_keeps_its_own_clears_when_unless_this_surfaces_own_dispute_removed_the_lane():
    not_lane = _book(budget={"day": TODAY.isoformat(), "grow_tickers": [], "per_ticker": {}}, allocs={})
    d = _bdecide(_STRETCHED, book=not_lane, price_check=DISPUTED_PREV)      # never in the lane
    assert d["hold"]["check"] == "stretch" and "ATRs" in d["hold"]["clears_when"]
    lane = _bdecide(_STRETCHED, book=_lane_book(), price_check=AGREE)       # in the lane, no dispute
    assert lane["offer_size"] is True and lane["holds"] == []
    # a hold the lane read does not decide: the dispute is not what clears it, the text stays
    out = {"hold": {"check": "stretch", "clears_when": "price falls"},
           "holds": [{"check": "stretch", "clears_when": "price falls"},
                     {"check": "sector", "clears_when": "room opens"},
                     {"check": "price_dispute", "clears_when": "agree"}]}
    assert bd._dispute_clears(out, DISPUTED_PREV, True) is out
    only = {"hold": {"check": "stretch", "clears_when": "price falls"},
            "holds": [{"check": "stretch", "clears_when": "price falls"},
                      {"check": "price_dispute", "clears_when": "agree"}]}
    new = bd._dispute_clears(only, DISPUTED_PREV, True)
    assert new is not only and new["hold"]["clears_when"] == "agree"
    assert only["hold"]["clears_when"] == "price falls"                      # the input is never mutated
    assert bd._dispute_clears(only, AGREE, True) is only and bd._dispute_clears(only, DISPUTED_PREV, False) is only


def test_the_raw_budget_price_held_applies_after_an_epoch_bump_without_an_own_read():
    raw = {"day": TODAY.isoformat(), "grow_tickers": [TICKER], "price_held": [TICKER],
           "per_ticker": {}}
    book = _book(budget=raw, allocs={TICKER: {"source": "scan:morning", "released_at": None}},
                 memo=_memo(epoch=EPOCH))
    bumped = _bdecide(_POOR_RR, book=book, epoch=EPOCH + 1)           # no price_check wired
    assert bumped["grow_lane"] is False and "rr" in {h["check"] for h in bumped["holds"]}
    # another ET day's cache: its price_held is not read; the allocation still puts it in lane
    old = dict(raw, day=(TODAY - datetime.timedelta(days=1)).isoformat())
    d = _bdecide(_POOR_RR, book=_book(budget=old, allocs=book["allocs"], memo=_memo(epoch=EPOCH)),
                 epoch=EPOCH + 1)
    assert d["grow_lane"] is True and d["offer_size"] is True


def test_a_held_buy_with_a_disputed_price_check_is_identical_to_an_unchecked_one():
    # F-385's scope is not-held names: `buy_call_relay.needs_price_check` is False for a held name
    # and the relay passes UNCHECKED, so `decide` must be blind to the check for a held name
    held = _book(held_set={TICKER}, budget={"day": TODAY.isoformat(), "grow_tickers": [TICKER],
                                            "per_ticker": {}}, allocs={})
    for data in (_data(100.0), _STRETCHED):
        want = _bdecide(data, book=held, price_check=UNCHECKED)
        assert _bdecide(data, book=held, price_check=DISPUTED_PREV) == want
        assert _bdecide(data, book=held, price_check=None) == want
    # a not-held Hold / Sell has no entry: the check is not read either (needs_price_check False)
    from tests.test_buy_decision import _bundle as _bd_bundle
    for label in ("Hold", "Sell"):
        nh = _book(budget={"day": TODAY.isoformat(), "grow_tickers": [], "per_ticker": {}}, allocs={})
        bundle = _bd_bundle(label=label)
        def _go(pc):
            run = _run()
            return bd.decide(ticker=TICKER, bundle=bundle, sctx=_sctx(), news_items=[], book=nh,
                             run=run, today=TODAY, now_et=BD_NOW, epoch=EPOCH, price_check=pc)
        assert _go(DISPUTED_PREV) == _go(UNCHECKED) == _go(None)
    unlaned = _book(held_set={TICKER}, allocs={TICKER: {"source": "scan:morning", "released_at": None}})
    assert (_bdecide(_data(100.0), book=unlaned, price_check=DISPUTED_PREV)
            == _bdecide(_data(100.0), book=unlaned, price_check=UNCHECKED))


# ═══════════════════ 5. the redeploy headline ═════════════════════════════════════════
def test_redeploy_default_and_an_agreeing_price_are_unchanged():
    base = _rbc_decide()
    assert _rbc_decide(price_check=None) == _rbc_decide(price_check=AGREE) == base
    assert base["state"] == rbc.STATE_PASS and base["unchecked"] == []


def test_redeploy_holds_a_disputed_name_with_the_exact_sentence_and_clear_condition():
    res = _rbc_decide(price_check=DISPUTED_PREV)
    assert res["state"] == rbc.STATE_HELD
    leg = res["binding"]
    assert leg["check"] == pdh.CHECK_PRICE_DISPUTE
    reason = pdh.entry_result(DISPUTED_PREV, ticker="SNOW", grow_lane=None)["reason"]
    assert leg["reason"] == reason and leg["sentence"] == f"{reason}."
    assert leg["clears_when"] == "when its two price sources agree again"
    assert res["sentence"] == leg["sentence"] and res["clears_when"] == leg["clears_when"]
    assert "$" not in res["sentence"] and "**" not in res["sentence"]


def test_redeploy_a_policy_hold_binds_before_the_dispute_and_both_are_listed():
    res = _rbc_decide(bundle=_earn_bundle(0), price_check=DISPUTED_PREV)
    assert [h["check"] for h in res["holds"]] == ["earnings", pdh.CHECK_PRICE_DISPUTE]
    assert res["binding"]["check"] == "earnings"


def test_redeploy_an_unchecked_price_passes_with_the_not_checked_note():
    res = _rbc_decide(price_check=UNCHECKED)
    assert res["state"] == rbc.STATE_PASS and res["holds"] == []
    assert res["unchecked"] == [{"check": pdh.CHECK_PRICE_UNCHECKED,
                                 "why": "SNOW's price couldn't be checked against a second source"}]


def test_redeploy_a_grow_held_name_reads_no_price_check_and_a_grow_lane_name_none():
    grow_item = {"bucket": "price_held_picks", "reason": "its two price sources disagree",
                 "clears_when": "when its two price sources agree again", "gate_id": None}
    res = _rbc_decide(grow_item=grow_item, price_check=DISPUTED_PREV)
    assert [h["check"] for h in res["holds"]] == [rbc.CHECK_GROW_HELD]
    assert _rbc_decide(grow_item=grow_item, price_check=UNCHECKED)["unchecked"] == []


def test_redeploy_a_grow_lane_name_with_an_own_disputed_read_is_held_by_the_price_dispute():
    res = _rbc_decide(grow_lane=True, price_check=DISPUTED_PREV)
    assert res["state"] == rbc.STATE_HELD
    assert res["binding"]["check"] == pdh.CHECK_PRICE_DISPUTE
    assert [h["check"] for h in res["holds"]] == [pdh.CHECK_PRICE_DISPUTE]


def test_redeploy_a_grow_lane_name_with_an_agreeing_price_passes_with_no_note():
    res = _rbc_decide(grow_lane=True, price_check=AGREE)
    assert res["state"] == rbc.STATE_PASS and res["holds"] == [] and res["unchecked"] == []


def test_redeploy_a_grow_lane_name_with_an_unchecked_price_passes_with_no_note_today():
    # what the code does for a lane name: `price_dispute_hold.entry_result` returns None for
    # grow_lane True before it reads the state, so UNCHECKED carries no "couldn't be checked" note
    res = _rbc_decide(grow_lane=True, price_check=UNCHECKED)
    assert res["state"] == rbc.STATE_PASS and res["holds"] == [] and res["unchecked"] == []


def test_redeploy_a_held_name_is_not_read_as_a_disputed_new_entry():
    res = _rbc_decide(held={TICKER_RBC}, grow_lane=True, price_check=DISPUTED_PREV)
    assert [h["check"] for h in res["holds"]] == [rbc.CHECK_ALREADY_HELD]


def test_redeploy_a_held_name_reads_no_price_check_whatever_the_lane():
    # a held name gets the already_held hold alone: no dispute leg behind it, no "Not checked" note
    for lane in (True, False, None):
        for pc in (DISPUTED_PREV, UNCHECKED):
            res = _rbc_decide(held={TICKER_RBC}, grow_lane=lane, price_check=pc)
            assert [h["check"] for h in res["holds"]] == [rbc.CHECK_ALREADY_HELD], (lane, pc)
            assert res["unchecked"] == [], (lane, pc)


def test_buy_decision_and_redeploy_give_the_same_call_for_a_lane_name_whatever_the_price_read():
    for pc, want_hold in ((DISPUTED_PREV, True), (AGREE, False)):
        analysis = _bdecide(_data(100.0), book=_lane_book(), price_check=pc)
        redeploy = _rbc_decide(grow_lane=True, price_check=pc)
        assert (analysis["offer_size"] is False) is want_hold
        assert (redeploy["state"] == rbc.STATE_HELD) is want_hold
        if want_hold:
            assert analysis["hold"]["check"] == redeploy["binding"]["check"] == pdh.CHECK_PRICE_DISPUTE
        else:
            assert analysis["holds"] == redeploy["holds"] == []


def test_redeploy_a_malformed_price_state_is_the_unchecked_note():
    res = _rbc_decide(price_check="junk")
    assert res["state"] == rbc.STATE_PASS and [u["check"] for u in res["unchecked"]] == ["price_xcheck"]


# ═══════════════════ 6. grow_price_held_view ══════════════════════════════════════════
_REASON = "ANT's two price sources disagree on its prior close (0.82% apart, more than the 0.5% limit)"
_CLEARS = "ANT's two price sources agree again"
_ITEM = {"ticker": "ant", "reason": _REASON, "clears_when": _CLEARS, "check": "price_dispute"}
_DAY = TODAY.isoformat()


def _holder(tk="ANT", shares=3, source="scan:morning", **over):
    return {"ticker": tk, "shares": shares, "source": source, "created_at": "2026-12-21T14:45:00+00:00",
            **over}


def _view(items=(_ITEM,), holders=(), day=_DAY, today=TODAY, releasable=None):
    return gphv.lines(list(items), None if holders is None else list(holders), day, today, releasable)


def test_a_reserved_name_says_it_is_no_longer_a_buy_and_its_room_stays_reserved():
    out = _view(holders=[_holder()])
    assert out == [{"ticker": "ANT", "line": (
        f"**ANT** — no longer a buy today: {_REASON}. Its 3-share room stays reserved in today's "
        f"budget. Clears when {_CLEARS}.")}]


def test_the_release_sentence_appears_only_for_a_reserved_ticker_in_the_releasable_set():
    held = _view(holders=[_holder()], releasable=["ANT"])[0]["line"]
    assert held == (f"**ANT** — no longer a buy today: {_REASON}. Its 3-share room stays reserved in "
                    f"today's budget. Tap \"Not buying these today?\" above to free its room. "
                    f"Clears when {_CLEARS}.")
    assert "to free its room" not in _view(holders=[_holder()], releasable=None)[0]["line"]
    assert "to free its room" not in _view(holders=[_holder()], releasable=[])[0]["line"]
    assert "to free its room" not in _view(holders=[], releasable=["ANT"])[0]["line"]   # not reserved
    assert "to free its room" in _view(holders=[_holder()], releasable={" ant "})[0]["line"]
    for bad in ("ANT", True, 1):                                         # not a collection of tickers
        assert "to free its room" not in _view(holders=[_holder()], releasable=bad)[0]["line"]


def test_the_release_is_offered_per_ticker_in_one_call():
    zed = {"ticker": "ZED", "reason": "r", "clears_when": "c"}
    items = [_ITEM, zed, {"ticker": "NEW", "reason": "r", "clears_when": "c"}]
    holders = [_holder("ANT", 3), _holder("ZED", 5, source="intraday")]
    out = {o["ticker"]: o["line"] for o in _view(items=items, holders=holders, releasable=["ANT", "NEW"])}
    assert "to free its room" in out["ANT"]                               # reserved + releasable
    assert "Its 5-share room stays reserved in today's budget." in out["ZED"]
    assert "to free its room" not in out["ZED"]                           # reserved, not releasable
    assert out["NEW"] == "**NEW** — not a buy today: r. Clears when c."   # releasable but not reserved
    none = {o["ticker"]: o["line"] for o in _view(items=items, holders=holders, releasable=None)}
    assert all("to free its room" not in ln for ln in none.values())


def test_a_reserved_name_without_a_readable_share_count_says_its_room_stays_reserved():
    for sh in (None, 0, 0.5, "3", True):
        line = _view(holders=[_holder(shares=sh)])[0]["line"]
        assert "Its room stays reserved." in line and "-share room" not in line
        assert "stay held" not in line and "stays held" not in line


def test_a_name_with_no_unreleased_grow_allocation_is_simply_not_a_buy_today():
    expect = [{"ticker": "ANT", "line": f"**ANT** — not a buy today: {_REASON}. Clears when {_CLEARS}."}]
    assert _view(holders=[]) == expect
    assert _view(holders=[_holder(source="scan:watchlist")]) == expect       # a Watchlist email
    assert _view(holders=[_holder(source=None)]) == expect
    assert _view(holders=[_holder(released_at="2026-12-21T15:12:00+00:00")]) == expect
    assert _view(holders=[_holder(tk="OTHER")]) == expect
    assert _view(holders=None) == expect                                     # holders unread


@pytest.mark.parametrize("source", ["scan:morning", "intraday"])
def test_both_grow_email_sources_reserve(source):
    assert "no longer a buy today" in _view(holders=[_holder(source=source)])[0]["line"]


def test_a_cache_from_another_et_day_reserves_nothing():
    for day in ((TODAY - datetime.timedelta(days=1)).isoformat(), None, "junk"):
        line = _view(holders=[_holder()], day=day)[0]["line"]
        assert "not a buy today" in line and "no longer" not in line
    assert "no longer" not in _view(holders=[_holder()], today=TODAY + datetime.timedelta(days=3))[0]["line"]


def test_lines_keep_order_dedupe_and_skip_junk_items():
    items = [{"ticker": "zed", "reason": "r1.", "clears_when": "when it clears"},
             "junk", None, {"ticker": ""}, {"reason": "no ticker"},
             {"ticker": "ZED", "reason": "dup"}, {"ticker": "aaa"}]
    out = _view(items=items)
    assert [o["ticker"] for o in out] == ["ZED", "AAA"]
    assert out[0]["line"] == "**ZED** — not a buy today: r1. Clears when it clears."   # no "..", no "when when"
    assert out[1]["line"] == ("**AAA** — not a buy today: its two price sources disagree. "
                              "Clears when its two price sources agree again.")


def test_text_is_plain_no_dollar_or_inner_bold_and_never_raises():
    out = _view(items=[{"ticker": "X", "reason": "a **b** $5 gap", "clears_when": "$9 **ok**"}])
    line = out[0]["line"]
    assert "$" not in line and line.count("**") == 2
    for bad in (None, 5, "x", {}):
        assert gphv.lines(bad, bad, bad, bad, bad) == []
    assert gphv.lines([_ITEM], object(), object(), object(), object())[0]["line"].startswith("**ANT** — not a buy")


def test_the_module_is_pure_and_a_gate_file():
    path = ROOT / "stock_analyzer" / "grow_price_held_view.py"
    mods = set()
    for n in ast.walk(shared_tree(path)):
        if isinstance(n, ast.Import):
            mods |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            mods.add(n.module or "")
    assert not any(m.split(".")[0] in ("streamlit", "requests", "yfinance", "supabase") for m in mods)
    src = path.read_text(encoding="utf-8")
    assert "datetime.now" not in src and "utcnow" not in src and "today(" not in src
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    try:
        import pre_tool_checks as p
    finally:
        sys.path.pop(0)
    assert "stock_analyzer/grow_price_held_view.py" in {s.replace("\\", "/") for s in p._GATE_FILES}


def test_the_new_keyword_arguments_are_keyword_only_and_default_none():
    for fn, name in ((erh.in_lane, "price_held"), (rbc.decide, "price_check"),
                     (pcr.make_reader, "measure")):
        p = inspect.signature(fn).parameters[name]
        assert p.default is None and p.kind is inspect.Parameter.KEYWORD_ONLY

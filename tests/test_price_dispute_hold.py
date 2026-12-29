"""XcheckBuyHold C1 (docs/plans/xcheck-buy-hold.md): a not-held name whose two price sources
disagree is HELD from a new entry, on every page that decides one (📈 Analysis, 🏠 Research,
📋 Watchlist, BWS C3b's lane cards), by ONE shared check and ONE text.

* `price_dispute_hold.ticker_input` turns the app wrapper's measurement
  (``{"rows": {T: row}, "measured_at": aware ET datetime}``) into a state. It decides on the
  row's FLAGS (``prev_ok`` / ``live_ok``), never on the rounded gaps, and judges "the market was
  open" on the MEASURE time (`session_phase`), never the render time.
* `entry_result` is what `entry_eligibility.check_price_dispute` returns: None (not wired, Grow
  Today's own name, or the sources agree), a hold (disputed) or the "price_xcheck" unchecked note.
* `check_price_dispute` is appended LAST to ``DEFAULT_CHECKS`` and is an abstention check: a
  policy hold (G-28 / G-29 / G-37 / G-40) always binds first.

Time-context matrix: weekend / holiday / the open and close edges / the half day / both DST
changes are tested on `ticker_input`. The "trade logged a day late" leg does not apply: nothing
here reads the trade journal.

No network, no DB, no live clock, no streamlit. app.py is never imported by a test; the C1
modules that must NOT be wired yet (the cron, Grow Today, the redeploy headlines) are pinned
structurally (item 10).
"""
from __future__ import annotations

import ast
import inspect
import pathlib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import analysis_verdict_line as avl
from stock_analyzer import buy_decision as bd
from stock_analyzer import constants as C
from stock_analyzer import entry_eligibility as ee
from stock_analyzer import gate_ledger
from stock_analyzer import price_dispute_hold as pdh
from stock_analyzer import unverified_read as uvr
from stock_analyzer import watchlist_advisor as wa
from stock_analyzer import watchlist_card
from tests._ast_cache import shared_tree
from tests.test_buy_decision import (
    NOW as BD_NOW, TICKER, TODAY as BD_TODAY, _book, _bundle as _bd_bundle,
    _etf_bundle as _bd_etf_bundle, _run_for, _rv, _run, _sctx,
)
from tests.test_entry_stretch_live import (
    AS_OF, _FLAT, _card as _stretch_card, _entry_ctx as _stretch_entry_ctx, calm_df,
)
from tests.test_trend_hold_a1 import HOLD_S
from tests.test_watchlist_card import CASES as WC_CASES, _new as _wc_new

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
ET = ZoneInfo("America/New_York")
PREV_TOL = C.DATA_XCHECK_PREVCLOSE_TOL_PCT
LIVE_TOL = C.DATA_XCHECK_LIVE_TOL_PCT

_UNCHECKED_NOTE = {"kind": "unchecked", "check": "price_xcheck",
                   "why": f"{TICKER}'s price couldn't be checked against a second source"}


def at(y, mo, d, h, mi, s=0):
    return datetime(y, mo, d, h, mi, s, tzinfo=ET)


def _row(prev=None, live=None, prev_gap=0.82, live_gap=4.1):
    """A cross-check row: `prev` / `live` are the FLAGS (None = that leg didn't run)."""
    r = {}
    if prev is not None:
        r["prev_gap_pct"], r["prev_ok"] = prev_gap, prev
    if live is not None:
        r["live_gap_pct"], r["live_ok"] = live_gap, live
    return r


def _m(row, when, ticker=TICKER):
    return {"rows": {ticker: row} if row is not None else {}, "measured_at": when}


def _state(row, when, paused=False):
    return pdh.ticker_input(TICKER, _m(row, when), paused=paused)


MON_OPEN = at(2026, 12, 28, 10, 0)
DISPUTED_PREV = _state(_row(prev=False), MON_OPEN)
DISPUTED_LIVE = _state(_row(prev=True, live=False), MON_OPEN)
AGREE = _state(_row(prev=True, live=True), MON_OPEN)
UNCHECKED = pdh.ticker_input(TICKER, None, paused=False)


# ═══════════════════ 1. the ticker_input matrix ═══════════════════════════════════════
def test_constants_of_the_module():
    assert (pdh.CHECK_PRICE_DISPUTE, pdh.CHECK_PRICE_UNCHECKED) == ("price_dispute", "price_xcheck")
    assert (pdh.DISPUTED, pdh.AGREE, pdh.UNCHECKED) == ("disputed", "agree", "unchecked")


@pytest.mark.parametrize("when", [at(2026, 12, 26, 11, 0), at(2026, 12, 25, 11, 0)],
                         ids=["saturday", "christmas"])
def test_weekend_and_holiday_prev_disputed_live_only_is_not(when):
    s = _state(_row(prev=False), when)
    assert s["state"] == pdh.DISPUTED and s["leg"] == "prev"
    # a live-only breach on a closed day is quiet: the prev leg agrees -> AGREE
    s = _state(_row(prev=True, live=False), when)
    assert s["state"] == pdh.AGREE
    # a live-only breach with no prev leg at all can't be judged -> unchecked, never disputed
    s = _state(_row(live=False), when)
    assert s["state"] == pdh.UNCHECKED


@pytest.mark.parametrize("when,disputed", [
    (at(2026, 12, 28, 9, 29, 59), False),     # one second before the open
    (at(2026, 12, 28, 9, 30, 0), True),       # the open
    (at(2026, 12, 28, 15, 59, 59), True),
    (at(2026, 12, 28, 16, 0, 0), False),      # the close
    (at(2026, 12, 24, 12, 59), True),         # half day, a minute before its 13:00 close
    (at(2026, 12, 24, 13, 0), False),         # the half-day close
    (at(2026, 11, 2, 9, 30), True),           # first Monday after the fall DST change (EST)
    (at(2027, 3, 15, 9, 30), True),           # first Monday after the spring DST change (EDT)
    (at(2026, 11, 2, 9, 29, 59), False),
    (at(2027, 3, 15, 9, 29, 59), False),
])
def test_live_leg_is_judged_on_the_measure_clock(when, disputed):
    s = _state(_row(prev=True, live=False), when)
    if disputed:
        assert s["state"] == pdh.DISPUTED and s["leg"] == "live"
    else:
        assert s["state"] != pdh.DISPUTED


def test_r5_straddle_a_row_measured_before_the_open_is_not_disputed_when_read_after_it():
    measured = at(2026, 12, 28, 9, 28)
    # the page reads it at 09:35, but the measure ran at 09:28: the clock is the measure's
    s = _state(_row(prev=True, live=False), measured)
    assert s["state"] != pdh.DISPUTED and s["measured_at"] == measured
    # ...and a prev-close breach does not depend on the clock at all
    assert _state(_row(prev=False), measured)["state"] == pdh.DISPUTED


@pytest.mark.parametrize("when", [None, datetime(2026, 12, 28, 10, 0), "10:00", 5],
                         ids=["none", "naive", "str", "int"])
def test_unknown_phase_or_naive_measure_time_is_not_open(when):
    s = _state(_row(prev=True, live=False), when)
    assert s["state"] != pdh.DISPUTED
    s = _state(_row(live=False), when)
    assert s["state"] == pdh.UNCHECKED
    assert _state(_row(prev=False), when)["state"] == pdh.DISPUTED


def test_paused_none_and_no_row_are_unchecked():
    assert _state(_row(prev=False), MON_OPEN, paused=True)["state"] == pdh.UNCHECKED
    for measured in (None, "x", 5, [], {"rows": None, "measured_at": MON_OPEN},
                     {"rows": {}, "measured_at": MON_OPEN},
                     {"rows": {"OTHR": _row(prev=False)}, "measured_at": MON_OPEN}):
        s = pdh.ticker_input(TICKER, measured, paused=False)
        assert s["state"] == pdh.UNCHECKED and s["leg"] is None


def test_a_row_without_a_usable_flag_is_unchecked_never_agree():
    assert _state({}, MON_OPEN)["state"] == pdh.UNCHECKED
    assert _state({"prev_ok": None, "live_ok": None}, MON_OPEN)["state"] == pdh.UNCHECKED
    assert _state("junk", MON_OPEN)["state"] == pdh.UNCHECKED
    # a live-only agree after hours proves nothing about the prior close
    assert _state(_row(live=True), at(2026, 12, 28, 17, 0))["state"] == pdh.UNCHECKED
    # ...in session it is an agree
    assert _state(_row(live=True), MON_OPEN)["state"] == pdh.AGREE


def test_the_returned_shape_and_values():
    s = DISPUTED_PREV
    assert set(s) == {"state", "leg", "gap_pct", "tol_pct", "measured_at", "row"}
    assert s["leg"] == "prev" and s["gap_pct"] == 0.82 and s["tol_pct"] == PREV_TOL
    assert s["measured_at"] == MON_OPEN and s["row"] == _row(prev=False)
    s = DISPUTED_LIVE
    assert s["leg"] == "live" and s["gap_pct"] == 4.1 and s["tol_pct"] == LIVE_TOL
    # the prev leg wins when both legs fail
    both = _state(_row(prev=False, live=False), MON_OPEN)
    assert both["leg"] == "prev"


def test_ticker_input_never_raises_and_cleans_the_ticker():
    assert pdh.ticker_input(None, None, paused=False)["state"] == pdh.UNCHECKED
    assert pdh.ticker_input(5, {"rows": {"5": _row(prev=False)}, "measured_at": MON_OPEN},
                            paused=False)["state"] == pdh.UNCHECKED
    s = pdh.ticker_input(" newt ", _m(_row(prev=False), MON_OPEN), paused=False)
    assert s["state"] == pdh.DISPUTED


# ═══════════════════ 2. R7: flags, never rounded gaps ═════════════════════════════════
def test_r7_the_flag_decides_not_the_rounded_gap():
    # the stored gap prints as exactly the limit, but the flag says it was over
    assert _state(_row(prev=False, prev_gap=PREV_TOL), MON_OPEN)["state"] == pdh.DISPUTED
    # a gap above the limit with an ok flag is an agree (the flag was decided unrounded)
    assert _state(_row(prev=True, prev_gap=0.6), MON_OPEN)["state"] == pdh.AGREE
    assert _state(_row(prev=True, live=False, live_gap=LIVE_TOL), at(2026, 12, 26, 11, 0)
                  )["state"] == pdh.AGREE


# ═══════════════════ 3. entry_result and the texts ════════════════════════════════════
def _hold(leg, g, tol, ticker=TICKER):
    what = "prior close" if leg == "prev" else "live price"
    head = f"{ticker}'s two price sources disagree on its {what}"
    reason = (f"{head} ({g} apart, more than the {tol}% limit)" if g
              else f"{head} (more than the {tol}% limit apart)")
    return {"check": "price_dispute", "gate_id": None, "reason": reason,
            "clears_when": f"{ticker}'s two price sources agree again",
            "gate_value": None, "gate_threshold": None, "same_check": None}


def test_the_hold_texts_are_exact_for_prev_and_live():
    h = pdh.entry_result(DISPUTED_PREV, ticker=TICKER, grow_lane=None)
    assert h == {**_hold("prev", "0.82%", "0.5"), "gate_value": 0.82, "gate_threshold": PREV_TOL}
    h = pdh.entry_result(DISPUTED_LIVE, ticker=TICKER, grow_lane=False)
    assert h == {**_hold("live", "4.10%", "3"), "gate_value": 4.1, "gate_threshold": LIVE_TOL}


def test_a_gap_that_prints_as_the_limit_omits_the_number():
    s = _state(_row(prev=False, prev_gap=0.5004), MON_OPEN)
    h = pdh.entry_result(s, ticker=TICKER, grow_lane=None)
    assert h["reason"] == _hold("prev", None, "0.5")["reason"]
    assert "%" in h["reason"] and "apart," not in h["reason"]
    s = _state(_row(prev=True, live=False, live_gap=3.004), MON_OPEN)
    assert pdh.entry_result(s, ticker=TICKER, grow_lane=None)["reason"] == (
        _hold("live", None, "3")["reason"])


def test_none_lane_and_agree_give_none():
    assert pdh.entry_result(None, ticker=TICKER, grow_lane=None) is None        # not wired
    assert pdh.entry_result(DISPUTED_PREV, ticker=TICKER, grow_lane=True) is None
    assert pdh.entry_result(UNCHECKED, ticker=TICKER, grow_lane=True) is None
    assert pdh.entry_result(AGREE, ticker=TICKER, grow_lane=None) is None
    assert pdh.entry_result(None, ticker=TICKER, grow_lane=False) is None
    # only an explicit True is the lane
    assert pdh.entry_result(DISPUTED_PREV, ticker=TICKER, grow_lane="yes") is not None


@pytest.mark.parametrize("pc", [UNCHECKED, {"state": "unchecked"}, "junk", 5, [], {},
                                {"state": "weird"}])
def test_unchecked_and_malformed_inputs_give_the_exact_note(pc):
    assert pdh.entry_result(pc, ticker=TICKER, grow_lane=None) == _UNCHECKED_NOTE


@pytest.mark.parametrize("pc", [{"state": pdh.DISPUTED},
                                {"state": pdh.DISPUTED, "leg": "other", "gap_pct": 1.0,
                                 "tol_pct": 0.5}])
def test_a_dispute_with_an_unknown_leg_still_holds(pc):
    # fail closed (review r1): the state says the sources disagree, so no size is offered
    h = pdh.entry_result(pc, ticker=TICKER, grow_lane=None)
    assert h["check"] == "price_dispute" and h["gate_threshold"] is None
    assert h["reason"] == f"{TICKER}'s two price sources disagree"
    assert h["clears_when"] == f"{TICKER}'s two price sources agree again"


def test_no_dollar_sign_or_bold_marker_anywhere():
    texts = []
    for pc in (DISPUTED_PREV, DISPUTED_LIVE, UNCHECKED, "junk"):
        r = pdh.entry_result(pc, ticker="$NE*WT", grow_lane=None)
        texts += [str(v) for v in r.values()]
    texts.append(pdh.log_line("NEWT", DISPUTED_PREV))
    for g in (0.82, 4.1, 0.5004, None):
        texts.append(str(pdh.gap_text(g, 0.5)))
    for t in texts:
        assert "$" not in t and "**" not in t, t
    # the ticker is cleaned of markup characters
    assert pdh.entry_result(DISPUTED_PREV, ticker="$NE*WT", grow_lane=None)["reason"].startswith(
        "NEWT's two price sources")


@pytest.mark.parametrize("gap,tol,want", [
    (0.82, 0.5, "0.82%"), (4.1, 3.0, "4.10%"), (0.506, 0.5, "0.51%"),
    (0.5004, 0.5, None), (0.5, 0.5, None), (3.004, 3.0, None), (3.01, 3.0, "3.01%"),
    (None, 0.5, None), (float("nan"), 0.5, None), ("x", 0.5, None), (0.8, None, None),
    (True, 0.5, None),
])
def test_gap_text(gap, tol, want):
    assert pdh.gap_text(gap, tol) == want


def test_log_line():
    assert pdh.log_line(TICKER, DISPUTED_PREV) == (
        f"[xcheck-hold] {TICKER} leg=prev gap=0.82 tol=0.5 measured_at={MON_OPEN.isoformat()}")
    assert pdh.log_line(TICKER, DISPUTED_LIVE) == (
        f"[xcheck-hold] {TICKER} leg=live gap=4.1 tol=3 measured_at={MON_OPEN.isoformat()}")
    assert isinstance(pdh.log_line(None, None), str)          # never raises


def test_split_sets():
    rows = {"AAA": _row(prev=False), "BBB": _row(prev=True, live=False),
            "CCC": _row(prev=True, live=True), "DDD": None, "EEE": _row(live=False)}
    off = at(2026, 12, 26, 11, 0)                              # Saturday: live gaps are quiet
    entries = {t: pdh.ticker_input(t, _m(r, off, ticker=t), paused=False) for t, r in rows.items()}
    sp = pdh.split(entries)
    assert set(sp) == {"bad", "quiet", "unread"}
    assert sp["bad"] == {"AAA": rows["AAA"]}
    assert sp["quiet"] == {"BBB": rows["BBB"], "EEE": rows["EEE"]}
    # EEE (no prior-close leg, off-hours live gap) is UNCHECKED with a row: unread AND quiet
    assert sp["unread"] == ["DDD", "EEE"]
    # in session the same BBB live gap is a dispute: bad, not quiet
    entries = {t: pdh.ticker_input(t, _m(r, MON_OPEN, ticker=t), paused=False)
               for t, r in rows.items()}
    sp = pdh.split(entries)
    assert set(sp["bad"]) == {"AAA", "BBB", "EEE"} and sp["quiet"] == {}
    assert sp["unread"] == ["DDD"]
    assert pdh.split(None) == {"bad": {}, "quiet": {}, "unread": []}
    assert pdh.split({"X": "junk"}) == {"bad": {}, "quiet": {}, "unread": []}


# ═══════════════════ 4. entry_check ═══════════════════════════════════════════════════
_CLEAR_MAP = {"sectors": set(), "reasons": {}}
_NEWS_OK = {"compound": 0.1, "n": 3, "headline": "fine"}


def _check(**kw):
    base = dict(bundle=_bd_bundle(), tone_state=_FLAT, macro_map=_CLEAR_MAP, news=_NEWS_OK,
                ticker=TICKER)
    base.update(kw)
    return ee.entry_check(**base)


def test_the_check_is_last_and_an_abstention():
    assert ee.DEFAULT_CHECKS[-1] is ee.check_price_dispute
    # D1 C2: the own-chart hold sits between the stretch and the dispute (indices shift by one)
    assert ee.DEFAULT_CHECKS[-2] is ee.check_deterioration
    assert ee.DEFAULT_CHECKS[-3] is ee.check_stretch
    assert ee.DEFAULT_CHECKS[-4] is ee.check_trend
    assert "price_dispute" in ee._ABSTENTION_CHECKS


def test_check_price_dispute_is_entry_result_of_the_ctx():
    assert ee.check_price_dispute({}) is None
    assert ee.check_price_dispute({"price_check": None, "ticker": TICKER}) is None
    ctx = {"price_check": DISPUTED_PREV, "ticker": TICKER, "grow_lane": None}
    assert ee.check_price_dispute(ctx) == pdh.entry_result(DISPUTED_PREV, ticker=TICKER,
                                                           grow_lane=None)
    assert ee.check_price_dispute({**ctx, "grow_lane": True}) is None


def test_not_wired_equals_head_on_the_existing_fixtures():
    head = _check(checks=ee.DEFAULT_CHECKS[:-1])
    assert _check() == head
    assert _check(price_check=None) == head
    assert _check(price_check=AGREE) == head
    # a stretch-wired run too
    kw = dict(bundle={"current_price": 103.0, "df": calm_df()}, as_of=AS_OF)
    assert _check(**kw) == _check(checks=ee.DEFAULT_CHECKS[:-1], **kw)


def test_dispute_only_binds():
    r = _check(price_check=DISPUTED_PREV)
    assert r["eligible"] is False
    assert [h["check"] for h in r["holds"]] == ["price_dispute"]
    assert r["binding"]["check"] == "price_dispute"
    assert r["unchecked"] == []


def test_unchecked_is_a_note_not_a_hold():
    r = _check(price_check=UNCHECKED)
    assert r["eligible"] is True and r["holds"] == []
    assert r["unchecked"] == [{"check": "price_xcheck", "why": _UNCHECKED_NOTE["why"]}]


def test_a_policy_hold_binds_before_the_dispute():
    r = _check(trend_state=HOLD_S, price_check=DISPUTED_PREV)
    assert r["binding"]["check"] == "trend"
    assert [h["check"] for h in r["holds"]] == ["trend", "price_dispute"]
    # a bear tone too (G-29)
    bear = {**_FLAT, "tone": "bear", "sp500_pct": -2.0}
    r = _check(tone_state=bear, price_check=DISPUTED_PREV)
    assert r["binding"]["check"] == "tone"


def test_the_lane_is_exempt_through_entry_check():
    r = _check(price_check=DISPUTED_PREV, grow_lane=True)
    assert r["eligible"] is True and r["unchecked"] == []
    assert _check(price_check=DISPUTED_PREV, grow_lane=False)["eligible"] is False
    assert _check(price_check=DISPUTED_PREV, grow_lane=None)["eligible"] is False


def test_the_wiring_signatures_default_to_not_wired():
    for fn in (ee.entry_check, ee.watchlist_ticker_ctx, ee.analysis_entry_decision,
               bd.decide, watchlist_card.build_card):
        p = inspect.signature(fn).parameters["price_check"]
        assert p.default is None and p.kind is inspect.Parameter.KEYWORD_ONLY
    rc = ee.watchlist_run_ctx(_FLAT, [], AS_OF, at(2026, 12, 23, 10, 0))
    assert ee.watchlist_ticker_ctx(rc, sector="Technology", classified=True,
                                   news_items=[])["price_check"] is None
    assert ee.watchlist_ticker_ctx(rc, sector="Technology", classified=True, news_items=[],
                                   price_check=DISPUTED_PREV)["price_check"] is DISPUTED_PREV


# ═══════════════════ 5. buy_decision.decide ═══════════════════════════════════════════
def _decide(price_check=None, bundle=None, book=None, run=None, ticker=TICKER):
    return bd.decide(ticker=ticker, bundle=_bd_bundle() if bundle is None else bundle,
                     sctx=_sctx(), news_items=[{"title": "Fine quarter", "compound": 0.3}],
                     book=_book() if book is None else book,
                     run=_run_for(bundle) if run is None else run,
                     today=BD_TODAY, now_et=BD_NOW, epoch=7, price_check=price_check)


def test_decide_not_wired_is_the_head_decision():
    assert _decide() == _decide(price_check=None) == _decide(price_check=AGREE)
    d = _decide()
    assert d["offer_size"] is True and d["hold"] is None and d["unchecked"] == []


def test_a_disputed_not_held_buy_is_held_with_no_size():
    d = _decide(price_check=DISPUTED_PREV)
    assert d["offer_size"] is False
    assert d["hold"]["check"] == "price_dispute"
    assert d["reason_if_no_size"] == d["hold"]["reason"]
    # XcheckGrowTodaySize C3a: this surface's own DISPUTED read puts the name out of Grow's lane
    assert d["grow_lane"] is False
    # the new output key set is unchanged
    assert set(d) == set(_decide())


def test_research_and_the_analysis_line_state_the_same_hold():
    d = _decide(price_check=DISPUTED_PREV)
    v = _rv(d)
    reason = d["hold"]["reason"]
    assert v["badge"] == "Not an entry today" and v["tone"] == "amber"
    assert v["title"] == f"Not an entry today — held: {reason}"
    line = avl.decision_line(d, view=v, held_sell={}, breach_caption="")
    assert line["text"] == v["title"] and line["tone"] == "amber"
    assert line["body"] == v["body"]


def test_unchecked_is_buy_today_with_the_not_checked_note():
    d = _decide(price_check=UNCHECKED)
    assert d["offer_size"] is True and d["hold"] is None
    v = _rv(d)
    assert v["badge"] == "Buy today"
    assert v["body"].endswith(f"Not checked: {TICKER}'s price couldn't be checked against "
                              "a second source.")


def test_a_held_name_is_unchanged_by_the_check():
    held_book = _book(held_set={TICKER})
    # a held name never runs the entry check: its add stays Grow Today's call
    assert (_decide(price_check=DISPUTED_PREV, book=held_book)
            == _decide(price_check=None, book=held_book))


def test_a_lane_name_is_unchanged_unless_this_surface_reads_it_disputed():
    # C3b-1 (owner OQ2): only Grow Today's own email sources put a name in its lane
    lane_book = _book(allocs={TICKER: {"released_at": None, "source": "scan:morning"}})   # an unreleased emailed pick
    for pc in (None, AGREE, UNCHECKED):
        d = _decide(price_check=pc, book=lane_book)
        assert d["grow_lane"] is True
        assert not [h for h in d["holds"] if h.get("check") == "price_dispute"]
        assert d["unchecked"] == []                                 # no note for a lane name
    # XcheckGrowTodaySize C3a: a DISPUTED read on this surface is Grow's own hold of the name
    # today, so the emailed pick is out of the lane and the check applies
    d = _decide(price_check=DISPUTED_PREV, book=lane_book)
    assert d["grow_lane"] is False and d["offer_size"] is False
    assert d["hold"]["check"] == "price_dispute"
    # the lane could not be read: the check applies
    unknown = _decide(price_check=DISPUTED_PREV)
    assert unknown["grow_lane"] is False
    assert unknown["hold"]["check"] == "price_dispute"
    assert _decide(price_check=UNCHECKED)["grow_lane"] is None
    # read for today and the name is in neither source: the check applies
    not_lane = _decide(price_check=DISPUTED_PREV, book=_book(allocs={}))
    assert not_lane["hold"]["check"] == "price_dispute"


def test_an_etf_bundle_takes_the_same_leg():
    d = _decide(price_check=DISPUTED_PREV, bundle=_bd_etf_bundle())
    assert d["offer_size"] is False and d["hold"]["check"] == "price_dispute"
    ok = _decide(price_check=AGREE, bundle=_bd_etf_bundle())
    assert ok["offer_size"] is True


def test_a_non_buy_label_is_untouched():
    d = _decide(price_check=DISPUTED_PREV, bundle=_bd_bundle(label="Hold"))
    assert d["offer_size"] is False and d["hold"] is None


# ═══════════════════ 6. analysis_hold_banner / label ══════════════════════════════════
_VERDICT_STANDS = "The verdict stands on its own numbers; no size is offered today."


def test_a_binding_dispute_banner_drops_the_verdict_stands_sentence():
    d = _decide(price_check=DISPUTED_PREV)
    b = ee.analysis_hold_banner(d, tone_state=_FLAT)
    assert b["body"].startswith("No size is offered today.")
    assert "verdict stands" not in b["body"]
    assert b["title"].startswith("Not an entry today — held: ")
    assert f"Clears when: {TICKER}'s two price sources agree again." in b["body"]
    assert "Also:" not in b["body"]
    # a dispute carries same_check None -> no same-check sentence for it
    assert "apply the same check" not in b["body"] and "applies the same check" not in b["body"]


def test_trend_plus_dispute_under_also_has_no_verdict_stands_text():
    d = _decide(price_check=DISPUTED_PREV, run=_run(trend=HOLD_S))
    assert d["hold"]["check"] == "trend"
    b = ee.analysis_hold_banner(d, tone_state=_FLAT, trend_state=HOLD_S)
    assert b["body"].startswith("No size is offered today.")
    assert "verdict stands" not in b["body"]
    assert "Also: " in b["body"] and "two price sources disagree" in b["body"]
    assert "📋 Watchlist and 🏠 Grow Today apply the same check." in b["body"]


def test_no_dispute_banner_text_is_unchanged():
    d = _decide(run=_run(trend=HOLD_S))
    b = ee.analysis_hold_banner(d, tone_state=_FLAT, trend_state=HOLD_S)
    assert b["body"].startswith(_VERDICT_STANDS)
    # an unchecked note is not a dispute
    d = _decide(price_check=UNCHECKED, run=_run(trend=HOLD_S))
    assert ee.analysis_hold_banner(d, tone_state=_FLAT, trend_state=HOLD_S)["body"].startswith(
        _VERDICT_STANDS)


def test_the_shares_label_and_the_held_label():
    d = _decide(price_check=DISPUTED_PREV)
    assert ee.analysis_shares_label(d) == "— (on hold: price sources disagree)"
    assert ee.HELD_KIND_LABELS["price_dispute"] == "price sources disagree"
    assert ee.held_label({"hold_kind": "price_dispute"}) == "Held: price sources disagree"


# ═══════════════════ 7. the Watchlist ═════════════════════════════════════════════════
def _wl_card(pc, **ctx_over):
    return _stretch_card(price=100.0, ctx=_stretch_entry_ctx(price_check=pc, **ctx_over))


_SIZING_KEYS = {"ps", "shares", "size", "position_size", "dollars", "alloc", "allocation",
                "suggested_shares", "budget", "rec_budget_state"}


def test_an_enter_now_card_with_a_dispute_is_entry_held_with_the_new_title():
    assert _wl_card(None)["action"] == "ENTER_NOW"
    assert _wl_card(AGREE)["action"] == "ENTER_NOW"
    c = _wl_card(DISPUTED_PREV)
    assert c["action"] == "ENTRY_HELD" and c["hold_kind"] == "price_dispute"
    assert not (_SIZING_KEYS & set(c))
    assert c["title"] == "XYZ — Price Unconfirmed, Held Today"
    assert c["detail"].startswith("XYZ's two price sources disagree, so the setup can't be "
                                  "confirmed today. A shared new-entry check holds it today: ")
    assert c["detail"].endswith(f"It clears when: {c['clears_when']}.")
    assert c["suppression_kind"] is None
    assert ee.held_label(c) == "Held: price sources disagree"
    # the unchecked note rides on an ENTER_NOW card, which stays ENTER_NOW
    u = _wl_card(UNCHECKED)
    assert u["action"] == "ENTER_NOW"
    assert u["entry_unchecked"] == [{"check": "price_xcheck",
                                     "why": "XYZ's price couldn't be checked against a "
                                            "second source"}]


def test_the_ledger_kind_is_unchanged_by_a_dispute():
    for kind, checks, want in (
            ("trend", ("trend", "price_dispute"), "entry_trend"),
            ("trend", ("trend", "stretch", "price_dispute"), "entry_trend"),
            ("stretch", ("stretch", "price_dispute"), "entry_stretch"),
            ("price_dispute", ("price_dispute",), None),
            ("tone", ("tone", "price_dispute"), "entry_tone"),
            ("trend", ("trend", "news", "price_dispute"), None),
            ("stretch", ("stretch", "earnings_unknown", "price_dispute"), None)):
        assert wa._hold_suppression_kind(kind, [{"check": c} for c in checks]) == want


def test_suppression_kind_and_ledger_rows_are_identical_with_and_without_the_dispute():
    with_t = _wl_card(DISPUTED_PREV, trend_state=HOLD_S)
    without_t = _wl_card(None, trend_state=HOLD_S)
    assert with_t["suppression_kind"] == without_t["suppression_kind"] == "entry_trend"
    assert with_t["hold_kind"] == "trend"
    assert {h["check"] for h in with_t["holds"]} == {"trend", "price_dispute"}
    # stretch + dispute (price 108 is past the limit on the calm frame)
    s_with = _stretch_card(price=108.0, ctx=_stretch_entry_ctx(price_check=DISPUTED_PREV))
    s_without = _stretch_card(price=108.0)
    assert s_with["suppression_kind"] == s_without["suppression_kind"] == "entry_stretch"
    for a, b in ((with_t, without_t), (s_with, s_without)):
        ra = gate_ledger.build_watchlist_suppression_rows([a], rec_date=AS_OF, source="cron")
        rb = gate_ledger.build_watchlist_suppression_rows([b], rec_date=AS_OF, source="cron")
        assert ra == rb and len(ra) == 1
    # a dispute alone is not a ledger row
    assert gate_ledger.build_watchlist_suppression_rows(
        [_wl_card(DISPUTED_PREV)], rec_date=AS_OF, source="cron") == []


def test_build_card_forwards_price_check():
    c = _wc_new(WC_CASES["enter_now"])
    assert c["action"] == "ENTER_NOW"
    h = _wc_new(WC_CASES["enter_now"], price_check=DISPUTED_PREV)
    assert h["action"] == "ENTRY_HELD" and h["hold_kind"] == "price_dispute"
    # a lane name is exempt, exactly as everywhere else
    lane = _wc_new({**WC_CASES["enter_now"], "grow_lane": True}, price_check=DISPUTED_PREV)
    assert lane["action"] == "ENTER_NOW"


# ═══════════════════ 8. xcheck_analysis_text ══════════════════════════════════════════
_BAD = {"ANT": _row(prev=False), "BBB": _row(prev=True, live=False)}
_STANDS_ALL = ("This page's calls for ANT and BBB stand as shown. "
               "This note clears when the sources agree.")


def test_xcheck_analysis_text_default_is_byte_identical():
    assert uvr.xcheck_analysis_text(_BAD) == _STANDS_ALL
    assert uvr.xcheck_analysis_text(_BAD, held_back=()) == _STANDS_ALL
    assert uvr.xcheck_analysis_text(_BAD, held_back=None) == _STANDS_ALL
    assert uvr.xcheck_analysis_text(_BAD, held_back=set()) == _STANDS_ALL
    assert uvr.xcheck_analysis_text({}) is None
    # a held-back name that is not on the banner changes nothing
    assert uvr.xcheck_analysis_text(_BAD, held_back={"ZZZ"}) == _STANDS_ALL


def test_xcheck_analysis_text_with_held_back_names():
    assert uvr.xcheck_analysis_text(_BAD, held_back={"ANT"}) == (
        "No size is offered for ANT while the two sources disagree. "
        "This page's calls for BBB stand as shown. This note clears when the sources agree.")
    assert uvr.xcheck_analysis_text(_BAD, held_back={"BBB", "ANT"}) == (
        "No size is offered for ANT and BBB while the two sources disagree. "
        "This note clears when the sources agree.")
    assert uvr.xcheck_analysis_text({"ANT": _row(prev=False)}, held_back=["ant"]) == (
        "No size is offered for ANT while the two sources disagree. "
        "This note clears when the sources agree.")
    for t in (uvr.xcheck_analysis_text(_BAD, held_back={"ANT"}),):
        assert "$" not in t and "**" not in t


# ═══════════════════ 9. the pins moved by the new last check ══════════════════════════
def test_the_default_checks_order_is_pinned_here_too():
    assert tuple(f.__name__ for f in ee.DEFAULT_CHECKS) == (
        "check_stale", "check_fund_bar", "check_tone", "check_fund_up_day", "check_macro",
        "check_news", "check_earnings", "check_journal", "check_trend", "check_stretch",
        "check_deterioration", "check_price_dispute")


# ═══════════════════ 10. AST: not wired outside the three pages ═══════════════════════
def _calls_with_kw(path, kw):
    tree = shared_tree(path)
    return [c for c in ast.walk(tree) if isinstance(c, ast.Call)
            and any(k.arg == kw for k in c.keywords)]


@pytest.mark.parametrize("rel", ["cron_runner.py"])
def test_the_cron_runner_does_not_pass_price_check(rel):
    # XcheckGrowTodaySize C1 wired `daily_briefing` (Grow Today, behind its `price_check_for`
    # reader: tests/test_grow_price_hold.py pins it) and C2 wired the cron's ENGINE (below);
    # `cron_runner.py` only logs and passes the reader along. The redeploy headlines (C3a) pass a
    # `price_check=` state, never the reader (test_redeploy_passes_price_check_never_the_reader)
    path = ROOT / rel
    assert _calls_with_kw(path, "price_check") == []
    src = path.read_text(encoding="utf-8")
    assert "check_price_dispute" not in src and "price_dispute_hold" not in src


def test_the_cron_engine_passes_the_price_check_to_grow_today_and_the_watchlist_card():
    # XcheckGrowTodaySize C2 inverts F-385's "the cron is unwired": the engine hands one reader to
    # `build_daily_briefing` (`price_check_for=`) and the price state to the ONE shared card
    # builder call (`price_check=`); tests/test_cron_price_hold.py pins the behaviour
    path = ROOT / "stock_analyzer" / "headless_alert_engine.py"
    calls = [c for c in _calls_with_kw(path, "price_check_for")
             if getattr(c.func, "id", getattr(c.func, "attr", None)) == "build_daily_briefing"]
    assert len(calls) == 1
    cards = [c for c in _calls_with_kw(path, "price_check")
             if ast.unparse(c.func) == "watchlist_card.build_card"]
    assert len(cards) == 1


@pytest.mark.parametrize("rel", ["stock_analyzer/redeploy_buy_check.py"])
def test_explicit_checks_tuples_include_the_dispute(rel):
    # XcheckGrowTodaySize C3a inverts F-385's pin: the redeploy headline's explicit `checks=` tuple
    # now ends with the dispute check, and the state is handed to `entry_check` as `price_check=`
    tree = shared_tree(ROOT / "stock_analyzer" / pathlib.Path(rel).name)
    calls = [c for c in ast.walk(tree) if isinstance(c, ast.Call)
             and getattr(c.func, "attr", None) == "entry_check"]
    tuples = [k.value for c in calls for k in c.keywords if k.arg == "checks"]
    assert tuples, "expected an explicit checks= tuple"
    for t in tuples:
        names = [n.attr for n in ast.walk(t) if isinstance(n, ast.Attribute)]
        assert names[-1] == "check_price_dispute"          # last, as in DEFAULT_CHECKS
    assert all("price_check" in {k.arg for k in c.keywords} for c in calls)


def test_the_module_is_a_pure_gate_file():
    tree = shared_tree(ROOT / "stock_analyzer" / "price_dispute_hold.py")
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            mods.add(n.module or "")
            mods |= {f"{n.module}.{a.name}" for a in n.names}
    assert not any(m.split(".")[0] in ("streamlit", "requests", "yfinance", "supabase")
                   for m in mods)
    src = (ROOT / "stock_analyzer" / "price_dispute_hold.py").read_text(encoding="utf-8")
    assert "datetime.now" not in src and "utcnow" not in src and "today(" not in src


def test_the_module_is_a_gate_file():
    import sys
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    try:
        import pre_tool_checks as p
    finally:
        sys.path.pop(0)
    assert "stock_analyzer/price_dispute_hold.py" in {s.replace("\\", "/") for s in p._GATE_FILES}

"""A6 C9a-2 (lead, failing first; spec c:/tmp/a6_handoff/a6_c9_spec.md "C9a REVISED SPEC", owner U2 2026-12-24
"fix now"): after a trade or a sector edit, Home republishes `_new_position_budget_cache` at the NEW epoch from
the PRE-trade Brief, so its Grow Today list must not count as Grow Today's lane (which skips the price-stretch
hold G-40 and the entry R:R leg) until Home rebuilds.

`entry_rr_hold.lane_budget(budget, memo, today, epoch)` hands `in_lane` the budget only when Home's memo is
today's AND its epoch is the current one; otherwise None, so `in_lane`'s Grow leg reads unknown and the legs
apply (fail closed). The emailed-allocation leg is untouched. The cron keeps its own lane read."""
import datetime
import pathlib

import pytest

from stock_analyzer import buy_decision as bd
from stock_analyzer import budget_view
from stock_analyzer import entry_rr_hold as erh
from tests.test_entry_timing_c2 import _bd_bundle_for, _data
from tests.test_buy_decision import (
    EPOCH, NOW, TICKER, TODAY, _book, _memo, _run, _sctx,
)
from tests.test_trend_hold_a1 import HOLD_S

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = _ROOT / "app.py"
_BD = _ROOT / "stock_analyzer" / "buy_decision.py"
_HAE = _ROOT / "stock_analyzer" / "headless_alert_engine.py"


def _budget(tickers=("AAA",), day=TODAY):
    return {"day": day.isoformat(), "grow_tickers": list(tickers), "per_ticker": {}}


def _m(epoch=EPOCH, day=TODAY):
    return {"date": day.isoformat(), "epoch": epoch}


# ── (1) accepted ─────────────────────────────────────────────────────────────

def test_lane_budget_returns_the_same_budget_on_a_current_memo():
    b = _budget()
    assert erh.lane_budget(b, _m(), TODAY, EPOCH) is b


def test_lane_budget_passes_a_none_budget_through_as_none():
    assert erh.lane_budget(None, _m(), TODAY, EPOCH) is None


# ── (2) rejected ─────────────────────────────────────────────────────────────

class _Boom(dict):
    def get(self, *a, **k):
        raise RuntimeError("x")

    def __getitem__(self, k):
        raise RuntimeError("x")


@pytest.mark.parametrize("memo,epoch", [
    (_m(epoch=EPOCH - 1), EPOCH),                   # memo behind (a trade since Home built)
    (_m(epoch=EPOCH + 1), EPOCH),                   # memo ahead
    ({"date": TODAY.isoformat(), "epoch": True}, 1),
    (_m(epoch=1), True),
    (_m(epoch=str(EPOCH)), EPOCH),
    (_m(epoch=None), EPOCH),
    (_m(day=TODAY - datetime.timedelta(days=1)), EPOCH),
    (None, EPOCH),
    ("memo", EPOCH),
    ({}, EPOCH),
    ({"date": TODAY.isoformat()}, EPOCH),
    ({"epoch": EPOCH}, EPOCH),
    (_Boom(), EPOCH),
])
def test_lane_budget_rejects_anything_but_a_current_memo(memo, epoch):
    assert erh.lane_budget(_budget(), memo, TODAY, epoch) is None


# ── (3) time-context matrix ──────────────────────────────────────────────────

def test_friday_memo_on_a_saturday_visit_is_rejected():
    fri, sat = datetime.date(2026, 12, 18), datetime.date(2026, 12, 19)
    assert erh.lane_budget(_budget(day=fri), _m(day=fri), sat, EPOCH) is None


def test_memo_built_before_midnight_read_after_is_rejected():
    assert erh.lane_budget(_budget(), _m(day=TODAY), TODAY + datetime.timedelta(days=1), EPOCH) is None


def test_datetime_today_fails_closed_like_grow_list_known():
    dt = datetime.datetime(2026, 12, 21, 10, 0)
    assert budget_view.grow_list_known(_budget(), dt) is False
    assert erh.lane_budget(_budget(), _m(), dt, EPOCH) is None


def test_backdated_trade_still_bumps_the_epoch_so_it_is_rejected():
    # the trade's date doesn't matter: logging it bumps the coordination epoch
    assert erh.lane_budget(_budget(), _m(epoch=EPOCH), TODAY, EPOCH + 1) is None


# ── (4) invariant: a pre-trade Grow list never clears a name ─────────────────

def _lane(memo_epoch, epoch, allocs, tickers=("AAA",)):
    return erh.in_lane("AAA", erh.lane_budget(_budget(tickers), _m(epoch=memo_epoch), TODAY, epoch),
                       allocs, TODAY)


def test_stale_memo_with_read_allocs_is_not_in_lane():
    # the Grow list is unknown on a stale memo, so in_lane reads None (its contract: False needs both
    # sources read); the caller applies the stretch and R:R legs on None and False alike
    assert _lane(5, 6, {}) is None


def test_stale_memo_with_unread_allocs_is_unknown():
    assert _lane(5, 6, None) is None


def test_unreleased_allocation_keeps_the_lane_on_a_stale_memo():
    # re-pinned (C3b-1, OQ2): only an allocation from Grow Today's own emails keeps the lane
    for src in ("scan:morning", "intraday"):
        assert _lane(5, 6, {"AAA": {"shares": 3, "released_at": None, "source": src}}) is True


def test_an_emailed_watchlist_or_sourceless_allocation_does_not_keep_the_lane_on_a_stale_memo():
    # a stale memo leaves Grow's list unknown; a scan:watchlist row reads like no row (None, so
    # the stretch and R:R legs apply), and a row whose source can't be read fails closed (None)
    assert _lane(5, 6, {"AAA": {"shares": 3, "released_at": None, "source": "scan:watchlist"}}) is None
    assert _lane(5, 6, {"AAA": {"shares": 3, "released_at": None}}) is None
    assert _lane(5, 6, {"AAA": {"shares": 3, "released_at": None, "source": ""}}) is None
    # on a current memo that holds the name, the Grow list still decides
    assert _lane(6, 6, {"AAA": {"shares": 3, "source": "scan:watchlist"}}) is True


def test_released_allocation_does_not_keep_the_lane():
    assert _lane(5, 6, {"AAA": {"shares": 3, "released_at": "2026-12-21T10:00"}}) is None


def test_current_memo_after_home_rebuilds_is_in_lane():
    assert _lane(6, 6, {}) is True


def test_release_republish_at_the_same_epoch_stays_in_lane():
    assert _lane(EPOCH, EPOCH, {}) is True


# ── (5) buy_decision.decide reads the lane through lane_budget ───────────────

def _decide(memo_epoch, *, trend=None):
    run = _run() if trend is None else _run(trend=trend)
    run["run_ctx"] = {**run["run_ctx"], "as_of": TODAY}
    book = _book(budget=_budget([TICKER]), allocs={}, memo=_memo(epoch=memo_epoch))
    return bd.decide(ticker=TICKER, bundle=_bd_bundle_for(_data(108.0)), sctx=_sctx(),
                     news_items=[{"title": "Fine quarter", "compound": 0.3}], book=book, run=run,
                     today=TODAY, now_et=NOW, epoch=EPOCH)


def test_stretched_grow_name_on_a_stale_memo_is_stretch_held():
    dec = _decide(EPOCH - 1)
    assert dec.get("rr_in_lane") is not True
    assert (dec.get("hold") or {}).get("check") == "stretch"
    assert not dec.get("offer_size")


def test_stretched_grow_name_on_a_current_memo_is_in_lane():
    dec = _decide(EPOCH)
    assert dec.get("rr_in_lane") is True
    assert (dec.get("hold") or {}).get("check") != "stretch"


# ── (6) trend first: no visible change while the trend hold binds ────────────

@pytest.mark.parametrize("memo_epoch", [EPOCH - 1, EPOCH])
def test_trend_hold_binds_whatever_the_memo(memo_epoch):
    dec = _decide(memo_epoch, trend=HOLD_S)
    assert (dec.get("hold") or {}).get("check") == "trend"
    assert not dec.get("offer_size")


# ── (7) wiring (AST / source) ────────────────────────────────────────────────

def _calls(src, name):
    out, i = [], 0
    while True:
        i = src.find(name, i)
        if i < 0:
            return out
        depth, j = 0, i + len(name) - 1
        while j < len(src):
            if src[j] == "(":
                depth += 1
            elif src[j] == ")":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        out.append((i, src[i:j + 1]))
        i = j


def test_app_feeds_both_lane_reads_through_lane_budget():
    src = _APP.read_text(encoding="utf-8")
    calls = _calls(src, "entry_rr_hold.lane_budget(")
    # the redeploy buy check and the Watchlist page only: Home's Watchlist lane builder (C3b-4) never
    # reads the Grow list (every lane candidate is outside this run's Grow lists), so it has no call
    assert len(calls) == 2
    for _, c in calls:
        assert "_coord_epoch()" in c and "_new_position_budget_cache" in c
    rbc = src.index("def _redeploy_buy_check(")
    rbc_end = src.index("\ndef ", rbc + 1)
    assert sum(1 for i, _ in calls if rbc < i < rbc_end) == 1
    assert '"_home_synth_cache"' in [c for i, c in calls if rbc < i < rbc_end][0]
    # C4c-0: the Watchlist page's read moved into `_watchlist_card_inputs` (the one reader of the page's
    # inputs); its two `in_lane` reads moved into `watchlist_card.build_checked`
    assert "_lane_budget = entry_rr_hold.lane_budget(" in src
    inp = src.index("def _watchlist_card_inputs(")
    inp_end = src.index("\ndef ", inp + 1)
    wl = [c for i, c in calls if inp < i < inp_end][0]
    assert "_syn" in wl
    lane = src.index("def _home_lane_inputs(")
    lane_end = src.index("\ndef ", lane + 1)
    assert not any(lane < i < lane_end for i, _ in calls)
    # only the redeploy buy check reads `in_lane` in app.py now: the lane builder and the page go
    # through `_watchlist_card_for`, whose `build_checked` makes the (pure) per-name reads
    assert src.count("entry_rr_hold.in_lane(") == 1


def test_buy_decision_reads_the_lane_through_lane_budget():
    src = _BD.read_text(encoding="utf-8")
    calls = _calls(src, "entry_rr_hold.lane_budget(")
    assert len(calls) == 1
    i, c = calls[0]
    assert 'book.get("budget")' in c and 'book.get("memo")' in c and "epoch" in c
    assert i < src.index("entry_rr_hold.in_lane(")
    lane = _calls(src, "entry_rr_hold.in_lane(")
    # XcheckGrowTodaySize C3a: the second read is `_lane_plain` (the lane with no price_held), used only
    # to tell a name the own DISPUTED read took out of the lane
    assert len(lane) == 2
    assert all("_lane_budget" in c and 'book.get("allocs")' in c for _, c in lane)


def test_cron_keeps_its_own_lane_read():
    assert "lane_budget" not in _HAE.read_text(encoding="utf-8")

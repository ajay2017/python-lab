"""BuyWindowSplit Part 1b -- "Not buying today" (owner release).

Covers db.release_budget_allocation + the loader's released_at, and the pure
consumers that honour it (daily_budget.allocate / apply_to_sizing,
budget_room, wording sites). Cron + app wiring tests live in
tests/test_budget_release_wiring.py.
"""
import copy
import datetime as dt

import pandas as pd
import pytest

from stock_analyzer import daily_budget, db
from stock_analyzer.market_time import ET

pytestmark = pytest.mark.fast

MONDAY = "2026-12-07"       # a trading day
SATURDAY = "2026-12-05"
HOLIDAY = "2026-12-25"      # Christmas, Friday


# ── fake client ──────────────────────────────────────────────────────────────

class _Res:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, c):
        self._c = c

    def update(self, payload):
        self._c.updates.append(payload)
        self._c.pending = "update"
        return self

    def select(self, cols):
        self._c.pending = "select"
        return self

    def eq(self, *a):
        self._c.eqs.append(a)
        return self

    def is_(self, *a):
        self._c.iss.append(a)
        return self

    def order(self, *a, **k):
        return self

    def limit(self, *a):
        return self

    def insert(self, *a, **k):  # pragma: no cover -- must never be used
        self._c.inserts.append(a)
        return self

    def upsert(self, *a, **k):  # pragma: no cover -- must never be used
        self._c.inserts.append(a)
        return self

    def execute(self):
        if self._c.raise_exc is not None:
            raise self._c.raise_exc
        if self._c.pending == "select":
            return _Res(self._c.rows)
        return _Res(self._c.update_result)


class _Client:
    def __init__(self, rows=None, raise_exc=None, update_result=None):
        self.rows = rows
        self.raise_exc = raise_exc
        self.update_result = [{"ticker": "CVX"}] if update_result is None else update_result
        self.updates, self.eqs, self.iss, self.inserts, self.tables = [], [], [], [], []
        self.pending = None

    def table(self, name):
        self.tables.append(name)
        return _Query(self)


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    yield
    db._CLIENT = None


def _install(c):
    db._CLIENT = c
    return c


def _et(y, m, d, hh, mm):
    return ET.localize(dt.datetime(y, m, d, hh, mm))


NOW = _et(2026, 12, 7, 10, 12)   # Monday 10:12 ET


# ── db.release_budget_allocation ─────────────────────────────────────────────

def test_release_marks_the_row_filtered_on_day_ticker_and_not_yet_released():
    c = _install(_Client())
    out = db.release_budget_allocation(MONDAY, " cvx ", NOW)
    assert out == {"ok": True, "updated": 1, "error": None}
    assert c.tables == ["new_position_budget_allocations"]
    assert c.updates == [{"released_at": "2026-12-07T15:12:00+00:00"}]
    assert ("budget_date", MONDAY) in c.eqs and ("ticker", "CVX") in c.eqs
    assert c.iss == [("released_at", "null")]
    assert c.inserts == []   # an UPDATE only: never creates a row


def test_release_readonly_makes_no_db_call(monkeypatch):
    monkeypatch.setattr(db, "is_readonly", lambda: True)
    c = _install(_Client())
    out = db.release_budget_allocation(MONDAY, "CVX", NOW)
    assert out == {"ok": False, "updated": 0, "error": "read-only"}
    assert c.tables == []


def test_release_without_a_database(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: False)
    out = db.release_budget_allocation(MONDAY, "CVX", NOW)
    assert out["ok"] is False and out["error"] == "no database"


def test_release_another_day_is_refused():
    c = _install(_Client())
    out = db.release_budget_allocation("2026-12-04", "CVX", NOW)   # yesterday
    assert out["ok"] is False and out["error"] == "only today's sizes can be released"
    out = db.release_budget_allocation("2026-12-08", "CVX", NOW)   # tomorrow
    assert out["ok"] is False and out["error"] == "only today's sizes can be released"
    assert c.updates == []


def test_release_unparseable_day_is_refused():
    c = _install(_Client())
    assert db.release_budget_allocation("not a date", "CVX", NOW)["ok"] is False
    assert db.release_budget_allocation(None, "CVX", NOW)["ok"] is False
    assert c.updates == []


def test_release_on_a_weekend_is_refused():
    c = _install(_Client())
    now = _et(2026, 12, 5, 10, 0)   # Saturday
    out = db.release_budget_allocation(SATURDAY, "CVX", now)
    assert out["ok"] is False and out["error"] == "not a trading day"
    assert c.updates == []


def test_release_on_a_holiday_is_refused():
    c = _install(_Client())
    now = _et(2026, 12, 25, 10, 0)
    out = db.release_budget_allocation(HOLIDAY, "CVX", now)
    assert out["ok"] is False and out["error"] == "not a trading day"
    assert c.updates == []


def test_release_naive_clock_is_refused():
    c = _install(_Client())
    out = db.release_budget_allocation(MONDAY, "CVX", dt.datetime(2026, 12, 7, 10, 12))
    assert out["ok"] is False and out["error"] == "clock has no time zone"
    assert c.updates == []


def test_release_day_is_the_et_day_not_the_utc_day():
    """2026-12-08T01:30Z is Mon 12-07 in ET: the 12-07 row may be released and 12-08 may not."""
    now = dt.datetime(2026, 12, 8, 1, 30, tzinfo=dt.timezone.utc)
    c = _install(_Client())
    assert db.release_budget_allocation("2026-12-07", "CVX", now)["ok"] is True
    c2 = _install(_Client())
    out = db.release_budget_allocation("2026-12-08", "CVX", now)
    assert out["ok"] is False and out["error"] == "only today's sizes can be released"
    assert c2.updates == []
    assert c.updates and c.updates[0] == {"released_at": "2026-12-08T01:30:00+00:00"}


def test_release_after_hours_on_a_trading_day_is_allowed():
    c = _install(_Client())
    out = db.release_budget_allocation(MONDAY, "CVX", _et(2026, 12, 7, 16, 30))
    assert out["ok"] is True and c.updates


def test_release_with_no_ticker_is_refused():
    c = _install(_Client())
    for tk in ("", "   ", None):
        out = db.release_budget_allocation(MONDAY, tk, NOW)
        assert out["ok"] is False and out["error"] == "no ticker"
    assert c.updates == []


def test_release_updating_zero_rows_is_still_ok():
    _install(_Client(update_result=[]))
    out = db.release_budget_allocation(MONDAY, "CVX", NOW)
    assert out == {"ok": True, "updated": 0, "error": None}


def test_release_unknown_row_count_is_none_not_zero():
    _install(_Client(update_result=None))
    c = db._CLIENT
    c.update_result = "weird"
    out = db.release_budget_allocation(MONDAY, "CVX", NOW)
    assert out["ok"] is True and out["updated"] is None


def test_release_never_raises_when_the_client_does():
    _install(_Client(raise_exc=RuntimeError("boom " * 80)))
    out = db.release_budget_allocation(MONDAY, "CVX", NOW)
    assert out["ok"] is False and out["updated"] is None
    assert out["error"].startswith("raised: boom") and len(out["error"]) <= 160


# ── db.load_budget_allocations_or_none: released_at ──────────────────────────

def test_loader_carries_released_at_stripped():
    _install(_Client(rows=[
        {"ticker": "cvx", "shares": 6, "dollars": 900,
         "released_at": " 2026-12-07T15:12:00+00:00 "},
        {"ticker": "WCC", "shares": 3, "dollars": 300, "released_at": None}]))
    out = db.load_budget_allocations_or_none(MONDAY)
    assert out["CVX"]["released_at"] == "2026-12-07T15:12:00+00:00"
    assert out["WCC"]["released_at"] is None


@pytest.mark.parametrize("blank", [None, "", "   "])
def test_loader_blank_released_at_is_none_and_the_read_succeeds(blank):
    _install(_Client(rows=[{"ticker": "CVX", "shares": 6, "dollars": 900,
                            "released_at": blank}]))
    assert db.load_budget_allocations_or_none(MONDAY)["CVX"]["released_at"] is None


def test_loader_missing_released_at_key_is_none():
    _install(_Client(rows=[{"ticker": "CVX", "shares": 6, "dollars": 900}]))
    assert db.load_budget_allocations_or_none(MONDAY)["CVX"]["released_at"] is None


@pytest.mark.parametrize("garbage", ["garbage", "2026-13-45T99:99", "NaT"])
def test_loader_garbage_released_at_fails_the_whole_read_closed(garbage):
    _install(_Client(rows=[
        {"ticker": "OK", "shares": 1, "dollars": 50},
        {"ticker": "CVX", "shares": 6, "dollars": 900, "released_at": garbage}]))
    assert db.load_budget_allocations_or_none(MONDAY) is None


# ── daily_budget.allocate: released rows ─────────────────────────────────────

BASIS = {"state": "ok", "basis": 100000.0, "reason": None, "leverage_room": 1e9}
# DAILY_NEW_POSITION_BUDGET_PCT of 100000 is the budget; tests read it from the result.


def _cand(tk, shares, price=100.0, composite=80.0):
    return {"ticker": tk, "composite": composite, "momentum": 50, "is_etf": False,
            "price": price,
            "sizing": {"shares": shares, "total_cost": shares * price}}


def _budget_of(res):
    return res["budget"]


def _alloc(dollars, shares=None, released_at=None):
    a = {"shares": shares, "dollars": dollars}
    if released_at is not None:
        a["released_at"] = released_at
    return a


REL = "2026-12-07T15:12:00+00:00"


def test_allocate_without_released_at_is_byte_identical():
    cands = [_cand("AAA", 30), _cand("BBB", 50, composite=70), _cand("CCC", 40, composite=60)]
    plain = {"CVX": {"shares": 6.0, "dollars": 600.0}}
    with_none = {"CVX": {"shares": 6.0, "dollars": 600.0, "released_at": None}}
    before = copy.deepcopy(plain)
    a = daily_budget.allocate(BASIS, {}, plain, copy.deepcopy(cands))
    b = daily_budget.allocate(BASIS, {}, with_none, copy.deepcopy(cands))
    assert a == b
    assert plain == before   # inputs never mutated


def test_released_ticker_consumes_nothing_and_its_room_passes_on():
    # budget = 40,000 (BASIS 100,000 x the daily %); AAA wants 380 sh x $100 = $38,000.
    cands = [_cand("AAA", 380)]
    held = daily_budget.allocate(BASIS, {}, {"CVX": _alloc(5000.0, 50)}, cands)
    rel = daily_budget.allocate(BASIS, {}, {"CVX": _alloc(5000.0, 50, REL)}, cands)
    assert held["used_allocated"] == 5000.0 and rel["used_allocated"] == 0.0
    assert held["per_ticker"]["AAA"]["status"] == daily_budget.BUDGET_PARTIAL
    assert held["per_ticker"]["AAA"]["shares"] == 350      # only $35,000 left
    assert rel["per_ticker"]["AAA"]["status"] == daily_budget.SIZED
    assert rel["per_ticker"]["AAA"]["shares"] == 380       # CVX's $5,000 is free again
    assert rel["left"] == pytest.approx(2000.0)


def test_released_candidate_is_exhausted_by_released_with_its_stamp():
    r = daily_budget.allocate(BASIS, {}, {"CVX": _alloc(5000.0, 50, REL)},
                              [_cand("CVX", 50)])
    e = r["per_ticker"]["CVX"]
    assert e["status"] == daily_budget.BUDGET_EXHAUSTED
    assert e["exhausted_by"] == daily_budget.EXHAUSTED_BY_RELEASED == "released"
    assert e["released_at"] == REL
    assert e["shares"] is None and e["dollars"] is None


def test_released_candidate_with_no_usable_price_is_still_released_not_unknown():
    c = _cand("CVX", 50)
    c["price"] = None
    e = daily_budget.allocate(BASIS, {}, {"CVX": _alloc(5000.0, 50, REL)}, [c])["per_ticker"]["CVX"]
    assert e["exhausted_by"] == daily_budget.EXHAUSTED_BY_RELEASED


def test_released_candidate_also_bought_today_counts_the_logged_dollars_once():
    logged = {"CVX": 4000.0}
    alloc = {"CVX": _alloc(5000.0, 50, REL)}
    r = daily_budget.allocate(BASIS, logged, alloc, [_cand("CVX", 50)])
    e = r["per_ticker"]["CVX"]
    assert e["exhausted_by"] == daily_budget.EXHAUSTED_BY_RELEASED
    assert r["used_logged"] == 4000.0 and r["used_allocated"] == 0.0
    # same totals as a map where CVX is not in the allocations at all
    r0 = daily_budget.allocate(BASIS, logged, {}, [])
    assert r["left"] == r0["left"] == pytest.approx(36000.0)


def test_released_ticker_that_is_not_a_candidate_only_frees_room():
    r = daily_budget.allocate(BASIS, {}, {"CVX": _alloc(5000.0, 50, REL)},
                              [_cand("AAA", 5)])
    assert "CVX" not in r["per_ticker"]
    assert r["used_allocated"] == 0.0


def test_a_released_marker_candidate_stays_a_passthrough():
    c = {"ticker": "CVX", "composite": 80, "momentum": 50, "is_etf": False,
         "price": 100.0, "sizing": {}}
    e = daily_budget.allocate(BASIS, {}, {"CVX": _alloc(5000.0, 50, REL)}, [c])["per_ticker"]["CVX"]
    assert e["status"] == daily_budget.PASSTHROUGH


def test_called_and_unknown_states_are_unchanged_with_a_released_row():
    alloc = {"CVX": _alloc(5000.0, 50, REL)}
    called = daily_budget.allocate({"state": "called", "reason": "x"}, {}, alloc,
                                   [_cand("CVX", 50)])
    assert called["per_ticker"]["CVX"]["status"] == daily_budget.BUDGET_EXHAUSTED
    assert "exhausted_by" not in called["per_ticker"]["CVX"]
    unk = daily_budget.allocate({"state": "unknown", "reason": "x"}, {}, alloc,
                                [_cand("CVX", 50)])
    assert unk["per_ticker"]["CVX"]["status"] == daily_budget.BUDGET_UNKNOWN
    assert "exhausted_by" not in unk["per_ticker"]["CVX"]


def test_validity_check_still_fails_a_released_row_with_bad_dollars():
    r = daily_budget.allocate(BASIS, {}, {"CVX": {"shares": 5, "dollars": 0,
                                                  "released_at": REL}},
                              [_cand("AAA", 5)])
    assert r["state"] == "unknown" and r["reason"] == "an emailed size couldn't be read"


def test_two_names_one_released_only_the_live_one_holds_room():
    allocs = {"CVX": _alloc(5000.0, 50, REL), "WCC": _alloc(3000.0, 30)}
    r = daily_budget.allocate(BASIS, {}, allocs, [_cand("AAA", 5)])
    assert r["used_allocated"] == 3000.0


# ── apply_to_sizing ───────────────────────────────────────

def test_apply_to_sizing_released_flags_and_no_size():
    sz = {"shares": 50, "total_cost": 5000.0, "port_pct": 3.0, "note": "keep"}
    entry = {"status": daily_budget.BUDGET_EXHAUSTED, "shares": None, "dollars": None,
             "uncapped_shares": None, "reason": None,
             "exhausted_by": daily_budget.EXHAUSTED_BY_RELEASED, "released_at": REL}
    out = daily_budget.apply_to_sizing(sz, entry)
    assert out["budget_exhausted"] is True
    assert out["budget_released"] is True and out["budget_released_at"] == REL
    assert "shares" not in out and "total_cost" not in out and out["note"] == "keep"
    assert "budget_floor_held" not in out and "budget_leverage_held" not in out


def test_apply_to_sizing_floor_is_not_released():
    entry = {"status": daily_budget.BUDGET_EXHAUSTED,
             "exhausted_by": daily_budget.EXHAUSTED_BY_FLOOR, "floor_shares": 1,
             "uncapped_shares": 10}
    out = daily_budget.apply_to_sizing({"shares": 10, "total_cost": 1.0}, entry)
    assert out["budget_floor_held"] is True and "budget_released" not in out

# ── budget_room ──────────────────────────────────────────────────────────────

from stock_analyzer import budget_room  # noqa: E402


def test_holders_drops_a_released_entry():
    allocs = {"CVX": {"shares": 6, "dollars": 600, "created_at": "2026-12-07T14:50:00+00:00",
                      "released_at": REL},
              "WCC": {"shares": 3, "dollars": 300, "created_at": "2026-12-07T14:50:00+00:00",
                      "released_at": None}}
    out = budget_room.holders(allocs, {})
    assert [h["ticker"] for h in out] == ["WCC"]


def test_holders_released_param_still_works():
    allocs = {"CVX": {"shares": 6, "dollars": 600}, "WCC": {"shares": 3, "dollars": 300}}
    assert [h["ticker"] for h in budget_room.holders(allocs, {}, released=["cvx"])] == ["WCC"]


def test_limited_sizing_false_for_a_released_card():
    assert budget_room.limited_sizing({"budget_exhausted": True, "budget_released": True}) is False
    assert budget_room.limited_sizing({"budget_exhausted": True}) is True


def test_limited_status_false_when_exhausted_by_released():
    assert budget_room.limited_status(daily_budget.BUDGET_EXHAUSTED) is True
    assert budget_room.limited_status(daily_budget.BUDGET_EXHAUSTED,
                                      daily_budget.EXHAUSTED_BY_RELEASED) is False
    assert budget_room.limited_status(daily_budget.BUDGET_EXHAUSTED,
                                      daily_budget.EXHAUSTED_BY_FLOOR) is True
    assert budget_room.limited_status(daily_budget.BUDGET_PARTIAL, None) is True


def test_released_lists_released_entries_sorted():
    allocs = {"WCC": {"dollars": 1, "released_at": REL}, "CVX": {"dollars": 1, "released_at": REL},
              "AAA": {"dollars": 1, "released_at": None}}
    assert budget_room.released(allocs) == [{"ticker": "CVX", "released_at": REL},
                                            {"ticker": "WCC", "released_at": REL}]
    assert budget_room.released({}) == []
    assert budget_room.released(None) is None
    assert budget_room.released([1]) is None


HOLD = [{"ticker": "CVX", "shares": 6, "source": "scan:morning", "created_at": None}]
TODAY = dt.date(2026, 12, 7)


def test_releasable_only_for_todays_cache_on_a_trading_day():
    assert budget_room.releasable(HOLD, "2026-12-07", TODAY, True) == HOLD
    assert budget_room.releasable(HOLD, "2026-12-04", TODAY, True) == []   # stale day
    assert budget_room.releasable(HOLD, "2026-12-07", TODAY, False) == []  # weekend/holiday
    assert budget_room.releasable(None, "2026-12-07", TODAY, True) == []
    assert budget_room.releasable("x", "2026-12-07", TODAY, True) == []
    assert budget_room.releasable(HOLD, None, TODAY, True) == []
    assert budget_room.releasable(HOLD, "2026-12-07", TODAY, 1) == []      # `is True`, not truthy


def test_released_note_reads_the_et_clock_on_both_sides_of_dst():
    # 23:30 UTC: EDT (UTC-4) before the 2026-11-01 change, EST (UTC-5) after it.
    assert budget_room.released_note("2026-10-30T23:30:00+00:00") == \
        "You marked this 'Not buying today' at 7:30 PM."
    assert budget_room.released_note("2026-11-02T23:30:00+00:00") == \
        "You marked this 'Not buying today' at 6:30 PM."
    assert budget_room.released_note(REL) == "You marked this 'Not buying today' at 10:12 AM."


@pytest.mark.parametrize("bad", [None, "", "garbage"])
def test_released_note_with_no_readable_time(bad):
    assert budget_room.released_note(bad) == "You marked this 'Not buying today'."


# ── wording sites ────────────────────────────────────────────────────────────

from stock_analyzer import budget_view, entry_day_view, hold_reasons, notify  # noqa: E402

REL_SZ = {"budget_exhausted": True, "budget_released": True, "budget_released_at": REL}


def test_card_note_for_a_released_sizing_never_says_used_up():
    note = budget_view.card_note(REL_SZ, "pick")
    assert note and "Not buying today" in note and "10:12 AM" in note
    assert "used" not in note.lower()


def test_unsized_why_for_a_released_sizing():
    assert hold_reasons.released_unsized_why() == "you marked it Not buying today"


def test_notify_budget_notes_for_a_released_sizing():
    notes = notify._budget_notes(REL_SZ)
    joined = " ".join(str(n) for n in (notes if isinstance(notes, (list, tuple)) else [notes]))
    assert "Not buying today" in joined and "used up" not in joined.lower()


def test_scorecard_no_size_text_for_a_released_card():
    t = entry_day_view.scorecard_no_size_text(
        daily_budget.BUDGET_EXHAUSTED, False,
        exhausted_by=daily_budget.EXHAUSTED_BY_RELEASED)
    assert "Not buying today" in t and "used" not in t.lower()


# ── plan_downstream: a released name is never mirrored from a stale result ───

from tests import test_budget_downstream as bd  # noqa: E402


def _rel_alloc(tk, shares=24, price=100.0, released=True):
    a = {"shares": float(shares), "dollars": shares * price,
         "source": "scan:morning", "created_at": "2026-10-16T13:50:00+00:00"}
    a["released_at"] = REL if released else None
    return {tk: a}


def test_plan_released_grow_today_name_is_not_mirrored_for_analysis():
    stale = bd._gt_cache([("GT1", 90, 24)])        # a cache from BEFORE the release
    # control: a live emailed size is the locked, reserved count
    live = bd._plan([bd._ask("GT1", 90)], stale, allocs=_rel_alloc("GT1", released=False),
                    mirror_gt=True)
    assert live["results"]["GT1"]["status"] == daily_budget.BUDGET_RESERVED
    rel = bd._plan([bd._ask("GT1", 90)], stale, allocs=_rel_alloc("GT1"), mirror_gt=True)
    r = rel["results"]["GT1"]
    assert r["status"] == daily_budget.BUDGET_EXHAUSTED and r["ps"] is None
    assert r["exhausted_by"] == daily_budget.EXHAUSTED_BY_RELEASED
    assert r["released_at"] == REL
    assert r["note"] == "You marked this 'Not buying today' at 10:12 AM."
    assert "reserved" not in r["note"].lower()
    assert rel["summary"]["limited"] is False      # the room did not cut it


def test_plan_released_grow_today_name_on_the_watchlist_reads_released():
    stale = bd._gt_cache([("GT1", 90, 24)])
    r = bd._plan([bd._ask("GT1", 90)], stale, allocs=_rel_alloc("GT1"))["results"]["GT1"]
    assert r["status"] == daily_budget.BUDGET_EXHAUSTED
    assert r["exhausted_by"] == daily_budget.EXHAUSTED_BY_RELEASED
    assert "Not buying today" in r["note"]
    # control: without the release the Watchlist defers to Grow Today
    ctl = bd._plan([bd._ask("GT1", 90)], stale, allocs={})["results"]["GT1"]
    assert ctl["status"] == "grow_today"


def test_plan_a_released_emailed_size_frees_room_for_another_ask():
    cache = bd._gt_cache([])
    held = bd._plan([bd._ask("WLA", 80)], cache, allocs=_rel_alloc("CVX", 30, 100.0, False))
    rel = bd._plan([bd._ask("WLA", 80)], cache, allocs=_rel_alloc("CVX", 30, 100.0, True))
    # budget 4,000 - CVX 3,000 = 1,000 left -> 10 of 24 sh; released -> the full 24
    assert bd._sh(held, "WLA") == 10
    assert bd._sh(rel, "WLA") == 24
    assert rel["summary"]["holders"] == [] and rel["summary"]["used_allocated"] == 0.0
    assert [h["ticker"] for h in held["summary"]["holders"]] == ["CVX"]


def test_plan_released_watchlist_name_reads_released_on_analysis():
    cache = bd._gt_cache([])
    wl = {"day": bd.TODAY.isoformat(), "epoch": 1, "asks": [bd._ask("CVX", 80)]}
    plan = bd._plan([bd._ask("CVX", 80)], cache, allocs=_rel_alloc("CVX"),
                    need_wl=True, wl_cache=wl, epoch=1)
    r = plan["results"]["CVX"]
    assert r["exhausted_by"] == daily_budget.EXHAUSTED_BY_RELEASED and r["ps"] is None


def test_home_grow_today_card_for_a_released_pick_reads_released():
    from stock_analyzer import budget_view as bv
    pk = [{"ticker": "GT1", "composite_score": 90, "score": 70.0, "price": 100.0,
           "sector": "Tech", "sizing": {**bd._ps(24), "port_pct": 17.1}}]
    brief = {"grow_today": {"tone": "bull", "new_picks": pk, "add_positions": [],
                            "overflow_picks": []}}
    out = bv.postpass(brief, bd.INPUTS, bd.NO_TRADES, _rel_alloc("GT1"), bd.TODAY, bd.NOW)
    sz = out["brief"]["grow_today"]["new_picks"][0]["sizing"]
    assert sz["budget_released"] is True and "shares" not in sz
    assert bv.card_note(sz, "pick") == "You marked this 'Not buying today' at 10:12 AM."
    assert bv.unsized_reason(sz) == "you marked it Not buying today"
    assert out["cache"]["holders"] == [] and out["cache"]["limited"] is False
    assert bv.rec_budget_state(sz) == "budget_exhausted"   # no new DB code value


def test_watchlist_release_offered_only_for_a_reserved_card_on_a_trading_day():
    res = {"status": daily_budget.BUDGET_RESERVED}
    assert budget_room.watchlist_release_offered(res, True) is True
    assert budget_room.watchlist_release_offered(res, False) is False      # weekend / holiday
    assert budget_room.watchlist_release_offered(res, 1) is False          # `is True`
    for st_ in (daily_budget.SIZED, daily_budget.BUDGET_PARTIAL,
                daily_budget.BUDGET_EXHAUSTED, daily_budget.BUDGET_UNKNOWN, "grow_today"):
        assert budget_room.watchlist_release_offered({"status": st_}, True) is False
    assert budget_room.watchlist_release_offered(None, True) is False


def test_drop_released_filters_by_ticker_and_reports_what_it_dropped():
    items = [{"ticker": "AAA"}, {"ticker": "bbb"}, {"ticker": "CCC"}]
    kept, left = budget_room.drop_released(items, {"BBB", "AAA"})
    assert [i["ticker"] for i in kept] == ["CCC"] and left == ["AAA", "BBB"]
    assert len(items) == 3                                   # input untouched
    for none_like in (None, set()):
        kept, left = budget_room.drop_released(items, none_like)
        assert kept == items and left == [] and kept is not items


# ── time-context matrix: a BUY logged a day late / early never hides or double-counts ──

def _trades(*rows):
    return pd.DataFrame(rows, columns=["traded_at", "action", "ticker", "shares", "price"])


def test_a_buy_dated_the_previous_et_day_does_not_hide_todays_holder():
    # 21:00 ET Fri 12-04 is 02:00 UTC Sat 12-05: ET day 12-04, so it is not today's (Mon 12-07) buy.
    logged = daily_budget.buys_on_et_day(
        _trades(("2026-12-05T02:00:00+00:00", "BUY", "CVX", 6, 100.0)), dt.date(2026, 12, 7))
    assert logged == {}
    allocs = {"CVX": {"shares": 6, "dollars": 600.0, "created_at": REL}}
    assert [h["ticker"] for h in budget_room.holders(allocs, logged)] == ["CVX"]


def test_a_buy_logged_late_in_the_et_evening_is_todays_and_counted_once():
    # 20:30 ET Mon 12-07 is 01:30 UTC Tue 12-08: still ET day 12-07.
    logged = daily_budget.buys_on_et_day(
        _trades(("2026-12-08T01:30:00+00:00", "BUY", "CVX", 6, 100.0)), dt.date(2026, 12, 7))
    assert logged == {"CVX": 600.0}
    allocs = {"CVX": {"shares": 6, "dollars": 600.0, "created_at": REL}}
    assert budget_room.holders(allocs, logged) == []
    r = daily_budget.allocate(BASIS, logged, allocs, [])
    assert r["used_logged"] == 600.0 and r["used_allocated"] == 0.0     # once, not twice


def test_a_released_and_then_bought_name_counts_its_buy_once_and_holds_nothing():
    logged = {"CVX": 600.0}
    allocs = {"CVX": {"shares": 6.0, "dollars": 600.0, "released_at": REL}}
    r = daily_budget.allocate(BASIS, logged, allocs, [])
    assert r["used_logged"] == 600.0 and r["used_allocated"] == 0.0
    assert budget_room.holders(allocs, logged) == []


# ── entry_eligibility: a released allocation on an ENTRY_HELD Watchlist card ───

def test_emailed_then_held_line_is_silent_for_a_released_allocation():
    from stock_analyzer import entry_eligibility as ee
    card = {"action": "ENTRY_HELD", "ticker": "CVX", "hold_reason": "macro event"}
    live = {"CVX": {"shares": 6.0, "dollars": 600.0, "created_at": "2026-12-07T14:45:00+00:00",
                    "released_at": None}}
    rel = {"CVX": dict(live["CVX"], released_at=REL)}
    assert ee.emailed_then_held_line(card, live).startswith("Emailed at 9:45 AM with 6 sh")
    assert ee.emailed_then_held_line(card, rel) is None
    # With no emailed line the footer's "not counted" claim is made -- true for a release.
    assert ee.held_budget_footer(ee.emailed_then_held_line(card, rel), rel).endswith(
        "Not counted against today's new-position budget.")
    assert not ee.held_budget_footer(ee.emailed_then_held_line(card, live), live).endswith(
        "Not counted against today's new-position budget.")

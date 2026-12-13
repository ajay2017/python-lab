"""R7J C1a: `stock_analyzer.fill_session`, the one place that dates a Robinhood fill
(docs/plans/r7j-overnight-fill.md section 5).

Golden rows from the owner's 2026-12-13 orders probe: SPCX / GOOGL / OKTA / DASH
(placed and executed in the same evening minute), AAPL SELL 4 @ 345 (placed 12-03
22:14 ET, executed 12-04 00:06 ET) and ANT (IPO order, no fill time).

Time-context matrix: weekday / Sunday / Friday evening, the 12-24 early close, the
12-25 and 2027-01-01 holidays, both DST change days, the close boundary to the
second, a fill time before the placement, a bare midnight UTC.
"""
import ast
import random
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from stock_analyzer import constants as C
from stock_analyzer import fill_session as fs
from stock_analyzer import trade_entry_checks as tec
from stock_analyzer.market_time import ET

pytestmark = pytest.mark.fast


def et(y, mo, d, h=0, mi=0, s=0):
    return ET.localize(datetime(y, mo, d, h, mi, s))


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat()


# ── constants and calendar ──────────────────────────────────────────────────

def test_constants_are_pinned():
    assert C.AFTER_CLOSE_FILL_EXTRA_SESSIONS == 1
    assert C.OVERNIGHT_SESSION_START_ET == (20, 0)
    assert C.ORDER_ACTIVITY_PLACED_MATCH_SEC == 60
    assert C.SNAPTRADE_ORDERS_MAX_DAYS == 90
    # the overnight start sits after the regular close, so 16:00-20:00 is after-hours of day D
    assert C.OVERNIGHT_SESSION_START_ET[0] > C.NYSE_REGULAR_CLOSE_ET[0]


def test_the_date_matrix_premises_hold_in_the_constants():
    assert C.NYSE_EARLY_CLOSES["2026-12-24"] == 13.0
    assert "2026-12-25" in C.NYSE_HOLIDAYS and "2027-01-01" in C.NYSE_HOLIDAYS
    assert date(2026, 12, 26).weekday() == 5 and date(2027, 1, 2).weekday() == 5


def test_calendar_agrees_with_trade_entry_checks():
    d = date(2026, 10, 1)
    while d <= date(2028, 12, 31):
        assert fs.is_session(d) == tec._is_trading_day(d), d
        hours = tec.session_hours(d)
        if hours is None:
            assert fs.session_close_et(d) is None
        else:
            assert fs.session_close_et(d) == hours[1], d
        d += timedelta(days=1)


def test_session_on_or_after_and_next_session():
    assert fs.session_on_or_after(date(2026, 12, 25)) == date(2026, 12, 28)
    assert fs.session_on_or_after(date(2026, 12, 24)) == date(2026, 12, 24)
    assert fs.next_session(date(2026, 12, 24)) == date(2026, 12, 28)
    assert fs.next_session(date(2026, 12, 3)) == date(2026, 12, 4)
    assert fs.next_session(date(2026, 12, 4)) == date(2026, 12, 7)


def test_module_does_not_import_trade_entry_checks_or_io():
    src = Path(fs.__file__).read_text(encoding="utf-8")
    mods = set()
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.Import):
            mods |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            mods.add(n.module)
            mods |= {f"{n.module}.{a.name}" for a in n.names}
    assert not any(m and ("trade_entry_checks" in m or m.startswith("streamlit")
                          or m in ("stock_analyzer.db", "stock_analyzer.data")) for m in mods), mods


# ── fill_session_date (Q1) ──────────────────────────────────────────────────

@pytest.mark.parametrize("when,want", [
    (et(2026, 12, 7, 10), date(2026, 12, 7)),                 # Monday morning
    (et(2026, 12, 7, 16, 30), date(2026, 12, 7)),             # after the close, still day D
    (et(2026, 12, 7, 19, 59, 59), date(2026, 12, 7)),
    (et(2026, 12, 7, 20, 0, 0), date(2026, 12, 8)),           # the overnight start
    (et(2026, 12, 7, 23, 59), date(2026, 12, 8)),
    (et(2026, 12, 4, 0, 6), date(2026, 12, 4)),               # AAPL: 00:06 keeps its own day
    (et(2026, 12, 4, 3, 59), date(2026, 12, 4)),
    (et(2026, 12, 6, 21), date(2026, 12, 7)),                 # Sunday 21:00 -> Monday
    (et(2026, 12, 4, 20, 30), date(2026, 12, 7)),             # Friday 20:30 -> Monday
    (et(2026, 12, 24, 14), date(2026, 12, 24)),               # the early-close day itself
    (et(2026, 12, 24, 21), date(2026, 12, 28)),               # 12-25 holiday, 12-26/27 weekend
    (et(2026, 12, 25, 21), date(2026, 12, 28)),
    (et(2026, 12, 31, 21), date(2027, 1, 4)),                 # 01-01 holiday, 01-02/03 weekend
    (et(2027, 3, 14, 20, 30), date(2027, 3, 15)),             # DST starts that day (EDT)
    (et(2026, 11, 1, 20, 30), date(2026, 11, 2)),             # DST ended that day (EST)
])
def test_fill_session_date_matrix(when, want):
    assert fs.fill_session_date(when) == want
    assert fs.fill_session_date(iso(when)) == want            # a UTC ISO string reads the same


def test_fill_session_date_rejects_an_unreadable_time():
    for bad in (None, "", "2026-12-04", "garbage", date(2026, 12, 4)):
        with pytest.raises(ValueError):
            fs.fill_session_date(bad)


def test_fill_session_date_is_a_session_and_never_before_the_et_day():
    rng = random.Random(3)
    for _ in range(400):
        when = et(2026, 10, 1) + timedelta(minutes=rng.randint(0, 60 * 24 * 150))
        d = fs.fill_session_date(when)
        assert fs.is_session(d)
        assert d >= when.astimezone(ET).date()
        assert (d - when.astimezone(ET).date()).days <= 5


# ── fill_dates: known fill time ─────────────────────────────────────────────

# (ticker, placed ET, executed ET): the four same-evening fills and AAPL
SAME_EVENING = [
    ("SPCX", et(2026, 10, 20, 16, 8), et(2026, 10, 20, 16, 8)),
    ("GOOGL", et(2026, 10, 28, 16, 6), et(2026, 10, 28, 16, 6)),
    ("OKTA", et(2026, 10, 28, 16, 9), et(2026, 10, 28, 16, 9)),
    ("DASH", et(2026, 10, 29, 16, 6), et(2026, 10, 29, 16, 6)),
]
AAPL_PLACED, AAPL_EXEC = et(2026, 12, 3, 22, 14), et(2026, 12, 4, 0, 6)


@pytest.mark.parametrize("tk,placed,executed", SAME_EVENING)
def test_the_four_same_evening_fills_are_dated_their_placement_day_and_locked(tk, placed, executed):
    fd = fs.fill_dates(placed.date(), iso(placed), iso(executed))
    assert fd["basis"] == "executed" and fd["primary"] == placed.date()
    assert fd["choices"] == (placed.date(),) and fd["accepted"] == frozenset({placed.date()})
    assert fd["executed_at"] == executed.astimezone(timezone.utc)
    # with no fill time the same order has a required pick between its day and the next session
    fb = fs.fill_dates(placed.date(), iso(placed), None)
    assert fb["basis"] == "placed" and fb["choices"] == (placed.date(), fs.next_session(placed.date()))
    assert fb["primary"] == placed.date()


def test_aapl_known_fill_is_12_04_and_locked():
    fd = fs.fill_dates(date(2026, 12, 3), iso(AAPL_PLACED), iso(AAPL_EXEC))
    assert fd["basis"] == "executed"
    assert fd["primary"] == date(2026, 12, 4) and fd["choices"] == (date(2026, 12, 4),)
    assert fd["accepted"] == frozenset({date(2026, 12, 4)})            # the placement date no longer counts
    assert date(2026, 12, 3) not in fd["accepted"]


def test_aapl_without_a_fill_time_has_the_single_choice_12_04_and_accepts_12_03():
    fd = fs.fill_dates(date(2026, 12, 3), iso(AAPL_PLACED), None)
    assert fd["basis"] == "placed"
    assert fd["primary"] == date(2026, 12, 4) and fd["choices"] == (date(2026, 12, 4),)
    assert fd["accepted"] == frozenset({date(2026, 12, 3), date(2026, 12, 4)})


def test_a_21_00_fill_counts_as_the_next_session_and_also_accepts_its_calendar_day():
    placed, ex = et(2026, 12, 3, 20, 55), et(2026, 12, 3, 21, 0)
    fd = fs.fill_dates(date(2026, 12, 3), iso(placed), iso(ex))
    assert fd["primary"] == date(2026, 12, 4) and fd["basis"] == "executed"
    assert fd["accepted"] == frozenset({date(2026, 12, 3), date(2026, 12, 4)})
    # a Friday 21:00 fill: primary Monday; Friday is accepted too, the weekend is not
    fd = fs.fill_dates(date(2026, 12, 4), iso(et(2026, 12, 4, 20, 55)), iso(et(2026, 12, 4, 21)))
    assert fd["primary"] == date(2026, 12, 7)
    assert fd["accepted"] == frozenset({date(2026, 12, 4), date(2026, 12, 7)})


def test_a_saturday_execution_rolls_to_monday_and_accepts_only_the_session():
    fd = fs.fill_dates(date(2026, 12, 4), iso(et(2026, 12, 4, 10)), iso(et(2026, 12, 5, 10)))
    assert fd["primary"] == date(2026, 12, 7) and fd["accepted"] == frozenset({date(2026, 12, 7)})


def test_an_execution_before_the_placement_is_not_trusted():
    placed = et(2026, 12, 3, 10)
    assert fs.fill_dates(date(2026, 12, 3), iso(placed), iso(placed - timedelta(seconds=59)))["basis"] == "executed"
    assert fs.fill_dates(date(2026, 12, 3), iso(placed), iso(placed - timedelta(seconds=61)))["basis"] == "placed"
    # an earlier SESSION than the placement's, with no placement time to compare against
    assert fs.fill_dates(date(2026, 12, 3), None, iso(et(2026, 12, 2, 10)))["basis"] == "placed"


def test_a_bare_midnight_utc_execution_is_not_a_time():
    fd = fs.fill_dates(date(2026, 12, 3), iso(et(2026, 12, 3, 10)), "2026-12-04T00:00:00+00:00")
    assert fd["basis"] == "placed" and fd["executed_at"] is None
    for bad in ("2026-12-04", "garbage", "", None, date(2026, 12, 4)):
        assert fs.fill_dates(date(2026, 12, 3), None, bad)["basis"] == "placed"


# ── fill_dates: fallback ────────────────────────────────────────────────────

def test_ant_is_a_fallback_with_a_required_pick_11_18_or_11_19():
    fd = fs.fill_dates(date(2026, 11, 18), iso(et(2026, 11, 18, 18, 33)), None)
    assert fd["basis"] == "placed" and fd["primary"] == date(2026, 11, 18)
    assert fd["choices"] == (date(2026, 11, 18), date(2026, 11, 19))
    assert fd["accepted"] == frozenset({date(2026, 11, 18), date(2026, 11, 19)})


def test_fallback_without_a_usable_placement_time_is_the_placement_session_only():
    d = date(2026, 11, 18)
    for at in (None, "", "garbage", "2026-11-18", "2026-11-18T00:00:00+00:00",
               iso(et(2026, 11, 20, 18, 33))):                      # different ET date than placed_date
        fd = fs.fill_dates(d, at, None)
        assert fd["choices"] == (d,) and fd["primary"] == d and fd["placed_at"] is None, at
    sat = fs.fill_dates(date(2026, 11, 7), None, None)              # a Saturday: the next session
    assert sat["primary"] == date(2026, 11, 9) and sat["accepted"] == frozenset({date(2026, 11, 9)})


def test_weekend_and_holiday_placements_read_as_the_next_session():
    sat = fs.fill_dates(date(2026, 11, 7), iso(et(2026, 11, 7, 18)), None)
    assert sat["choices"] == (date(2026, 11, 9),)                   # placed on Saturday, not on its session
    hol = fs.fill_dates(date(2026, 12, 25), iso(et(2026, 12, 25, 10)), None)
    assert hol["choices"] == (date(2026, 12, 28),) and hol["accepted"] == frozenset({date(2026, 12, 28)})


def test_fallback_close_boundary_regular_day():
    d = date(2026, 12, 3)
    at_close = fs.fill_dates(d, iso(et(2026, 12, 3, 16, 0, 0)), None)
    before = fs.fill_dates(d, iso(et(2026, 12, 3, 15, 59, 59)), None)
    assert at_close["choices"] == (d, date(2026, 12, 4))
    assert before["choices"] == (d,) and before["accepted"] == frozenset({d})
    # 19:59:59 is still the same day; 20:00 belongs to the next session (placed on D, not on P)
    assert fs.fill_dates(d, iso(et(2026, 12, 3, 19, 59, 59)), None)["choices"] == (d, date(2026, 12, 4))
    assert fs.fill_dates(d, iso(et(2026, 12, 3, 20, 0, 0)), None)["choices"] == (date(2026, 12, 4),)


def test_fallback_close_boundary_on_every_early_close_day_read_from_the_constant():
    checked = 0
    for ds, hours in C.NYSE_EARLY_CLOSES.items():
        d = date.fromisoformat(ds)
        h, m = divmod(int(round(hours * 60)), 60)
        assert fs.session_close_et(d) == et(d.year, d.month, d.day, h, m)
        at = fs.fill_dates(d, iso(et(d.year, d.month, d.day, h, m, 0)), None)
        one_before = fs.fill_dates(d, iso(et(d.year, d.month, d.day, h, m, 0) - timedelta(seconds=1)), None)
        assert at["choices"] == (d, fs.next_session(d)), ds
        assert one_before["choices"] == (d,), ds
        checked += 1
    assert checked >= 3
    # the named 2026-12-24 case: 13:00 closes, so a 14:00 placement is after the close
    assert fs.fill_dates(date(2026, 12, 24), iso(et(2026, 12, 24, 14)), None)["choices"] == (
        date(2026, 12, 24), date(2026, 12, 28))


def test_fallback_evening_placement_is_the_next_sessions_and_accepts_the_calendar_day():
    fd = fs.fill_dates(date(2026, 12, 24), iso(et(2026, 12, 24, 21)), None)
    assert fd["choices"] == (date(2026, 12, 28),)
    assert fd["accepted"] == frozenset({date(2026, 12, 24), date(2026, 12, 28)})
    fd = fs.fill_dates(date(2026, 12, 25), iso(et(2026, 12, 25, 21)), None)
    assert fd["choices"] == (date(2026, 12, 28),) and fd["accepted"] == frozenset({date(2026, 12, 28)})


def test_dst_change_days_for_the_fallback():
    fd = fs.fill_dates(date(2027, 3, 14), iso(et(2027, 3, 14, 20, 30)), None)       # a Sunday
    assert fd["choices"] == (date(2027, 3, 15),)
    fd = fs.fill_dates(date(2026, 11, 2), iso(et(2026, 11, 2, 16, 30)), None)       # EST after-close
    assert fd["choices"] == (date(2026, 11, 2), date(2026, 11, 3))


def test_no_placed_date_gives_nothing():
    fd = fs.fill_dates(None, iso(et(2026, 12, 3, 10)), iso(et(2026, 12, 3, 10)))
    assert fd["primary"] is None and fd["choices"] == () and fd["accepted"] == frozenset()


def test_invariants_over_random_orders():
    rng = random.Random(11)
    for _ in range(600):
        placed = et(2026, 10, 1) + timedelta(minutes=rng.randint(0, 60 * 24 * 120))
        pdate = placed.astimezone(ET).date()
        executed = None if rng.random() < 0.3 else placed + timedelta(minutes=rng.choice(
            [-30, 0, 1, 2, 60, 300, 600, 1500, 2900, 4400]))
        fd = fs.fill_dates(pdate, iso(placed), None if executed is None else iso(executed))
        placement_session = fs.fill_session_date(placed)
        assert fd["primary"] >= placement_session                       # never before the placement's session
        assert fd["primary"] in fd["choices"] and fd["choices"][0] == fd["primary"]
        assert fd["primary"] in fd["accepted"] and set(fd["choices"]) <= set(fd["accepted"])
        assert all(fs.is_session(d) for d in fd["accepted"])
        if fd["basis"] == "executed":
            assert fd["choices"] == (fd["primary"],) and fd["executed_at"] is not None
        else:
            assert fd["executed_at"] is None and fd["primary"] == placement_session


def test_fill_dates_for_row_reads_the_row_shapes():
    placed, ex = AAPL_PLACED, AAPL_EXEC
    row = {"trade_date": "2026-12-03", "raw_json": {"trade_date": iso(placed)}, "executed_at": iso(ex)}
    assert fs.fill_dates_for_row(row)["primary"] == date(2026, 12, 4)
    assert fs.fill_dates_for_row(row)["basis"] == "executed"
    import json
    row_s = dict(row, raw_json=json.dumps({"trade_date": iso(placed)}))
    assert fs.fill_dates_for_row(row_s) == fs.fill_dates_for_row(row)
    old = {"trade_date": "2026-12-03", "raw_json": {"trade_date": iso(placed)}}        # no executed_at key
    assert fs.fill_dates_for_row(old)["basis"] == "placed"
    assert fs.fill_dates_for_row(old)["choices"] == (date(2026, 12, 4),)
    bare = {"trade_date": date(2026, 11, 4)}                                           # nothing else
    fd = fs.fill_dates_for_row(bare)
    assert fd["primary"] == date(2026, 11, 4) and fd["choices"] == (date(2026, 11, 4),)
    assert fs.fill_dates_for_row(None)["primary"] is None
    assert fs.fill_dates_for_row({"trade_date": "garbage"})["primary"] is None
    assert fs.fill_dates_for_row({"trade_date": "2026-12-03T22:14:00Z"})["placed"] == date(2026, 12, 3)


# ── Log This Trade ──────────────────────────────────────────────────────────

def _row(placed, executed=None):
    r = {"trade_date": placed.astimezone(ET).date().isoformat(), "raw_json": {"trade_date": iso(placed)}}
    if executed is not None:
        r["executed_at"] = iso(executed)
    return r


def test_prefill_known_fill_time_is_locked_to_the_fill_date():
    p = fs.prefill_date_fields(_row(AAPL_PLACED, AAPL_EXEC), date(2026, 12, 8))
    assert p == {"trade_date": date(2026, 12, 4), "date_choices": (date(2026, 12, 4),),
                 "date_basis": "executed", "log_block_reason": ""}
    assert fs.broker_entry_date(p) == date(2026, 12, 4)


def test_prefill_fallback_with_two_choices_requires_a_pick():
    ant = _row(et(2026, 11, 18, 18, 33))
    p = fs.prefill_date_fields(ant, date(2026, 11, 20))
    assert p["trade_date"] is None and p["date_basis"] == "placed"
    assert p["date_choices"] == (date(2026, 11, 18), date(2026, 11, 19)) and p["log_block_reason"] == ""
    assert fs.broker_entry_date(p) is None
    assert fs.broker_entry_date(p, None) is None
    assert fs.broker_entry_date(p, date(2026, 11, 20)) is None                  # not one of the choices
    assert fs.broker_entry_date(p, date(2026, 11, 19)) == date(2026, 11, 19)
    assert fs.broker_entry_date(p, "2026-11-18") == date(2026, 11, 18)


def test_prefill_fallback_with_one_choice_is_locked():
    p = fs.prefill_date_fields(_row(AAPL_PLACED), date(2026, 12, 8))
    assert p["trade_date"] == date(2026, 12, 4) and p["date_choices"] == (date(2026, 12, 4),)
    assert fs.broker_entry_date(p) == date(2026, 12, 4)


def test_prefill_drops_choices_after_today_and_blocks_a_fill_date_after_today():
    ant = _row(et(2026, 11, 18, 18, 33))
    same_day = fs.prefill_date_fields(ant, date(2026, 11, 18))                  # the second choice is tomorrow
    assert same_day["date_choices"] == (date(2026, 11, 18),) and same_day["trade_date"] == date(2026, 11, 18)
    assert same_day["log_block_reason"] == ""
    # a known 21:00 Friday fill, viewed on Friday night: it counts as Monday, after today
    fri = _row(et(2026, 12, 4, 20, 55), et(2026, 12, 4, 21))
    p = fs.prefill_date_fields(fri, date(2026, 12, 4))
    assert p["log_block_reason"] and "Mon Dec 7" in p["log_block_reason"] and "9:00 PM ET" in p["log_block_reason"]
    assert fs.broker_entry_date(p) is None                                      # a blocked prefill saves nothing
    # the fallback of the same order
    q = fs.prefill_date_fields(_row(et(2026, 12, 4, 20, 55)), date(2026, 12, 4))
    assert q["log_block_reason"] and "Mon Dec 7" in q["log_block_reason"]
    # and the day it fills, the block is gone
    assert fs.prefill_date_fields(fri, date(2026, 12, 7))["log_block_reason"] == ""


def test_prefill_unreadable_date_has_no_date_and_never_defaults_to_today():
    p = fs.prefill_date_fields({"trade_date": "garbage"}, date(2026, 12, 4))
    assert p["trade_date"] is None and p["date_choices"] == () and p["log_block_reason"] == ""
    assert fs.broker_entry_date(p) is None and fs.broker_entry_date(p, date(2026, 12, 4)) is None


def test_broker_entry_date_old_shape_prefill_stays_locked_and_never_falls_back_to_today():
    assert fs.broker_entry_date({"trade_date": date(2026, 11, 4)}) == date(2026, 11, 4)
    assert fs.broker_entry_date({"trade_date": "2026-11-04"}, picked=date(2026, 11, 9)) == date(2026, 11, 4)
    assert fs.broker_entry_date({"trade_date": None}) is None
    assert fs.broker_entry_date({}) is None
    assert fs.broker_entry_date(None) is None
    assert fs.broker_entry_date({"trade_date": "x", "date_choices": ()}) is None
    assert fs.broker_entry_date({"date_choices": (date(2026, 11, 4),), "trade_date": None}) == date(2026, 11, 4)


def test_fill_time_label():
    assert fs.fill_time_label(iso(AAPL_EXEC)) == "Fri Dec 4, 12:06 AM ET"
    assert fs.fill_time_label(iso(et(2026, 12, 4, 21))) == "Fri Dec 4, 9:00 PM ET"
    assert fs.fill_time_label(None) == "" and fs.fill_time_label("2026-12-04") == ""

"""AfterHoursAnchorBeforeCashRead C1: a broker-prefilled trade is saved at Robinhood's
real fill time when that is an after-hours fill on the saved session, else at the
16:00 ET anchor (docs/plans/history-pair-fill-time-eod-basis.md section 1).

`fill_session.broker_traded_at_iso` is pure (no clock, no cash read), so the
cash-read comparison is pinned through `account_snapshot_repair._cutoff_ok`, the
`traded_at <= cash_as_of` rule the repair applies.
"""
import re
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from stock_analyzer import account_snapshot_repair as asr
from stock_analyzer import fill_session as fs
from stock_analyzer import trade_time
from stock_analyzer.constants import IMPORTED_TRADE_ANCHOR_ET_HOUR
from stock_analyzer.market_time import ET, et_anchor_iso

from tests._ast_cache import parse_file_cached, source_segment

pytestmark = pytest.mark.fast

_SHAPE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$")


def et(y, mo, d, h=0, mi=0, s=0):
    return ET.localize(datetime(y, mo, d, h, mi, s))


def utc_iso(dt):
    """The ET datetime as the UTC ISO text SnapTrade / the prefill carries."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def prefill(dt, basis=fs.BASIS_EXECUTED, **extra):
    p = {"date_basis": basis, "executed_at": utc_iso(dt)}
    p.update(extra)
    return p


def run(dt, saved, **kw):
    return fs.broker_traded_at_iso(prefill(dt, **kw), saved)


def same_instant(iso_text, dt):
    return asr._ts_utc(iso_text) == asr._ts_utc(utc_iso(dt))


def test_anchor_hour_is_the_shared_constant():
    assert et_anchor_iso(date(2026, 12, 10)).startswith(
        f"2026-12-10T{IMPORTED_TRADE_ANCHOR_ET_HOUR:02d}:00:00")


# ── EST: the after-hours window ──────────────────────────────────────────────

def test_est_1800_fill_is_stored_as_its_real_time_on_thursday():
    dt = et(2026, 12, 10, 18, 0)
    out = run(dt, date(2026, 12, 10))
    assert out == "2026-12-10T18:00:00-05:00"
    assert _SHAPE.match(out) and same_instant(out, dt)
    assert trade_time.et_trade_date(out) == date(2026, 12, 10)


def test_est_1930_fill_is_next_utc_day_but_still_dates_thursday():
    dt = et(2026, 12, 10, 19, 30)
    assert utc_iso(dt).startswith("2026-12-11T00:30")          # next UTC day
    out = run(dt, date(2026, 12, 10))
    assert out == "2026-12-10T19:30:00-05:00"
    assert trade_time.et_trade_date(out) == date(2026, 12, 10)
    assert fs.fill_session_date(prefill(dt)["executed_at"]) == date(2026, 12, 10)
    assert asr._ts_utc(out).tz_convert(ET).date() == date(2026, 12, 10)


def test_est_195959_is_the_last_real_time_and_2000_exactly_is_the_next_session_anchor():
    last = et(2026, 12, 10, 19, 59, 59)
    assert run(last, date(2026, 12, 10)) == "2026-12-10T19:59:59-05:00"
    at_start = et(2026, 12, 10, 20, 0, 0)                      # 01:00:00Z, next session
    assert fs.fill_session_date(utc_iso(at_start)) == date(2026, 12, 11)
    assert run(at_start, date(2026, 12, 11)) == et_anchor_iso(date(2026, 12, 11))
    # the owner's pick of the ET calendar day does not turn it into a real time either
    assert run(at_start, date(2026, 12, 10)) == et_anchor_iso(date(2026, 12, 10))


def test_friday_2030_fill_belongs_to_monday_and_keeps_the_anchor():
    dt = et(2026, 12, 11, 20, 30)
    assert fs.fill_session_date(utc_iso(dt)) == date(2026, 12, 14)
    assert run(dt, date(2026, 12, 14)) == et_anchor_iso(date(2026, 12, 14))
    assert run(dt, date(2026, 12, 11)) == et_anchor_iso(date(2026, 12, 11))


def test_regular_hours_fill_keeps_the_anchor():
    assert run(et(2026, 12, 10, 10, 0), date(2026, 12, 10)) == et_anchor_iso(date(2026, 12, 10))
    assert run(et(2026, 12, 10, 15, 59, 59), date(2026, 12, 10)) == et_anchor_iso(date(2026, 12, 10))


def test_strictly_after_the_anchor_second():
    saved = date(2026, 12, 10)
    assert run(et(2026, 12, 10, 16, 0, 0), saved) == et_anchor_iso(saved)
    assert run(et(2026, 12, 10, 16, 0, 1), saved) == "2026-12-10T16:00:01-05:00"


def test_early_close_day_2026_11_27():
    saved = date(2026, 11, 27)
    assert run(et(2026, 11, 27, 13, 30), saved) == et_anchor_iso(saved)
    out = run(et(2026, 11, 27, 16, 30), saved)
    assert out == "2026-11-27T16:30:00-05:00"


def test_holiday_fill_rolls_to_the_next_session_and_keeps_the_anchor():
    dt = et(2026, 11, 26, 17, 0)                               # Thanksgiving, closed
    assert fs.fill_session_date(utc_iso(dt)) == date(2026, 11, 27)
    assert run(dt, date(2026, 11, 26)) == et_anchor_iso(date(2026, 11, 26))
    assert run(dt, date(2026, 11, 27)) == et_anchor_iso(date(2026, 11, 27))


# ── EDT and the cash read ────────────────────────────────────────────────────

def test_edt_1645_and_1730_are_both_real_times_and_compare_against_a_1715_cash_read():
    saved = date(2026, 10, 15)
    cash = asr._ts_utc(utc_iso(et(2026, 10, 15, 17, 15)))      # the EDT broker read
    early = run(et(2026, 10, 15, 16, 45), saved)
    late = run(et(2026, 10, 15, 17, 30), saved)
    assert early == "2026-10-15T16:45:00-04:00"
    assert late == "2026-10-15T17:30:00-04:00"
    row = lambda iso: {"ts": asr._ts_utc(iso), "et_date": saved}
    assert asr._cutoff_ok(row(early), saved, cash) is True     # seen by the read
    assert asr._cutoff_ok(row(late), saved, cash) is False     # after the read
    # the old anchor sorted BEFORE the read for both, which was the defect
    anchor = et_anchor_iso(saved)
    assert asr._cutoff_ok(row(anchor), saved, cash) is True


def test_est_after_read_fill_sorts_after_a_1615_cash_read():
    saved = date(2026, 12, 10)
    cash = asr._ts_utc(utc_iso(et(2026, 12, 10, 16, 15)))
    out = run(et(2026, 12, 10, 18, 0), saved)
    assert asr._cutoff_ok({"ts": asr._ts_utc(out), "et_date": saved}, saved, cash) is False


def test_dst_week_monday_2027_03_15_is_edt():
    saved = date(2027, 3, 15)
    out = run(et(2027, 3, 15, 17, 0), saved)
    assert out == "2027-03-15T17:00:00-04:00"
    assert run(et(2027, 3, 15, 15, 0), saved) == et_anchor_iso(saved) == "2027-03-15T16:00:00-04:00"
    # the Friday before the change is still EST
    assert run(et(2027, 3, 12, 18, 0), date(2027, 3, 12)) == "2027-03-12T18:00:00-05:00"
    # a Friday 20:30 EST fill belongs to Monday (EDT): anchor, Monday offset
    assert run(et(2027, 3, 12, 20, 30), date(2027, 3, 15)) == "2027-03-15T16:00:00-04:00"


# ── no real time known, or the date is not the fill's session ────────────────

def test_buy_and_sell_are_treated_alike():
    saved = date(2026, 12, 10)
    for action in ("BUY", "SELL"):
        out = run(et(2026, 12, 10, 18, 0), saved, action=action)
        assert out == "2026-12-10T18:00:00-05:00"


def test_placed_basis_keeps_the_anchor_even_with_an_executed_at():
    saved = date(2026, 12, 10)
    assert run(et(2026, 12, 10, 18, 0), saved, basis=fs.BASIS_PLACED) == et_anchor_iso(saved)


def test_old_shape_prefill_without_date_basis_keeps_the_anchor():
    saved = date(2026, 12, 10)
    p = {"executed_at": utc_iso(et(2026, 12, 10, 18, 0)), "trade_date": saved}
    assert fs.broker_traded_at_iso(p, saved) == et_anchor_iso(saved)
    assert fs.broker_traded_at_iso({}, saved) == et_anchor_iso(saved)


@pytest.mark.parametrize("bad", [None, "", "garbage", "2026-12-10", 12345, True,
                                 "2026-12-11T00:00:00Z",       # a padded midnight UTC
                                 object()])
def test_missing_or_garbage_executed_at_keeps_the_anchor(bad):
    saved = date(2026, 12, 10)
    p = {"date_basis": fs.BASIS_EXECUTED, "executed_at": bad}
    assert fs.broker_traded_at_iso(p, saved) == et_anchor_iso(saved)
    assert fs.broker_traded_at_iso({"date_basis": fs.BASIS_EXECUTED}, saved) == et_anchor_iso(saved)


@pytest.mark.parametrize("bad", [None, "garbage", 5, [], ()])
def test_non_dict_prefill_keeps_the_anchor(bad):
    assert fs.broker_traded_at_iso(bad, date(2026, 12, 10)) == et_anchor_iso(date(2026, 12, 10))


def test_owner_pick_that_is_not_the_fill_session_keeps_the_anchor():
    dt = et(2026, 12, 10, 18, 0)                               # a Thursday session fill
    assert run(dt, date(2026, 12, 9)) == et_anchor_iso(date(2026, 12, 9))
    assert run(dt, date(2026, 12, 11)) == et_anchor_iso(date(2026, 12, 11))


def test_saved_date_may_be_an_iso_string_and_the_executed_at_naive_is_read_as_utc():
    p = {"date_basis": fs.BASIS_EXECUTED, "executed_at": "2026-12-10T23:00:00"}   # 18:00 EST
    assert fs.broker_traded_at_iso(p, "2026-12-10") == "2026-12-10T18:00:00-05:00"


def test_microseconds_are_dropped_so_the_shape_matches_the_anchor():
    p = {"date_basis": fs.BASIS_EXECUTED, "executed_at": "2026-12-10T23:00:00.123456Z"}
    out = fs.broker_traded_at_iso(p, date(2026, 12, 10))
    assert _SHAPE.match(out) and _SHAPE.match(et_anchor_iso(date(2026, 12, 10)))


# ── app.py wiring ────────────────────────────────────────────────────────────

_APP = Path(__file__).resolve().parent.parent / "app.py"


def test_app_broker_save_branch_calls_broker_traded_at_iso():
    src = _APP.read_text(encoding="utf-8")
    tree = parse_file_cached(_APP)
    import ast
    hits = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Subscript)
                and isinstance(node.targets[0].slice, ast.Constant)
                and node.targets[0].slice.value == "traded_at"
                and "broker_traded_at_iso" in (source_segment(src, node.value) or "")):
            hits.append(source_segment(src, node.value))
    assert len(hits) == 1
    seg = " ".join(hits[0].split())
    assert seg == "fill_session.broker_traded_at_iso( _broker_prefill, _tj_picked_date)" \
        or seg == "fill_session.broker_traded_at_iso(_broker_prefill, _tj_picked_date)"
    assert "_et_anchor_iso(_tj_picked_date)" not in src


# ── downstream readers of the real after-hours time ──────────────────────────

def _after_hours_traded_at():
    """The 18:00 ET Thursday 2026-12-10 BUY's traded_at, from the prefill path."""
    out = run(et(2026, 12, 10, 18, 0), date(2026, 12, 10))
    assert out == "2026-12-10T18:00:00-05:00"
    return out


def test_after_hours_buy_logged_saturday_belongs_to_fridays_book_not_thursdays():
    import pandas as pd
    trades = pd.DataFrame([{
        "id": 101, "ticker": "ABC", "action": "BUY", "shares": 10, "price": 5.0,
        "traded_at": _after_hours_traded_at(),
    }])
    # both rows were written before the trade was inserted (Saturday, id 101)
    thu = {"snapshot_date": "2026-12-10", "journal_max_trade_id": 100,
           "cash_as_of": utc_iso(et(2026, 12, 10, 16, 15))}
    fri = {"snapshot_date": "2026-12-11", "journal_max_trade_id": 100,
           "cash_as_of": utc_iso(et(2026, 12, 11, 16, 15))}
    assert asr.late_trades(thu, trades).empty        # after Thursday's cash read
    assert list(asr.late_trades(fri, trades)["id"]) == [101]   # inside Friday's book
    # The defect C1 fixed: the same fill stored at the old 16:00 ET anchor sorts
    # before Thursday's 16:15 cash read, so the repair added it to Thursday's book.
    old = trades.assign(traded_at=et_anchor_iso(date(2026, 12, 10)))
    assert list(asr.late_trades(thu, old)["id"]) == [101]


def test_after_hours_row_with_no_typed_time_is_kind_recorded():
    import pandas as pd
    df = pd.DataFrame([{
        "ticker": "ABC", "action": "BUY", "traded_at": _after_hours_traded_at(),
        "notes": "imported", "broker_txn_id": "T1", "fill_time_typed": False,
    }])
    out = trade_time.normalize_traded_at(df)
    assert out["traded_at_time_kind"].iloc[0] == trade_time.KIND_RECORDED
    assert out["traded_at"].iloc[0] == "2026-12-10T18:00:00-05:00"   # not re-anchored


def test_after_hours_recorded_row_vs_sync_reading():
    from stock_analyzer import sync_timing
    ts = _after_hours_traded_at()
    kind = trade_time.KIND_RECORDED
    before = utc_iso(et(2026, 12, 10, 16, 15))
    after = utc_iso(et(2026, 12, 10, 18, 30))
    assert sync_timing.after_sync(ts, kind, before) is None     # same ET date: unknown
    assert sync_timing.after_sync(ts, kind, after) is False     # sync already saw it

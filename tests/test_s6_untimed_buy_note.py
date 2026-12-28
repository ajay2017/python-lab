"""S6 / UntimedFillDoubleCounted: `sync_timing.untimed_buy_note`, the pure decision
behind the confirm-card line shown on a hand-entered BUY with no fill time.

The note fires only when ALL hold: BUY; the time is blank (recorded / placeholder
kind); `after_sync` can't tell (None) with a readable sync; shares and price are
finite positive numbers. Everything else is None, and the helper never raises.
"""
import inspect
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import sync_timing
from stock_analyzer.sync_timing import UNTIMED_BUY_NOTE, untimed_buy_note
from stock_analyzer.trade_time import KIND_FILL, KIND_PLACEHOLDER, KIND_RECORDED

NY = ZoneInfo("America/New_York")


def _et(y, mo, d, h, mi, s=0, us=0):
    return datetime(y, mo, d, h, mi, s, us, tzinfo=NY)


LIVE_REC = _et(2026, 12, 28, 12, 32, 23, 575415)
LIVE_SYNC = _et(2026, 12, 28, 11, 16, 38)
LIVE_LABEL, LIVE_CLOCK = "Mon Dec 28, 11:16 AM ET", "11:16 AM ET"


def _n(sync=LIVE_LABEL, clock=LIVE_CLOCK, usd="$470.00"):
    return UNTIMED_BUY_NOTE.format(usd=usd, sync=sync, sync_time=clock)


NOTE_470 = _n()


def _call(action="BUY", shares=2, price=235.0, traded_at=LIVE_REC,
          kind=KIND_RECORDED, sync_at=LIVE_SYNC, **kw):
    return untimed_buy_note(action, shares, price, traded_at, kind, sync_at, **kw)


def test_live_case_note_with_amount_twice():
    out = _call()
    assert out == NOTE_470
    assert out.count("$470.00") == 2


def test_cleared_by_the_later_save():
    assert _call(sync_at=_et(2026, 12, 28, 16, 17)) is None


def test_recorded_at_exactly_the_sync_time_is_none():
    assert _call(traded_at=LIVE_SYNC) is None


def test_placeholder_same_date_note_and_earlier_date_none():
    ph = _et(2026, 12, 24, 16, 0)
    assert _call(traded_at=ph, kind=KIND_PLACEHOLDER,
                 sync_at=_et(2026, 12, 24, 16, 16)) == _n("Thu Dec 24, 4:16 PM ET", "4:16 PM ET")
    assert _call(traded_at=ph, kind=KIND_PLACEHOLDER,
                 sync_at=_et(2026, 12, 26, 10, 0)) is None


def test_typed_fill_time_is_never_the_untimed_case():
    assert _call(traded_at=_et(2026, 12, 28, 10, 0), kind=KIND_FILL) is None
    assert _call(traded_at=_et(2026, 12, 28, 12, 0), kind=KIND_FILL) is None


def test_recorded_on_a_later_et_date_is_none():
    assert _call(traded_at=_et(2026, 12, 29, 9, 45),
                 sync_at=_et(2026, 12, 28, 16, 17)) is None


def test_sell_is_none():
    assert _call(action="SELL") is None
    assert _call(action="sell") is None


def test_action_is_case_insensitive_and_stripped():
    assert _call(action=" buy ") == NOTE_470


def test_fmt_usd_callable_used_twice():
    out = _call(fmt_usd=lambda x: "$•••")
    assert out == _n(usd="$•••")
    assert out.count("$•••") == 2
    assert "470" not in out


def test_fmt_usd_receives_the_dollars():
    seen = []
    _call(fmt_usd=lambda x: seen.append(x) or "X")
    assert seen and all(v == pytest.approx(470.0) for v in seen)


@pytest.mark.parametrize("shares", [0, -1, float("nan"), float("inf"), True, "2", None])
def test_junk_shares_none(shares):
    assert _call(shares=shares) is None


@pytest.mark.parametrize("price", [0, -1, float("nan"), float("inf"), True, "235", None])
def test_junk_price_none(price):
    assert _call(price=price) is None


@pytest.mark.parametrize("traded_at", [None, "x", datetime(2026, 12, 28, 12, 32)])
def test_junk_traded_at_none(traded_at):
    # naive reads as UTC (12:32 UTC = 07:32 ET, before the 11:16 ET sync) -> False
    assert _call(traded_at=traded_at) is None


@pytest.mark.parametrize("sync_at", [None, "x", float("nan")])
def test_unreadable_sync_is_not_the_untimed_case(sync_at):
    assert _call(sync_at=sync_at) is None


@pytest.mark.parametrize("kind", ["weird", "", 5])
def test_unrecognised_kind_none(kind):
    assert _call(kind=kind) is None


def test_missing_kind_reads_as_fill_so_none():
    assert _call(kind=None) is None


def test_never_raises_on_hostile_inputs():
    class Boom:
        def __float__(self):
            raise RuntimeError("boom")

        def __gt__(self, other):
            raise RuntimeError("boom")

    for args in [(Boom(), 2, 235.0, LIVE_REC, KIND_RECORDED, LIVE_SYNC),
                 ("BUY", Boom(), 235.0, LIVE_REC, KIND_RECORDED, LIVE_SYNC),
                 ("BUY", 2, Boom(), LIVE_REC, KIND_RECORDED, LIVE_SYNC),
                 ("BUY", 2, 235.0, Boom(), KIND_RECORDED, LIVE_SYNC),
                 ("BUY", 2, 235.0, LIVE_REC, Boom(), LIVE_SYNC),
                 ("BUY", 2, 235.0, LIVE_REC, KIND_RECORDED, Boom())]:
        assert untimed_buy_note(*args) is None
    assert _call(fmt_usd=lambda x: 1 / 0) is None


def test_dst_monday_note():
    # Mon 2027-03-15 (the first Monday after the Mar 14 spring-forward).
    assert _call(traded_at=_et(2027, 3, 15, 13, 30),
                 sync_at=_et(2027, 3, 15, 11, 16)) == _n("Mon Mar 15, 11:16 AM ET", "11:16 AM ET")


def test_half_day_note():
    assert _call(traded_at=_et(2026, 11, 27, 13, 30),
                 sync_at=_et(2026, 11, 27, 11, 16)) == _n("Fri Nov 27, 11:16 AM ET", "11:16 AM ET")


def test_no_literal_figures_in_the_function_source():
    src = inspect.getsource(untimed_buy_note)
    assert not re.search(r"\$\s*\d", src)          # no literal dollar figure
    assert not re.search(r"\d\.\d+\s*[x×]", src)   # no leverage figure like 2.5x
    assert "2.25" not in src and "2.5" not in src


def test_note_text_is_the_owner_wording():
    # Owner Q1, 2026-12-28 ~17:20 ET (lane A adversarial pass, c:/tmp/s6_handoff/adversarial_lane_a.md).
    assert UNTIMED_BUY_NOTE == (
        "This buy has no fill time, so until the next broker sync the app counts it as made after "
        "Robinhood's {sync} sync: new-buy sizes and the leverage limit take its {usd} as not yet paid "
        "from that sync's cash. If Robinhood shows it filled at or before {sync_time}, press Cancel and "
        "type that fill time: the app then counts the {usd} as already paid.")


def test_live_case_renders_the_owner_example_exactly():
    assert _call() == (
        "This buy has no fill time, so until the next broker sync the app counts it as made after "
        "Robinhood's Mon Dec 28, 11:16 AM ET sync: new-buy sizes and the leverage limit take its "
        "$470.00 as not yet paid from that sync's cash. If Robinhood shows it filled at or before "
        "11:16 AM ET, press Cancel and type that fill time: the app then counts the $470.00 as "
        "already paid.")


def test_module_stays_clockless():
    src = inspect.getsource(sync_timing)
    assert "now_et" not in src and "datetime.now" not in src and "utcnow" not in src


# ── Reviewer follow-ups (2026-12-28): the entry wrapper, the cash-check
#    cross-check, a naive sync time and the ET/UTC date boundary. ──────────────

from datetime import date  # noqa: E402

import pandas as pd  # noqa: E402

from stock_analyzer import daily_budget  # noqa: E402
from stock_analyzer.sync_timing import untimed_buy_note_for_entry  # noqa: E402
from stock_analyzer.trade_entry_checks import resolve_traded_at  # noqa: E402
from stock_analyzer.market_time import et_anchor_iso  # noqa: E402
from stock_analyzer.trade_time import normalize_traded_at  # noqa: E402

PAST_ANCHOR = resolve_traded_at(date(2026, 12, 23), None, LIVE_REC)  # 16:00 ET anchor


def test_wrapper_live_case_today_blank_time():
    stored = resolve_traded_at(date(2026, 12, 28), None, LIVE_REC)
    assert untimed_buy_note_for_entry("BUY", 2, 235.0, stored, False, LIVE_SYNC) == NOTE_470


def test_wrapper_past_date_blank_entry_reads_placeholder_and_fires():
    # A blank past-date entry is stored at the 16:00 ET anchor. Against that day's
    # 16:17 broker sync, a hand mapping to "recorded" (an upper bound) reads 16:00
    # as certainly before the sync and hides the line, while the loader reads it
    # as "placeholder" (UNKNOWN on the sync's own ET date) and the cash check
    # subtracts it: the silent miss the wrapper exists to prevent.
    sync_same_day = _et(2026, 12, 23, 16, 17, 2)
    assert untimed_buy_note_for_entry("BUY", 2, 235.0, PAST_ANCHOR, False,
                                      sync_same_day) == _n("Wed Dec 23, 4:17 PM ET", "4:17 PM ET")
    assert _call(traded_at=PAST_ANCHOR, kind=KIND_RECORDED, sync_at=sync_same_day) is None


def test_wrapper_typed_time_and_later_sync_none():
    typed = resolve_traded_at(date(2026, 12, 28), __import__("datetime").time(12, 0), LIVE_REC)
    assert untimed_buy_note_for_entry("BUY", 2, 235.0, typed, True, LIVE_SYNC) is None
    # A blank past-date entry against a later day's sync: certainly in it.
    assert untimed_buy_note_for_entry("BUY", 2, 235.0, PAST_ANCHOR, False, LIVE_SYNC) is None


@pytest.mark.parametrize("bad", [None, "not a time", float("nan")])
def test_wrapper_unreadable_time_none(bad):
    assert untimed_buy_note_for_entry("BUY", 2, 235.0, bad, False, LIVE_SYNC) is None


def test_wrapper_never_raises():
    assert untimed_buy_note_for_entry(object(), object(), object(), object(),
                                      object(), object()) is None


def test_naive_sync_read_as_utc():
    # 16:16:38 naive = 11:16:38 ET (before the 12:32 record): can't tell -> note.
    assert _call(sync_at=datetime(2026, 12, 28, 16, 16, 38)) == NOTE_470
    # 18:00 naive = 13:00 ET (after the record, an upper bound): certainly in -> None.
    assert _call(sync_at=datetime(2026, 12, 28, 18, 0)) is None


def test_et_utc_date_boundary_placeholder_vs_evening_sync():
    # 20:30 ET on 12-28 is 01:30 UTC on 12-29: the sync's ET date is still 12-28,
    # so a 12-28 placeholder is UNKNOWN against it, not "certainly before".
    anchor = et_anchor_iso(date(2026, 12, 28))  # what a blank past-date entry stores
    evening = _et(2026, 12, 28, 20, 30)
    assert untimed_buy_note_for_entry("BUY", 2, 235.0, anchor, False, evening) == \
        _n("Mon Dec 28, 8:30 PM ET", "8:30 PM ET")


_CROSS = [
    # (stored traded_at, fill_time_typed, sync_at)
    (LIVE_REC.isoformat(), False, LIVE_SYNC),                            # live MRNA case
    (LIVE_REC.isoformat(), False, _et(2026, 12, 28, 16, 17)),            # record before sync
    (LIVE_REC.isoformat(), False, _et(2026, 12, 27, 16, 17)),            # sync a day earlier
    (LIVE_REC.isoformat(), True, LIVE_SYNC),                             # typed fill after sync
    (LIVE_REC.isoformat(), True, _et(2026, 12, 28, 16, 17)),             # typed fill before sync
    (PAST_ANCHOR, False, _et(2026, 12, 23, 11, 16)),                     # placeholder, same day
    (PAST_ANCHOR, False, _et(2026, 12, 23, 16, 17)),                     # placeholder vs 16:17 sync
    (PAST_ANCHOR, False, LIVE_SYNC),                                     # placeholder, later sync
    (PAST_ANCHOR, False, _et(2026, 12, 22, 16, 17)),                     # placeholder, earlier sync
    (PAST_ANCHOR, False, _et(2026, 12, 23, 20, 30)),                     # ET/UTC boundary
]


@pytest.mark.parametrize("traded_at,typed,sync", _CROSS)
def test_note_fires_iff_cash_check_counts_it_unknown(traded_at, typed, sync):
    """The line must show exactly when `daily_budget.trades_after_split` puts the
    buy in `unknown_buy` (the subtract the sentence describes), never otherwise."""
    df = normalize_traded_at(pd.DataFrame([{
        "ticker": "MRNA", "action": "BUY", "shares": 2.0, "price": 235.0,
        "traded_at": traded_at, "fill_time_typed": typed,
        "notes": None, "broker_txn_id": None,
    }]))
    split = daily_budget.trades_after_split(df, None, sync)
    assert split is not None
    counted_unknown = split["unknown_buy"] == pytest.approx(470.0)
    assert split["unknown_buy"] in (0.0, pytest.approx(470.0))
    note = untimed_buy_note_for_entry("BUY", 2.0, 235.0, traded_at, typed, sync)
    assert (note is not None) == counted_unknown


# ── Owner Q1 (2026-12-28 ~17:20): provenance passed through, and the "type that fill
#    time" promise holds at the sync minute boundary. ─────────────────────────────

def test_wrapper_passes_provenance_c2b_typed_19_est_no_note():
    # A C2b-linked hand entry (broker_txn_id set) with a typed 19:00 EST fill = 00:00Z.
    # With TypedFillReanchoredNextDay fixed, the loader keeps it a "fill": no note, and
    # the cash check doesn't count it UNKNOWN either.
    typed = "2026-12-28T19:00:00-05:00"
    sync = _et(2026, 12, 28, 16, 17)
    assert untimed_buy_note_for_entry("BUY", 2, 235.0, typed, True, sync,
                                      broker_txn_id="rh-1", notes="n") is None
    df = normalize_traded_at(pd.DataFrame([{
        "ticker": "MRNA", "action": "BUY", "shares": 2.0, "price": 235.0,
        "traded_at": typed, "fill_time_typed": True, "notes": "n", "broker_txn_id": "rh-1"}]))
    split = daily_budget.trades_after_split(df, None, sync)
    assert split["unknown_buy"] == 0.0 and split["buy"] == pytest.approx(470.0)


@pytest.mark.parametrize("hh,mm,counted_paid", [(11, 16, True), (11, 17, False)])
def test_typing_the_shown_minute_counts_it_paid(hh, mm, counted_paid):
    """The note says "at or before 11:16 AM ET" for an 11:16:38 cut. Typing 11:16
    (the form stores :00) must count the buy as already paid (not in either after
    bucket); typing 11:17 must count it after the sync (certain `buy`)."""
    typed = resolve_traded_at(date(2026, 12, 28), __import__("datetime").time(hh, mm), LIVE_REC)
    df = normalize_traded_at(pd.DataFrame([{
        "ticker": "MRNA", "action": "BUY", "shares": 2.0, "price": 235.0,
        "traded_at": typed, "fill_time_typed": True, "notes": None, "broker_txn_id": None}]))
    split = daily_budget.trades_after_split(df, None, LIVE_SYNC)
    assert split["unknown_buy"] == 0.0
    assert (split["buy"] == 0.0) is counted_paid
    assert untimed_buy_note_for_entry("BUY", 2, 235.0, typed, True, LIVE_SYNC) is None
    assert LIVE_CLOCK in NOTE_470


def test_unreadable_sync_label_gives_none(monkeypatch):
    import stock_analyzer.cash_as_of as cao
    monkeypatch.setattr(cao, "floor_text", lambda _v: "an unknown time")
    assert _call() is None

"""R5 C2 (MismatchBuyDay): a position bought TODAY whose journal disagrees with the
broker share count (status "mismatch") gets a stop set from today's fill.

Before: `episode_from_journal` dropped the replay's start on a mismatch, so the ok-path
buy-day gate never fired and the stop was the prior close minus 3 ATR, which sits ABOVE a
fill that gapped down more than about 1 ATR below that close (a false "Sell all" on the
buy day). Now the mismatch episode also carries `journal_start`, `journal_first_buy_price`
and `journal_split_ratio` (never `start`), and `_one` lowers the stop to
min(prior-close stop, fill / ratio - ATR_STOP_MULT x entry-anchor ATR) when the journal's
start is today (`>= as_of`, the ok path's comparison) and the holdings average cost is
within HELD_STOP_FILL_TOL_PCT of the fill. The invariant (property-tested on a grid): the
new stop is never above the stop the old code returned. Synthetic frames, no network, no DB."""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import constants as C
from stock_analyzer import held_stop as hs
from stock_analyzer import held_stop_carry as hc
from stock_analyzer import held_stop_wiring as hw
from stock_analyzer import stop_breach_timing as sbt
from tests.test_held_stop_carry import frame_from, make_row, steps_closes, trading_days

T = "AAA"
END = date(2026, 9, 30)            # Wed: the last completed session of a Thursday visit
AS_OF = date(2026, 10, 1)          # Thu
NEW_KEYS = ("journal_start", "journal_first_buy_price", "journal_split_ratio")
TOL = float(C.HELD_STOP_FILL_TOL_PCT)
MULT_I = float(C.ATR_STOP_MULT)
MULT_P = max(float(C.ATR_STOP_MULT), float(C.HELD_TRAIL_ATR_MULT))
STALE = "so this stop is built from old data."


@pytest.fixture(autouse=True)
def early_trail(monkeypatch):
    monkeypatch.setattr(C, "HELD_TRAIL_START", "2025-01-01")


# ── builders ─────────────────────────────────────────────────────────────────
def make_frame(end=END, n=80, half=1.0, start=200.0):
    """A name falling 1 a day: with half=1 every true range is 2.0 (ATR 2.0 exactly),
    so the prior-close stop is Close - 6."""
    days = trading_days(end, n)
    return frame_from(days, steps_closes([-1.0] * (n - 1), start=start), half_range=half), days


def last_close(frame):
    return float(frame["Close"].iloc[-1])


def with_today(frame, as_of, *, low, high, close):
    row = pd.DataFrame({"Open": [close], "High": [high], "Low": [low], "Close": [close]},
                       index=[pd.Timestamp(as_of)])
    return pd.concat([frame, row])


def buy(fill, when, shares=5.0, hhmm="15:00:00", day_shift=0):
    """One BUY row (journal nets `shares`; holdings show 10, so the journal mismatches).
    `when` an ISO date; the timestamp is UTC."""
    return pd.DataFrame([{"id": 1, "ticker": T, "action": "BUY", "shares": shares,
                          "price": fill, "traded_at": f"{when}T{hhmm}+00:00"}])


def hold(avg):
    return [{"Ticker": T, "Shares": 10, "Shares Exact": 10.0, "Avg Cost ($)": avg}]


def build(frame, as_of, trades, avg, *, carry=None, held=None):
    return hw.build_held_stops(
        hold(avg), {} if held is None else held, trades, as_of,
        fetch_history=lambda t, p: frame, floors={},
        carry={} if carry is None else carry)[T]


def baseline(monkeypatch, fn):
    """What today's code (before C2) returns: the same run with the three new episode
    keys removed, so `_one` sees exactly the old episode."""
    orig = hs.episode_from_journal

    def strip(*a, **k):
        return {kk: v for kk, v in orig(*a, **k).items() if kk not in NEW_KEYS}
    with monkeypatch.context() as mp:
        mp.setattr(hs, "episode_from_journal", strip)
        return fn()


def entry_atr(frame, as_of, start):
    return hs.entry_anchor_atr(hs.completed_bars(frame, as_of), start, C.HELD_STOP_WARMUP_BARS)


def fill_stop(frame, as_of, fill, ratio=1.0, start=None):
    return round(fill / ratio - MULT_I * entry_atr(frame, as_of, start or as_of), 2)


def prior_stop(frame, as_of):
    return round(last_close(frame) - MULT_P * 2.0, 2)       # the ATR-2.0 frame


# ── the journal episode ──────────────────────────────────────────────────────
def test_mismatch_episode_carries_the_journal_replay_under_new_names_only():
    ep = hs.episode_from_journal(T, buy(123.45, "2026-10-01"), 10.0,
                                 shares_tol=float(C.HELD_STOP_SHARES_TOL))
    assert ep["status"] == "mismatch"
    assert ep["journal_start"] == date(2026, 10, 1)
    assert ep["journal_first_buy_price"] == pytest.approx(123.45)
    assert ep["journal_split_ratio"] == 1.0
    # `start` / `first_buy_price` stay unset: held_stop_floor and _episode_view read them
    assert ep["start"] is None and ep["first_buy_price"] is None and ep["split_ratio"] == 1.0


def test_mismatch_episode_split_ratio_comes_from_the_replay():
    rows = pd.DataFrame([
        {"id": 1, "ticker": T, "action": "BUY", "shares": 5.0, "price": 200.0,
         "traded_at": "2026-10-01T14:00:00+00:00"},
        {"id": 2, "ticker": T, "action": "SPLIT", "shares": 10.0, "price": 0.0,
         "traded_at": "2026-10-01T15:00:00+00:00"}])
    ep = hs.episode_from_journal(T, rows, 12.0, shares_tol=float(C.HELD_STOP_SHARES_TOL))
    assert ep["status"] == "mismatch" and ep["journal_split_ratio"] == pytest.approx(2.0)
    assert ep["journal_first_buy_price"] == pytest.approx(200.0)


def test_episode_view_and_floor_inputs_are_unchanged_on_a_mismatch(monkeypatch):
    frame, _ = make_frame()
    fill = last_close(frame) - 10.0
    trades = buy(fill, AS_OF.isoformat())
    ep = hs.episode_from_journal(T, trades, 10.0, shares_tol=float(C.HELD_STOP_SHARES_TOL))
    assert hw._episode_view(ep) is None and ep.get("start") is None
    new = build(frame, AS_OF, trades, fill)
    old = baseline(monkeypatch, lambda: build(frame, AS_OF, trades, fill))
    assert new["stop"] < old["stop"]                    # the branch really fired
    for k in ("episode", "stop_set_on", "last_session", "last_close", "avg_cost",
              "episode_status", "episode_reason", "basis", "degraded", "buy_day"):
        assert new[k] == old[k], k
    # the floor read nothing new: same state and reason; it only echoes the stop it saw
    assert {k: v for k, v in new["floor"].items() if k != "computed"} == \
           {k: v for k, v in old["floor"].items() if k != "computed"}
    assert new["floor"]["computed"] == new["stop"] and old["floor"]["computed"] == old["stop"]
    assert new["episode"] is None and new["episode_status"] == "mismatch"


# ── the stop ─────────────────────────────────────────────────────────────────
def test_gap_down_buy_day_stop_is_set_from_the_fill(monkeypatch):
    frame, _ = make_frame()
    L = last_close(frame)
    fill = L - 10.0                                     # a 5 ATR gap-down
    trades = buy(fill, AS_OF.isoformat())
    r = build(frame, AS_OF, trades, fill)
    old = baseline(monkeypatch, lambda: build(frame, AS_OF, trades, fill))
    assert entry_atr(frame, AS_OF, AS_OF) == pytest.approx(2.0)
    assert old["stop"] == pytest.approx(L - 6.0) and old["stop"] > fill       # the bug
    assert r["stop"] == pytest.approx(fill - 4.0) == fill_stop(frame, AS_OF, fill)
    assert r["stop"] < fill
    assert r["basis"] == "prior_session" and r["binding"] == "entry"
    assert r["label"] == hw.LABEL_ENTRY and r["since"] == AS_OF and r["degraded"]
    assert r["components"]["entry"] == r["stop"]
    assert r["episode_status"] == "mismatch"
    note = r["note"]
    assert "Bought today" in note and f"\\${fill:.2f}" in note and f"\\${r['stop']:.2f}" in note
    assert "episode" not in note.lower() and "mismatch" not in note.lower()
    assert "which would sit above your fill." in note   # the prior stop is above the fill here


def test_fill_between_the_two_legs_says_the_prior_stop_applies_not_that_it_sits_above():
    frame, _ = make_frame()
    L = last_close(frame)
    fill = L - 4.0                                      # ATR 2.0: fill leg L-8 < prior L-6 < fill
    trades = buy(fill, AS_OF.isoformat())
    r = build(frame, AS_OF, trades, fill)
    assert r["binding"] == "entry" and r["stop"] == pytest.approx(fill - 4.0)
    assert r["stop"] == pytest.approx(L - 8.0) and L - 8.0 < L - 6.0 < fill
    note = r["note"]
    assert "so it applies." in note and "would sit above" not in note
    assert "It does not trail and is rebuilt each session." in note


def test_fill_above_the_prior_close_leg_keeps_the_prior_stop_but_dates_it_today(monkeypatch):
    frame, _ = make_frame()
    L = last_close(frame)
    fill = L + 3.0                                      # gap up: fill leg L-1 > prior leg L-6
    trades = buy(fill, AS_OF.isoformat())
    r = build(frame, AS_OF, trades, fill)
    old = baseline(monkeypatch, lambda: build(frame, AS_OF, trades, fill))
    assert r["stop"] == old["stop"] == pytest.approx(L - 6.0)
    assert r["binding"] == "prior_session" and r["label"] == hw.LABEL_PRIOR
    assert old["since"] is None and r["since"] == AS_OF
    assert "Bought today" in r["note"]


def test_a_stale_frame_keeps_the_dated_prefix_in_front_of_the_buy_day_note():
    frame, _ = make_frame(end=date(2026, 9, 28))        # Mon: stale for a Thu visit
    fill = last_close(frame) - 10.0
    r = build(frame, AS_OF, buy(fill, AS_OF.isoformat()), fill)
    assert r["note"].startswith("The price history ends on 2026-09-28, " + STALE)
    assert "Bought today" in r["note"] and r["stop"] == pytest.approx(fill - 4.0)


# ── when it must NOT fire ────────────────────────────────────────────────────
def test_e_plus_one_is_unchanged(monkeypatch):
    frame, _ = make_frame()
    fill = last_close(frame) - 10.0
    trades = buy(fill, END.isoformat())                 # bought the session before the visit
    r = build(frame, AS_OF, trades, fill)
    old = baseline(monkeypatch, lambda: build(frame, AS_OF, trades, fill))
    assert r == old and r["since"] is None and r["stop"] == pytest.approx(last_close(frame) - 6.0)


def test_the_journals_status_must_be_mismatch():
    # the journal agrees with the broker (ok path): the existing buy-day gate, not this branch
    frame, _ = make_frame()
    fill = last_close(frame) - 10.0
    trades = buy(fill, AS_OF.isoformat(), shares=10.0)
    r = build(frame, AS_OF, trades, fill)
    assert r["episode_status"] == "ok" and r["buy_day_path"] is True


@pytest.mark.parametrize("phase", ["pre_open", "in_session", "after_close"])
def test_time_of_day_never_changes_the_buy_day_stop(phase):
    frame, _ = make_frame()
    L = last_close(frame)
    fill = L - 10.0
    if phase == "in_session":                           # today's partial bar: never completed
        frame = with_today(frame, AS_OF, low=fill - 1, high=L, close=fill + 0.5)
    elif phase == "after_close":
        frame = with_today(frame, AS_OF, low=fill - 3, high=L - 1, close=fill - 2)
    r = build(frame, AS_OF, buy(fill, AS_OF.isoformat()), fill)
    assert r["stop"] == pytest.approx(fill - 4.0) and r["since"] == AS_OF
    assert r["last_session"] == END


@pytest.mark.parametrize("phase", ["pre_open", "in_session", "after_close"])
def test_e_plus_one_is_unchanged_at_every_clock(phase, monkeypatch):
    frame, _ = make_frame(end=AS_OF)                    # visit on Fri 10-02, bought Thu 10-01
    visit = date(2026, 10, 2)
    fill = last_close(frame) - 10.0
    if phase == "in_session":
        frame = with_today(frame, visit, low=fill - 1, high=fill + 5, close=fill + 1)
    elif phase == "after_close":
        frame = with_today(frame, visit, low=fill - 3, high=fill + 6, close=fill - 2)
    trades = buy(fill, AS_OF.isoformat())
    r = build(frame, visit, trades, fill)
    old = baseline(monkeypatch, lambda: build(frame, visit, trades, fill))
    assert r == old and r["since"] is None


def test_saturday_dated_trade_counts_on_that_saturday_and_not_on_monday():
    sat, mon = date(2026, 10, 3), date(2026, 10, 5)
    frame, _ = make_frame(end=date(2026, 10, 2))        # Friday is the last session
    fill = last_close(frame) - 10.0
    trades = buy(fill, sat.isoformat())
    on_sat = build(frame, sat, trades, fill)
    assert on_sat["since"] == sat and on_sat["stop"] == pytest.approx(fill - 4.0)
    on_mon = build(frame, mon, trades, fill)
    assert on_mon["since"] is None and on_mon["stop"] == pytest.approx(last_close(frame) - 6.0)


def test_holiday_dated_trade_counts_on_the_holiday_and_not_the_next_day():
    thanks, fri = date(2026, 11, 26), date(2026, 11, 27)
    frame, _ = make_frame(end=date(2026, 11, 25))
    fill = last_close(frame) - 10.0
    trades = buy(fill, thanks.isoformat())
    on_holiday = build(frame, thanks, trades, fill)
    assert on_holiday["since"] == thanks and on_holiday["stop"] == pytest.approx(fill - 4.0)
    after = build(frame, fri, trades, fill)
    assert after["since"] is None and after["stop"] == pytest.approx(last_close(frame) - 6.0)


def test_late_log_with_the_true_date_is_not_taken(monkeypatch):
    frame, _ = make_frame()
    fill = last_close(frame) - 10.0
    trades = buy(fill, "2026-09-25")                    # logged today, dated when it happened
    r = build(frame, AS_OF, trades, fill)
    old = baseline(monkeypatch, lambda: build(frame, AS_OF, trades, fill))
    assert r == old and r["since"] is None


def test_late_log_with_todays_date_is_taken_and_only_lowers(monkeypatch):
    frame, _ = make_frame()
    L = last_close(frame)
    for fill in (L + 1.0, L - 0.5, L - 3.0, L - 12.0):  # the real fill was last week's price
        trades = buy(fill, AS_OF.isoformat())
        r = build(frame, AS_OF, trades, fill)
        old = baseline(monkeypatch, lambda: build(frame, AS_OF, trades, fill))
        assert r["stop"] <= old["stop"]
        assert r["stop"] == pytest.approx(min(L - 6.0, fill - 4.0))


@pytest.mark.parametrize("traded_at, start", [
    ("2026-11-02T04:30:00+00:00", date(2026, 11, 1)),    # 23:30 EST on the DST-end day
    ("2026-10-31T03:30:00+00:00", date(2026, 10, 30)),   # 23:30 EDT the day before
])
def test_a_late_evening_fill_keeps_its_et_date(traded_at, start):
    frame, _ = make_frame(end=date(2026, 10, 29))
    fill = last_close(frame) - 10.0
    trades = pd.DataFrame([{"id": 1, "ticker": T, "action": "BUY", "shares": 5.0,
                            "price": fill, "traded_at": traded_at}])
    ep = hs.episode_from_journal(T, trades, 10.0, shares_tol=float(C.HELD_STOP_SHARES_TOL))
    assert ep["journal_start"] == start                  # not the UTC date
    r = build(frame, start, trades, fill)
    assert r["since"] == start and r["stop"] == pytest.approx(fill - 4.0)
    nxt = build(frame, date.fromordinal(start.toordinal() + 3), trades, fill)
    assert nxt["since"] is None


# ── the average-cost tolerance ───────────────────────────────────────────────
@pytest.mark.parametrize("avg, taken", [
    (100.0, True), (102.0, True), (98.0, True),          # exactly at the tolerance passes
    (102.01, False), (97.99, False),                     # just past it fails
])
def test_avg_cost_tolerance_boundary(avg, taken):
    assert TOL == 2.0
    frame, _ = make_frame()                              # last close ~121, so a fill of 100 gaps down
    trades = buy(100.0, AS_OF.isoformat())
    r = build(frame, AS_OF, trades, avg)
    if taken:
        assert r["since"] == AS_OF and r["stop"] == pytest.approx(100.0 - 4.0)
    else:
        assert r["since"] is None and r["stop"] == pytest.approx(last_close(frame) - 6.0)


def test_the_tolerance_compares_to_the_split_adjusted_fill():
    frame, _ = make_frame()
    rows = pd.DataFrame([
        {"id": 1, "ticker": T, "action": "BUY", "shares": 5.0, "price": 200.0,
         "traded_at": f"{AS_OF.isoformat()}T14:00:00+00:00"},
        {"id": 2, "ticker": T, "action": "SPLIT", "shares": 10.0, "price": 0.0,
         "traded_at": f"{AS_OF.isoformat()}T15:00:00+00:00"}])
    h = hold(100.0)
    h[0]["Shares"], h[0]["Shares Exact"] = 12, 12.0      # journal nets 10, holdings show 12
    r = hw.build_held_stops(h, {}, rows, AS_OF, fetch_history=lambda t, p: frame,
                            floors={}, carry={})[T]
    assert r["stop"] == pytest.approx(100.0 - 4.0) and r["since"] == AS_OF   # 200 / 2 = 100
    h[0]["Avg Cost ($)"] = 200.0                          # the raw, unadjusted fill: not within tol
    r2 = hw.build_held_stops(h, {}, rows, AS_OF, fetch_history=lambda t, p: frame,
                             floors={}, carry={})[T]
    assert r2["since"] is None and r2["stop"] == pytest.approx(last_close(frame) - 6.0)


# ── carry ────────────────────────────────────────────────────────────────────
def _saved_row(frame, days, avg, stop):
    return make_row(frame, days + [AS_OF], len(days), stop=stop, avg_cost=avg,
                    journal_buy_count=1, journal_buy_max_id=1)


def test_entry_binding_is_never_carried_or_written():
    frame, days = make_frame()
    L = last_close(frame)
    fill = L - 10.0
    trades = buy(fill, AS_OF.isoformat())
    row = _saved_row(frame, days, fill, round(L - 1.0, 2))     # a saved stop far above
    r = build(frame, AS_OF, trades, fill, carry={T: row})
    assert r["binding"] == "entry" and r["carry"]["state"] == hc.NA
    assert r["stop"] == pytest.approx(fill - 4.0)               # the saved row cannot raise it
    assert hc.rows_to_write({T: r}, AS_OF, journal_sigs={T: hc.journal_buy_sig(trades, T)},
                            avg_costs={T: fill}, prior_rows={}, session_closes={T: fill},
                            journal_readable=True, carry_readable=True) == []


def test_prior_session_binding_is_carried_as_today():
    frame, days = make_frame()
    L = last_close(frame)
    fill = L + 3.0
    trades = buy(fill, AS_OF.isoformat())
    assert build(frame, AS_OF, trades, fill, carry={})["carry"]["state"] == hc.NONE
    row = _saved_row(frame, days, fill, round(L - 1.0, 2))
    r = build(frame, AS_OF, trades, fill, carry={T: row})
    assert r["binding"] == "prior_session" or r["carry"]["state"] == hc.APPLIED
    assert r["carry"]["state"] == hc.APPLIED and r["stop"] == row["stop"]
    assert r["since"] == AS_OF and r["label"] == hw.LABEL_CARRIED


# ── breach timing ────────────────────────────────────────────────────────────
def test_breach_cause_is_intraday_on_the_buy_day(monkeypatch):
    frame, _ = make_frame()
    L = last_close(frame)
    fill = L - 10.0
    trades = buy(fill, AS_OF.isoformat())

    def cause(res):
        return sbt.breach_cause(
            stop=res["stop"], last_close=res["last_close"], last_session=res["last_session"],
            expected_session=END, stop_type="Auto", auto_stop=res["stop"], manual_set_at=None,
            stop_since=res["since"], today=AS_OF, stop_basis=res["basis"], carried=None)["cause"]
    new = build(frame, AS_OF, trades, fill)
    old = baseline(monkeypatch, lambda: build(frame, AS_OF, trades, fill))
    assert new["since"] == AS_OF and cause(new) == sbt.INTRADAY
    assert cause(old) == sbt.UNKNOWN                    # the bug: "Sell all now if ..." all day
    now_et = pd.Timestamp("2026-10-01 11:00", tz="America/New_York").to_pydatetime()
    d = sbt.decide(now_et, stop=new["stop"], last_close=new["last_close"],
                   last_session=new["last_session"], stop_type="Auto", auto_stop=new["stop"],
                   stop_since=new["since"], stop_basis=new["basis"], carried=None)
    assert d["when"] == sbt.WATCH_CLOSE


# ── fall-through and the invariant ───────────────────────────────────────────
def test_an_exception_in_the_branch_falls_through_to_todays_result(monkeypatch):
    frame, _ = make_frame()
    fill = last_close(frame) - 10.0
    trades = buy(fill, AS_OF.isoformat())
    old = baseline(monkeypatch, lambda: build(frame, AS_OF, trades, fill))

    def boom(*a, **k):
        raise RuntimeError("atr blew up")
    with monkeypatch.context() as mp:
        mp.setattr(hs, "entry_anchor_atr", boom)
        r = build(frame, AS_OF, trades, fill)
    assert r == old and r["since"] is None and r["stop"] == pytest.approx(last_close(frame) - 6.0)


def test_junk_journal_values_fall_through_too(monkeypatch):
    frame, _ = make_frame()
    fill = last_close(frame) - 10.0
    trades = buy(fill, AS_OF.isoformat())
    orig = hs.episode_from_journal
    old = baseline(monkeypatch, lambda: build(frame, AS_OF, trades, fill))
    for junk in ({"journal_first_buy_price": "x"}, {"journal_first_buy_price": None},
                 {"journal_split_ratio": 0.0}, {"journal_start": "not a date"}):
        with monkeypatch.context() as mp:
            mp.setattr(hs, "episode_from_journal", lambda *a, _j=junk, **k: {**orig(*a, **k), **_j})
            assert build(frame, AS_OF, trades, fill) == old, junk


def test_invariant_new_stop_is_never_above_todays_stop_on_a_grid():
    """For every gap / fill / ATR / average-cost combination: the stop with the branch is
    <= the stop the old code returns, equals it when the branch does not apply, and equals
    min(prior-close stop, fill - ATR_STOP_MULT x ATR) when it does."""
    rng = np.random.default_rng(7)
    pol = hw._policy()
    lowered = equal_in_tol = outside_tol = 0
    cases = 0
    for half in (1.0, 2.0, 4.0):                         # ATR 2 / 4 / 8
        n = 80
        days = trading_days(END, n)
        steps = rng.choice([-1.0, 1.0], size=n - 1)
        frame = frame_from(days, steps_closes(steps, start=300.0), half_range=half)
        L = last_close(frame)
        atr_last = hs.entry_anchor_atr(hs.completed_bars(frame, AS_OF), AS_OF,
                                       C.HELD_STOP_WARMUP_BARS)
        for k in range(-12, 5):                          # fill = last close + k ATR (gap down / up)
            fill = round(L + k * atr_last, 2)
            if fill <= 0:
                continue
            for d in (0.0, 0.0199, 0.02, 0.0201, -0.0199, -0.0201, 0.06):
                avg = round(fill * (1 + d), 4)
                ep_old = hs.episode_from_journal(T, buy(fill, AS_OF.isoformat()), 10.0,
                                                 shares_tol=float(C.HELD_STOP_SHARES_TOL))
                for kk in NEW_KEYS:
                    ep_old.pop(kk, None)
                old = hs.compute_held_stop(frame, ep_old, avg, AS_OF, **pol)["stop"]
                new = build(frame, AS_OF, buy(fill, AS_OF.isoformat()), avg)["stop"]
                cases += 1
                assert new <= old + 1e-9, (half, k, d, new, old)
                in_tol = abs(avg - fill) <= fill * TOL / 100.0
                fs = round(fill - MULT_I * atr_last, 2)
                if in_tol and fs > 0:
                    assert new == pytest.approx(min(old, fs)), (half, k, d)
                    lowered += new < old - 1e-9
                    equal_in_tol += abs(new - old) <= 1e-9
                else:
                    assert new == pytest.approx(old), (half, k, d)
                    outside_tol += 1
    assert cases > 250 and lowered > 20 and equal_in_tol > 20 and outside_tol > 20


# ── C1 follow-up: the stale group mirrors the fresh group ────────────────────
def walk(n, seed, end):
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.015, n)))
    idx = pd.bdate_range(end=end, periods=n)
    return pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99,
                         "Close": close}, index=idx)


def test_stale_too_short_1y_and_stale_usable_bundle_uses_the_bundle_with_its_prefix():
    as_of = date(2026, 10, 30)                           # previous session Thu 10-29
    short = walk(8, 1, "2026-10-26")                     # stale AND under HELD_STOP_MIN_BARS
    bundle = walk(130, 5, "2026-10-27")                  # stale but usable
    held = {T: {"df": bundle}}

    def run(frame_1y, held_data):
        def fetch(t, p):
            if frame_1y is None:
                raise RuntimeError("down")
            return frame_1y
        return hw.build_held_stops(hold(100.0), held_data, None, as_of, fetch_history=fetch,
                                   floors={}, carry={})[T]
    r = run(short, held)
    only_bundle = run(None, held)
    assert only_bundle["stop"] is not None and r["stop"] == only_bundle["stop"]
    assert r["basis"] != "unavailable"
    assert r["note"].startswith("The price history ends on 2026-10-27, " + STALE)

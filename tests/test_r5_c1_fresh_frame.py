"""R5 C1 (SlidingStopU6Fresh): the held-stop wiring picks a FRESH price frame.

A frame is fresh when its last completed bar is on or after the previous trading day
of `as_of` (`held_stop_wiring._fresh`). The non-ok-episode path (U6) used to take the
1-year frame whenever it was usable, however old; now: fresh 1y -> fresh bundle -> first
fresh frame even if unavailable -> stale 1y -> stale bundle -> unavailable, with a dated
"old data" prefix on the stale answers. The ok-path bundle fallback and `_buy_day` get the
same freshness ordering. Synthetic frames, no network, no DB."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import constants as C
from stock_analyzer import held_stop_wiring as hw

AS_OF = date(2026, 10, 30)          # Friday; previous trading day Thu 10-29
STALE = "so this stop is built from old data."


@pytest.fixture(autouse=True)
def early_trail(monkeypatch):
    monkeypatch.setattr(C, "HELD_TRAIL_START", "2025-01-01")


def walk(n=260, seed=1, end="2026-10-29", drift=0.0005, vol=0.015):
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(drift, vol, n)))
    idx = pd.bdate_range(end=end, periods=n)
    return pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99,
                         "Close": close}, index=idx)


def journal(ticker, shares, price, when):
    return pd.DataFrame([{"id": 1, "ticker": ticker, "action": "BUY", "shares": shares,
                          "price": price, "traded_at": f"{when}T14:00:00+00:00"}])


H = [{"Ticker": "AAA", "Shares": 10, "Shares Exact": 10.0, "Avg Cost ($)": 100.0}]


def build(held, trades, fetch, as_of=AS_OF, h=None):
    return hw.build_held_stops(h or H, held, trades, as_of, fetch_history=fetch,
                               floors={}, carry={})["AAA"]


def _down(t, p):
    raise RuntimeError("unadjusted history unavailable")


def _stop_of(frame_1y, frame_bundle, as_of=AS_OF):
    """The non-ok-path answer when exactly one of the two frames is offered."""
    held = {"AAA": {"df": frame_bundle}} if frame_bundle is not None else {}
    fetch = (lambda t, p: frame_1y) if frame_1y is not None else _down
    return build(held, None, fetch, as_of)


# ── _fresh: the boundary ─────────────────────────────────────────────────────
@pytest.mark.parametrize("as_of, last_bar, fresh", [
    (date(2026, 10, 30), "2026-10-29", True),    # == previous trading day
    (date(2026, 10, 30), "2026-10-28", False),   # one day earlier
    (date(2026, 10, 31), "2026-10-30", True),    # Saturday: Friday is the previous session
    (date(2026, 10, 31), "2026-10-29", False),
    (date(2026, 11, 1), "2026-10-30", True),     # Sunday
    (date(2026, 11, 2), "2026-10-30", True),     # Monday: Friday
    (date(2026, 11, 2), "2026-10-29", False),
    (date(2026, 11, 27), "2026-11-25", True),    # Friday after Thanksgiving: Wednesday
    (date(2026, 11, 27), "2026-11-24", False),
    (date(2026, 11, 26), "2026-11-25", True),    # on the holiday itself
    (date(2026, 12, 28), "2026-12-24", True),    # Monday after the Fri 12-25 holiday
    (date(2026, 12, 28), "2026-12-23", False),
])
def test_fresh_boundary(as_of, last_bar, fresh):
    df = walk(n=40, end=last_bar)
    assert hw._fresh(df, as_of) is fresh


def test_fresh_pre_open_and_after_close_rows_dated_as_of_never_count():
    prev = walk(n=40, end="2026-10-28")           # stale on its own (Thu 10-29 missing)
    today_partial = prev.tail(1).set_axis([pd.Timestamp("2026-10-30")])
    assert hw._fresh(pd.concat([prev, today_partial]), AS_OF) is False
    ok = walk(n=40, end="2026-10-29")             # pre-open: nothing dated today
    assert hw._fresh(ok, AS_OF) is True
    # after the close: today's finished bar is present but is not a COMPLETED bar of as_of
    assert hw._fresh(pd.concat([ok, ok.tail(1).set_axis([pd.Timestamp("2026-10-30")])]), AS_OF) is True


def test_fresh_dst_day_with_tz_aware_bars():
    # DST began Sun 2026-03-08; as_of Mon 03-09. Yahoo bars are ET-midnight, tz-aware.
    as_of = date(2026, 3, 9)
    fri = pd.DatetimeIndex(pd.to_datetime(["2026-03-05", "2026-03-06"])).tz_localize("America/New_York")
    ok = pd.DataFrame({"Open": 1.0, "High": 1.1, "Low": 0.9, "Close": 1.0}, index=fri)
    assert hw._fresh(ok, as_of) is True
    old = ok.iloc[:1]                              # ends Thu 03-05: one session stale
    assert hw._fresh(old, as_of) is False
    # a UTC-stamped Monday pre-market row (04:00Z = 00:00 EDT, dated as_of in ET) is not completed
    mon = pd.DataFrame({"Open": 1.0, "High": 1.1, "Low": 0.9, "Close": 1.0},
                       index=pd.DatetimeIndex(["2026-03-09T04:00:00"]).tz_localize("UTC"))
    assert hw._fresh(pd.concat([old, mon]), as_of) is False


def test_fresh_never_raises_on_junk():
    assert hw._fresh(None, AS_OF) is False
    assert hw._fresh(pd.DataFrame(), AS_OF) is False
    assert hw._fresh("not a frame", AS_OF) is False


# ── non-ok episode path (U6) ─────────────────────────────────────────────────
def test_stale_1y_and_fresh_bundle_uses_the_bundle():
    stale = walk(n=260, seed=1, end="2026-10-27")
    fresh = walk(n=130, seed=5, end="2026-10-29")
    r = _stop_of(stale, fresh)
    assert r["stop"] == _stop_of(None, fresh)["stop"] != _stop_of(stale, None)["stop"]
    assert STALE not in r["note"]


def test_fresh_1y_wins_over_a_fresh_bundle():
    one_y = walk(n=260, seed=1)
    bundle = walk(n=130, seed=5)
    r = _stop_of(one_y, bundle)
    assert r["stop"] == _stop_of(one_y, None)["stop"] != _stop_of(None, bundle)["stop"]
    assert STALE not in r["note"]


def test_short_1y_unavailable_and_fresh_bundle_uses_the_bundle():
    short = walk(n=8, seed=1)                      # fresh but under HELD_STOP_MIN_BARS
    bundle = walk(n=130, seed=5)
    r = _stop_of(short, bundle)
    assert r["basis"] != "unavailable" and r["stop"] == _stop_of(None, bundle)["stop"]


def test_every_fresh_frame_unavailable_returns_unavailable_not_a_crash():
    r = _stop_of(walk(n=8, seed=1), walk(n=9, seed=2))
    assert r["basis"] == "unavailable" and r["stop"] is None and r["label"] == "Stop Unavailable"


def test_both_stale_gives_the_1y_frame_with_a_dated_prefix():
    one_y = walk(n=260, seed=1, end="2026-10-27")
    bundle = walk(n=130, seed=5, end="2026-10-28")
    r = _stop_of(one_y, bundle)
    assert r["stop"] == _stop_of(one_y, None)["stop"] and r["stop"] is not None
    assert r["note"].startswith("The price history ends on 2026-10-27, " + STALE)
    assert r["degraded"]


def test_stale_1y_only_has_the_dated_prefix():
    r = _stop_of(walk(n=260, seed=1, end="2026-10-27"), None)
    assert r["stop"] is not None
    assert r["note"].startswith("The price history ends on 2026-10-27, " + STALE)


def test_stale_bundle_only_has_the_dated_prefix():
    r = _stop_of(None, walk(n=130, seed=5, end="2026-10-26"))
    assert r["stop"] is not None
    assert r["note"].startswith("The price history ends on 2026-10-26, " + STALE)


def test_no_frame_at_all_is_unavailable():
    r = _stop_of(None, None)
    assert r["basis"] == "unavailable" and "No price history" in r["note"]


def test_weekend_as_of_one_day_late_1y_loses_to_a_fresh_bundle():
    sat = date(2026, 10, 31)                       # previous session Fri 10-30
    one_y = walk(n=260, seed=1, end="2026-10-29")  # stale for a Saturday visit
    bundle = walk(n=130, seed=5, end="2026-10-30")
    r = _stop_of(one_y, bundle, sat)
    assert r["stop"] == _stop_of(None, bundle, sat)["stop"] and STALE not in r["note"]
    # and a Friday-ended 1y is fresh on that Saturday
    assert STALE not in _stop_of(walk(n=260, seed=1, end="2026-10-30"), None, sat)["note"]


def test_holiday_as_of_fresh_1y_is_kept():
    fri = date(2026, 11, 27)                       # Thanksgiving was Thu 11-26
    r = _stop_of(walk(n=260, seed=1, end="2026-11-25"), walk(n=130, seed=5, end="2026-11-25"), fri)
    assert STALE not in r["note"]
    assert r["stop"] == _stop_of(walk(n=260, seed=1, end="2026-11-25"), None, fri)["stop"]


def test_the_stale_prefix_text_is_shared_with_buy_day():
    # one source for the sentence: the helper `_buy_day` and `_one` both call
    bars = hw.hs.completed_bars(walk(n=40, end="2026-10-27"), AS_OF)
    txt = hw._stale_history_text(bars)
    assert txt == "The price history ends on 2026-10-27, so this stop is built from old data. "
    assert "no completed session" in hw._stale_history_text(bars.iloc[0:0])


def test_the_stale_prefix_drops_the_built_clause_when_no_stop_was_built():
    bars = hw.hs.completed_bars(walk(n=40, end="2026-10-27"), AS_OF)
    assert hw._stale_history_text(bars, built=False) == "The price history ends on 2026-10-27. "
    assert hw._stale_history_text(bars, built=True) == hw._stale_history_text(bars)
    assert hw._stale_history_text(bars.iloc[0:0], built=False) == \
        "The price history ends on no completed session. "


UNBUILT_NOTE = "The price history ends on 2026-10-27. No stop could be built"


def test_unavailable_on_a_stale_frame_dates_the_history_without_claiming_a_stop():
    # a too-short stale frame yields no stop on the non-ok path, the ok-path bundle
    # fallback and the buy-day fallback; none of them may say "this stop is built"
    short = walk(n=8, seed=2, end="2026-10-27")
    non_ok = _stop_of(short, None)
    ok = build({"AAA": {"df": short}}, journal("AAA", 10.0, 100.0, "2026-10-01"),
               lambda t, p: short, h=[{"Ticker": "AAA", "Shares": 10, "Shares Exact": 10.0,
                                       "Avg Cost ($)": 100.0}])
    buy_day = _buy_run(short, None, fill=float(short["Close"].iloc[-1]))
    for r in (non_ok, ok, buy_day):
        assert r["basis"] == "unavailable" and r["stop"] is None
        assert r["note"].startswith(UNBUILT_NOTE)
        assert "built from old data" not in r["note"]


# ── ok-episode fallback to the bundle ────────────────────────────────────────
def _ok_case(long_end, bundle_end):
    df = walk(n=260, seed=1, end="2026-10-29")
    e = df.index[-120].date()
    px = float(df["Close"].iloc[-120])
    h = [{"Ticker": "AAA", "Shares": 10, "Shares Exact": 10.0, "Avg Cost ($)": px}]
    long_df = walk(n=260, seed=1, end=long_end)
    bundle = walk(n=130, seed=1, end=bundle_end)
    return build({"AAA": {"df": bundle}}, journal("AAA", 10.0, px, e), lambda t, p: long_df, h=h)


def test_ok_path_stale_long_and_stale_bundle_prefixes_the_note():
    r = _ok_case("2026-10-27", "2026-10-28")
    assert r["fell_back"] and r["stop"] is not None
    assert "The price history ends on 2026-10-28, " + STALE in r["note"]


def test_ok_path_stale_long_and_fresh_bundle_has_no_prefix():
    r = _ok_case("2026-10-27", "2026-10-29")
    assert r["fell_back"] and "old data" not in r["note"]


# ── bought today (_buy_day) ──────────────────────────────────────────────────
def _buy_run(long_df, bundle_df, fill=None):
    df = long_df if long_df is not None else bundle_df
    fill = float(df["Close"].iloc[-1]) if fill is None else fill
    trades = journal("AAA", 10.0, fill, AS_OF)
    h = [{"Ticker": "AAA", "Shares": 10, "Shares Exact": 10.0, "Avg Cost ($)": fill}]
    held = {"AAA": {"df": bundle_df}} if bundle_df is not None else {}
    fetch = (lambda t, p: long_df) if long_df is not None else _down
    return build(held, trades, fetch, h=h)


def test_buy_day_both_stale_is_degraded_and_dated_on_the_first_stale_frame():
    long_df = walk(n=200, seed=2, end="2026-10-27")
    bundle = walk(n=130, seed=3, end="2026-10-26")
    r = _buy_run(long_df, bundle, fill=float(bundle["Close"].iloc[-1]))
    assert r["basis"] == "partial" and r["degraded"] and not r["buy_day"]
    assert "The price history ends on 2026-10-27, " + STALE in r["note"]


def test_buy_day_stale_long_and_fresh_bundle_is_a_clean_buy_day_on_the_bundle():
    long_df = walk(n=200, seed=2, end="2026-10-27")
    bundle = walk(n=130, seed=3, end="2026-10-29")
    r = _buy_run(long_df, bundle, fill=float(bundle["Close"].iloc[-1]))
    assert r["basis"] == "buy_day" and not r["degraded"] and "old data" not in r["note"]


def test_buy_day_fresh_long_beats_a_fresh_bundle():
    long_df = walk(n=200, seed=2)
    bundle = walk(n=130, seed=3)
    r = _buy_run(long_df, bundle)
    assert r["basis"] == "buy_day"
    assert r["atr_last"] == pytest.approx(_buy_run(long_df, None)["atr_last"])
    assert r["atr_last"] != pytest.approx(_buy_run(None, bundle)["atr_last"])

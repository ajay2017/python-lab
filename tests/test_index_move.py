"""IndexReadMissingSession (owner 2026-12-23, U1-U6 as recommended; spec
c:/tmp/yahoo_lag/index_read_planner_spec.md + ADVERSARIAL PASS). Lead-written first
(TDD). A day move is exactly one NYSE session: the last two valid bars must be P and L
with P == previous_trading_day(L), else there is no move (fail closed). The missing
day is named for the wording only; the decision never reads it."""
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import data
from stock_analyzer import index_move as im
from stock_analyzer.providers.base import ProviderUnavailable

D = date


def _idx(*days, tz=None):
    ix = pd.DatetimeIndex([pd.Timestamp(d) for d in days])
    return ix.tz_localize(tz) if tz else ix


def _mv(days, closes=None, expected=None, tz=None):
    closes = closes if closes is not None else [100.0 + i for i in range(len(days))]
    return im.one_session_move(_idx(*days, tz=tz), np.asarray(closes, dtype=float),
                               expected=expected)


# ── consecutive sessions ─────────────────────────────────────────────────────
@pytest.mark.parametrize("p, l", [
    ("2026-12-21", "2026-12-22"),     # Tue after Mon
    ("2026-12-18", "2026-12-21"),     # Mon after Fri
    ("2026-12-23", "2026-12-24"),     # the half day
    ("2026-12-24", "2026-12-28"),     # across Christmas and the weekend
    ("2027-01-15", "2027-01-19"),     # across MLK Monday
])
def test_consecutive_sessions_are_a_move(p, l):
    m = _mv([p, l], [100.0, 101.0])
    assert m["ok"] is True
    assert m["price"] == 101.0 and m["prev"] == 100.0
    assert m["bar_session"] == date.fromisoformat(l)
    assert m["prev_session"] == date.fromisoformat(p)
    assert m["missing"] == ()


def test_tz_aware_bars_use_the_et_date_across_dst():
    # Yahoo daily index bars are stamped at local midnight; a UTC stamp of 05:00 (EST)
    # and 04:00 (EDT) are the same ET dates
    m = im.one_session_move(pd.DatetimeIndex([pd.Timestamp("2027-03-12 05:00", tz="UTC"),
                                              pd.Timestamp("2027-03-15 04:00", tz="UTC")]),
                            np.array([100.0, 101.0]))
    assert m["ok"] is True and m["bar_session"] == D(2027, 3, 15)


# ── the hole ─────────────────────────────────────────────────────────────────
def test_missing_previous_session_is_no_move():
    m = _mv(["2026-12-17", "2026-12-18", "2026-12-21", "2026-12-23"])
    assert m["ok"] is False
    assert m["missing"] == (D(2026, 12, 22),)
    assert m["price"] is None or m["ok"] is False


def test_two_missing_days():
    m = _mv(["2026-12-18", "2026-12-23"])
    assert m["ok"] is False and m["missing"] == (D(2026, 12, 21), D(2026, 12, 22))


def test_nan_row_is_dropped_before_the_pair():
    # Yahoo lists 12-22 with a NaN close (keepna); it must not count as a bar
    m = _mv(["2026-12-21", "2026-12-22", "2026-12-23"], [100.0, float("nan"), 101.0])
    assert m["ok"] is False and m["missing"] == (D(2026, 12, 22),)


@pytest.mark.parametrize("bad", [0.0, -5.0, float("inf")])
def test_non_positive_or_infinite_closes_are_not_bars(bad):
    m = _mv(["2026-12-21", "2026-12-22", "2026-12-23"], [100.0, 101.0, bad])
    assert m["ok"] is True and m["bar_session"] == D(2026, 12, 22)


def test_one_bar_names_the_missing_day():
    # a 2d read on 12-23 that returns only 12-23: the session before it is missing
    m = _mv(["2026-12-23"], [101.0], expected=D(2026, 12, 23))
    assert m["ok"] is False and m["missing"] == (D(2026, 12, 22),)
    # an after-close read on H whose own bar was dropped: H itself is missing
    m = _mv(["2026-12-21"], [101.0], expected=D(2026, 12, 22))
    assert m["ok"] is False and m["missing"] == (D(2026, 12, 22),)
    assert _mv([], [])["missing"] == ()


def test_unsorted_and_duplicate_dates():
    m = _mv(["2026-12-22", "2026-12-21", "2026-12-22"], [101.0, 100.0, 101.0])
    assert m["ok"] is True and m["prev_session"] == D(2026, 12, 21)


def test_a_weekend_last_bar_is_no_move():
    assert _mv(["2026-12-18", "2026-12-19"])["ok"] is False


def test_property_ok_iff_adjacent_sessions():
    days = [D(2026, 1, 2) + timedelta(days=i) for i in range(730)]
    sessions = [d for d in days if data.is_trading_day(d)]
    for i in range(1, len(sessions)):
        for j in (i - 1, i - 2, i - 3):
            if j < 0:
                continue
            m = _mv([sessions[j].isoformat(), sessions[i].isoformat()], [100.0, 101.0])
            assert m["ok"] is (j == i - 1), (sessions[j], sessions[i])


@pytest.mark.parametrize("args", [(None, None), ("x", "y"), (_idx("2026-12-21"), [1.0, 2.0])])
def test_never_raises(args):
    assert im.one_session_move(*args)["ok"] is False


def test_previous_trading_day_raising_fails_closed(monkeypatch):
    monkeypatch.setattr(im, "_previous_trading_day", lambda d: (_ for _ in ()).throw(RuntimeError()),
                        raising=False)
    monkeypatch.setattr(data, "previous_trading_day",
                        lambda d: (_ for _ in ()).throw(RuntimeError()))
    assert _mv(["2026-12-21", "2026-12-22"])["ok"] is False


# ── wording + the typed exception ────────────────────────────────────────────
def test_cause_text():
    assert im.cause_text({"S&P 500": (D(2026, 12, 22),)}) == "Yahoo has no S&P 500 close for Tue Dec 22"
    allg = {"S&P 500": (D(2026, 12, 22),), "DOW": (D(2026, 12, 22),),
            "NASDAQ": (D(2026, 12, 22),)}
    assert im.cause_text(allg) in ("Yahoo has no S&P 500 close for Tue Dec 22",
                                   "Yahoo has no index close for Tue Dec 22")
    two = {"S&P 500": (D(2026, 12, 21), D(2026, 12, 22))}
    assert im.cause_text(two) == "Yahoo has no S&P 500 close for Mon Dec 21 or Tue Dec 22"
    assert im.cause_text({}) is None and im.cause_text(None) is None


def test_index_move_gap_is_a_provider_unavailable_and_str_is_the_cause():
    e = im.IndexMoveGap({"S&P 500": (D(2026, 12, 22),)})
    assert isinstance(e, ProviderUnavailable)
    assert str(e) == "Yahoo has no S&P 500 close for Tue Dec 22" == e.cause_text
    assert e.missing_by_short == {"S&P 500": (D(2026, 12, 22),)}


def test_trend_cause():
    close = pd.DataFrame({"^GSPC": [100.0, 101.0, 102.0]},
                         index=_idx("2026-12-18", "2026-12-21", "2026-12-23"))
    c = im.trend_cause(close, D(2026, 12, 22))
    assert c == {"session": D(2026, 12, 22), "last_session": D(2026, 12, 21)}
    assert im.trend_cause_text(c) == "Yahoo has no S&P 500 close for Tue Dec 22"
    assert im.trend_cause(close, D(2026, 12, 21)) is None          # the close exists
    assert im.trend_cause(None, D(2026, 12, 22)) is None
    assert im.trend_cause_text(None) is None

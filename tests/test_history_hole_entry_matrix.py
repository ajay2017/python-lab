"""HistoryHoleOtherReaders leg (1) + HoleEntrySessionDropped: the seed-bar matrix, storage,
buy-day consistency, the E = missing-day band, and the corrected stop property (owner
2026-12-23, D1-D4 as recommended; spec c:/tmp/yahoo_lag/hhor_leg1_planner_spec.md and its
ADVERSARIAL PASS). The contract file is tests/test_history_hole_entry.py.

NOT a property of the fix: "the stop never decreases vs HEAD". On a RISING path HEAD's
prior-close fallback (C - 3 x ATR) can sit above fill - 2 x ATR(M-1); the adversarial pass
named that example (pinned below). The property that holds: in the shadow the stop is
max(entry, ratchet), and it is >= HEAD's on a non-rising path."""
import ast
import pathlib
from datetime import date

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import constants as C
from stock_analyzer import data
from stock_analyzer import held_stop as hs
from stock_analyzer import held_stop_carry as hsc
from stock_analyzer import held_stop_floor as hsf
from stock_analyzer import held_stop_wiring as hsw
from stock_analyzer import history_holes as hh

N = 30
M = pd.Timestamp("2026-12-22")
P = dict(initial_mult=2.0, trail_mult=3.0, trail_start=None,
         ratchet_levels=C.STOP_RATCHET_LEVELS, warmup_bars=60, min_bars=15,
         fill_tol_pct=C.HELD_STOP_FILL_TOL_PCT)


def _sessions(start, end):
    return pd.DatetimeIndex([d for d in pd.date_range(start, end)
                             if data.is_trading_day(d.date())])


def _frame(seed=7, start="2026-01-02", end="2027-03-31", drift=0.0005):
    idx = _sessions(start, end)
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(drift, 0.015, len(idx))))
    df = pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99,
                       "Close": close}, index=idx)
    i = idx.get_loc(M)                       # make the missing day a wide one
    df.loc[M, "High"] = close[i] * 1.06
    df.loc[M, "Low"] = close[i] * 0.94
    return df


def _ep(start, fill):
    return {"status": "ok", "start": start, "split_ratio": 1.0, "reason": "",
            "first_buy_price": float(fill)}


def _run(df, ep, as_of, avg=None):
    avg = ep["first_buy_price"] * 3 if avg is None else avg     # no profit-lock rung
    return hs.compute_held_stop(df, ep, avg, as_of, gap_shadow_bars=N, **P)


def _atr_at(df, start, seed_day, as_of):
    """ATR (dollars) at `seed_day`, seeded exactly like the entry anchor: 60 real bars
    before the first bar dated >= `start`, on the frame as served."""
    bars = hs.completed_bars(df, as_of)
    pe = int(bars.index.searchsorted(pd.Timestamp(start)))
    sub = bars.iloc[pe - 60:]
    atr = hs._atr_series(sub["High"], sub["Low"], sub["Close"], 14)
    return float(atr.loc[pd.Timestamp(seed_day)])


# ── the seed-bar matrix (M = 2026-12-22 dropped) ─────────────────────────────
def test_seed_before_the_gap_is_exact_and_matches_full_history():
    # E = 12-21: seed 12-18, entirely before the gap; no gap effect at all
    df = _frame()
    fill = float(df.loc["2026-12-21", "Close"])
    ep = _ep(date(2026, 12, 21), fill)
    full = _run(df, ep, date(2026, 12, 28))["components"]["entry"]
    gapped = _run(df.drop(M), ep, date(2026, 12, 28))["components"]["entry"]
    assert gapped == pytest.approx(full, abs=0.005)
    assert gapped == pytest.approx(fill - 2.0 * _atr_at(df.drop(M), "2026-12-21",
                                                        "2026-12-18", date(2026, 12, 28)))


def test_seed_the_bar_before_the_gap_for_a_12_23_buy():
    # E = 12-23: the last bar before E is 12-21 (12-22 is missing), BEFORE the gap, so the
    # ATR is exact for that bar. (Full history would seed at the wide 12-22 bar: that
    # difference is the k = 0 case the owner kept as is: D1.)
    df = _frame()
    fill = float(df.loc["2026-12-23", "Close"])
    res = _run(df.drop(M), _ep(date(2026, 12, 23), fill), date(2026, 12, 28))
    expect = fill - 2.0 * _atr_at(df, "2026-12-23", "2026-12-21", date(2026, 12, 28))
    assert res["components"]["entry"] == pytest.approx(expect, abs=1e-6)
    assert res["gap_held"] is True


@pytest.mark.parametrize("E,seed,as_of", [
    (date(2026, 12, 24), "2026-12-23", date(2026, 12, 28)),     # k = 1, the worst case
    (date(2026, 12, 28), "2026-12-24", date(2026, 12, 29)),     # k = 2; 12-25 is a holiday
    (date(2027, 2, 8), "2027-02-05", date(2027, 2, 10)),        # k = 30, in the shadow
    (date(2027, 2, 9), "2027-02-08", date(2027, 2, 11)),        # k = 31
])
def test_entry_is_fill_minus_two_atr_as_served_at_every_seed_bar(E, seed, as_of):
    df = _frame().drop(M)
    fill = float(df.loc[pd.Timestamp(E), "Close"])
    res = _run(df, _ep(E, fill), as_of)
    expect = fill - 2.0 * _atr_at(df, E, seed, as_of)
    assert res["components"]["entry"] == pytest.approx(expect, abs=1e-6)
    assert "dropped" not in res["reason"]                       # no drop, no widening


def test_12_24_buy_is_held_until_the_shadow_ends_then_full():
    df = _frame().drop(M)
    ep = _ep(date(2026, 12, 24), float(df.loc["2026-12-24", "Close"]))
    last_held = _run(df, ep, date(2027, 2, 8))
    first_full = _run(df, ep, date(2027, 2, 9))
    assert last_held["gap_held"] is True and last_held["basis"] == "partial"
    assert first_full["gap_held"] is False and first_full["basis"] == "full"
    assert first_full["history_covered"] is True


def test_late_logged_buys_give_the_same_entry():
    df = _frame().drop(M)
    for E, seed, early, late in [(date(2026, 12, 24), "2026-12-23", date(2026, 12, 28),
                                  date(2026, 12, 29)),
                                 (date(2026, 12, 23), "2026-12-21", date(2026, 12, 28),
                                  date(2026, 12, 30))]:
        ep = _ep(E, float(df.loc[pd.Timestamp(E), "Close"]))
        a, b = _run(df, ep, early), _run(df, ep, late)
        assert a["components"]["entry"] == pytest.approx(b["components"]["entry"], abs=1e-9)
        assert a["components"]["entry"] == pytest.approx(
            ep["first_buy_price"] - 2.0 * _atr_at(df, E, seed, early), abs=1e-6)


def test_saturday_visit_after_a_12_24_buy():
    df = _frame().drop(M)
    ep = _ep(date(2026, 12, 24), float(df.loc["2026-12-24", "Close"]))
    res = _run(df, ep, date(2026, 12, 26))                       # a Saturday
    assert res["gap_held"] is True and res["basis"] == "partial"
    assert res["gap_sessions_left"] == 29
    assert "no trailing part" in res["reason"] and "29 more sessions" in res["reason"]
    assert "stays at its level" not in res["reason"]


# ── storage (D2): unchanged ──────────────────────────────────────────────────
def _payload(df, ep, as_of):
    res = _run(df, ep, as_of)
    w = hsw._wrap("ZZZ", res, "", ep["first_buy_price"] * 3, ep=ep)
    w["floor"] = {"state": hsf.NONE, "row_as_of": None, "reason": ""}
    return {"ZZZ": w}


def _carry_rows(held, as_of):
    return hsc.rows_to_write(held, as_of, journal_sigs={"ZZZ": (1, 1)},
                             avg_costs={"ZZZ": held["ZZZ"]["avg_cost"]}, prior_rows={},
                             session_closes={"ZZZ": 100.0}, journal_readable=True,
                             carry_readable=True)


def test_storage_one_row_each_after_the_shadow_and_none_inside_it():
    df = _frame().drop(M)
    ep = _ep(date(2026, 12, 24), float(df.loc["2026-12-24", "Close"]))
    held_in = _payload(df, ep, date(2027, 2, 8))
    assert held_in["ZZZ"]["gap_held"] is True
    assert hsf.rows_to_write(held_in, date(2027, 2, 8)) == []
    assert _carry_rows(held_in, date(2027, 2, 8)) == []
    held_out = _payload(df, ep, date(2027, 2, 9))
    floor_rows = hsf.rows_to_write(held_out, date(2027, 2, 9))
    carry_rows = _carry_rows(held_out, date(2027, 2, 9))
    assert len(floor_rows) == 1 and floor_rows[0]["as_of"] == "2027-02-09"
    assert len(carry_rows) == 1 and carry_rows[0]["as_of"] == "2027-02-09"


# ── buy-day consistency: one seed bar across a gap ───────────────────────────
def test_buy_day_stop_equals_the_next_sessions_entry_component():
    df = _frame().drop(M)
    fill = float(df.loc["2026-12-24", "Close"])
    ep = _ep(date(2026, 12, 24), fill)
    through_23 = df.loc[:"2026-12-23"]
    today = hsw._buy_day("ZZZ", ep, None, fill * 3, date(2026, 12, 24), hsw._policy(),
                         lambda t, period: through_23)
    assert today["basis"] == "buy_day"
    nxt = _run(df.loc[:"2026-12-24"], ep, date(2026, 12, 28))
    assert today["stop"] == pytest.approx(nxt["components"]["entry"], abs=0.006)


# ── E = the missing session (D3) ─────────────────────────────────────────────
def test_missing_day_entry_band_pass_then_full_after_the_shadow():
    df = _frame()
    prior = float(df.loc["2026-12-21", "Close"])
    fill = prior * 1.015
    ep = _ep(date(2026, 12, 22), fill)
    full = _run(df, ep, date(2026, 12, 28))["components"]["entry"]
    res = _run(df.drop(M), ep, date(2026, 12, 28))
    assert res["components"]["entry"] == pytest.approx(full, abs=0.005)
    assert res["components"]["entry"] == pytest.approx(
        fill - 2.0 * _atr_at(df, date(2026, 12, 22), "2026-12-21", date(2026, 12, 28)),
        abs=1e-6)
    assert res["gap_held"] is True and res["basis"] == "partial"
    later = _run(df.drop(M), ep, date(2027, 2, 9))
    assert later["gap_held"] is False and later["basis"] == "full"
    assert later["components"]["entry"] == pytest.approx(full, abs=0.005)


def test_missing_day_entry_band_fail_names_the_day_and_gives_no_entry():
    df = _frame().drop(M)
    prior = float(df.loc["2026-12-21", "Close"])
    res = _run(df, _ep(date(2026, 12, 22), prior * 1.03), date(2026, 12, 28))
    assert res["components"]["entry"] is None
    assert "your entry day 2026-12-22" in res["reason"]
    assert f"{C.HELD_STOP_FILL_TOL_PCT:g}% from the prior close" in res["reason"]
    # the band is exactly the prior-close band: just inside passes, just outside drops
    inside = _run(df, _ep(date(2026, 12, 22), prior * (1 + C.HELD_STOP_FILL_TOL_PCT / 100
                                                      * 0.99)), date(2026, 12, 28))
    assert inside["components"]["entry"] is not None


def test_a_bar_less_day_outside_the_calendar_keeps_the_old_text():
    lo, _hi = hh.calendar_span()
    idx = pd.DatetimeIndex([d for d in pd.bdate_range(pd.Timestamp(lo) - pd.Timedelta(days=240),
                                                     pd.Timestamp(lo) - pd.Timedelta(days=2))])
    e = pd.Timestamp(lo) - pd.Timedelta(days=30)
    while e not in idx:
        e -= pd.Timedelta(days=1)
    close = pd.Series(100.0 + np.arange(len(idx)) * 0.01, index=idx)
    df = pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99,
                       "Close": close}).drop(e)
    assert e.date() not in hh.missing_sessions(df.index)         # outside the span: no gap
    res = hs.compute_held_stop(df, _ep(e.date(), 100.0), 300.0, lo, gap_shadow_bars=N, **P)
    assert "is not a trading session" in res["reason"]
    assert res["components"]["entry"] is None


# ── the corrected stop property (the addendum wins over the planner's wording) ─
@pytest.mark.parametrize("seed", range(8))
def test_non_rising_path_the_fix_is_never_lower_than_the_dropped_entry(seed):
    df = _frame(seed=seed)
    close = df["Close"].copy()
    c21 = float(close.loc["2026-12-21"])
    after = df.index[df.index > pd.Timestamp("2026-12-21")]
    for j, d in enumerate(after, start=1):                       # strictly falling afterwards
        df.loc[d, ["Open", "Close"]] = c21 * (1 - 0.004 * j)
        df.loc[d, "High"] = c21 * (1 - 0.004 * j) * 1.01
        df.loc[d, "Low"] = c21 * (1 - 0.004 * j) * 0.99
    df.loc[M, ["High", "Low"]] = [df.loc[M, "Close"] * 1.06, df.loc[M, "Close"] * 0.94]
    gapped = df.drop(M)
    avg = c21 * 3
    new = _run(gapped, _ep(date(2026, 12, 22), c21), date(2026, 12, 28), avg=avg)
    # the old behaviour: the entry anchor dropped (a fill outside the band), same everything else
    old = _run(gapped, _ep(date(2026, 12, 22), c21 * 1.5), date(2026, 12, 28), avg=avg)
    assert old["components"]["entry"] is None and new["components"]["entry"] is not None
    assert new["stop"] >= old["stop"]
    # in the shadow the stop is max(entry, ratchet): there is no trailing part
    assert new["components"]["trailing"] is None
    parts = [v for v in (new["components"]["entry"], new["components"]["ratchet"])
             if v is not None]
    assert new["stop"] == pytest.approx(round(max(parts), 2), abs=1e-9)


def test_a_rally_path_can_come_out_lower_than_the_old_fallback():
    """The adversarial pass's example, pinned so the difference is documented: fill 100,
    ATR 4 before the gap, close 108 after it. The old behaviour (entry dropped) fell to
    the prior-close fallback C - 3 x ATR; the fix is fill - 2 x ATR(M-1) = 92."""
    idx = _sessions("2026-07-01", "2026-12-23")
    close = pd.Series(100.0, index=idx)
    close.loc["2026-12-23"] = 108.0
    df = pd.DataFrame({"Open": close, "High": close + 2.0, "Low": close - 2.0,
                       "Close": close})
    df.loc["2026-12-23", ["High", "Low"]] = [110.0, 106.0]
    gapped = df.drop(M)
    new = _run(gapped, _ep(date(2026, 12, 22), 100.0), date(2026, 12, 24), avg=300.0)
    old = _run(gapped, _ep(date(2026, 12, 22), 150.0), date(2026, 12, 24), avg=300.0)
    assert new["components"]["entry"] == pytest.approx(100.0 - 2.0 * 4.0, abs=1e-6)  # 92
    assert old["components"]["entry"] is None
    assert old["stop"] == pytest.approx(108.0 - 3.0 * old["atr_last"], abs=0.01)
    assert new["stop"] < old["stop"]                  # not "only raises stops"


# ── pins ─────────────────────────────────────────────────────────────────────
def test_policy_sig_is_unchanged():
    assert hsf.policy_sig() == (
        "v1;atr=2.0;trail=3.0;start=2026-10-30;warmup=60;minbars=15;filltol=2.0;"
        "sharestol=0.0001;ratchet=((75, 0.4, 'Protect 40% gain'), (50, 0.25, "
        "'Protect 25% gain'), (25, 0.1, 'Protect 10% gain'), (10, 0.02, "
        "'Breakeven guard'));atrlen=14")


def test_every_entry_line_seeds_at_the_bar_before_and_has_no_shadow_term():
    path = pathlib.Path(hs.__file__)
    src = path.read_text(encoding="utf-8")
    fn = next(n for n in ast.parse(src).body
              if isinstance(n, ast.FunctionDef) and n.name == "compute_held_stop")
    assigns = [n for n in ast.walk(fn)
               if isinstance(n, ast.Assign) and len(n.targets) == 1
               and isinstance(n.targets[0], ast.Name) and n.targets[0].id == "entry"
               and not (isinstance(n.value, ast.Constant) and n.value.value is None)]
    assert len(assigns) == 2                         # the normal entry session + the missing one
    banned = {"shadow", "live", "left", "gaps", "gaps_in", "n_shadow", "gap_held"}
    for a in assigns:
        seg = ast.get_source_segment(src, a.value)
        names = {n.id for n in ast.walk(a.value) if isinstance(n, ast.Name)}
        assert "atr.iloc[pe - 1]" in seg and "initial_mult" in names
        assert names.isdisjoint(banned)


# ── review round 1 additions ─────────────────────────────────────────────────
def test_missing_day_entry_with_a_split_ratio_checks_the_adjusted_fill():
    df = _frame().drop(M)
    prior = float(df.loc["2026-12-21", "Close"])
    ok = {"status": "ok", "start": date(2026, 12, 22), "split_ratio": 2.0, "reason": "",
          "first_buy_price": prior * 1.01 * 2.0}              # adjusted fill = prior * 1.01
    res = _run(df, ok, date(2026, 12, 28))
    expect = prior * 1.01 - 2.0 * _atr_at(df, date(2026, 12, 22), "2026-12-21",
                                          date(2026, 12, 28))
    assert res["components"]["entry"] == pytest.approx(expect, abs=1e-6)
    bad = dict(ok, first_buy_price=prior * 1.01)              # unadjusted: half the prior close
    res = _run(df, bad, date(2026, 12, 28))
    assert res["components"]["entry"] is None and "your entry day 2026-12-22" in res["reason"]


@pytest.mark.parametrize("E", [date(2026, 12, 22), date(2026, 12, 23)])
def test_two_missing_days_in_a_row_both_seed_before_the_gap(E):
    base = _frame()
    df = base.drop([M, pd.Timestamp("2026-12-23")])
    assert hh.missing_sessions(df.index) == (date(2026, 12, 22), date(2026, 12, 23))
    prior = float(df.loc["2026-12-21", "Close"])
    res = _run(df, _ep(E, prior * 1.01), date(2026, 12, 29))
    expect = prior * 1.01 - 2.0 * _atr_at(df, E, "2026-12-21", date(2026, 12, 29))
    assert res["components"]["entry"] == pytest.approx(expect, abs=1e-6)
    assert res["gap_held"] is True and "not a trading session" not in res["reason"]
    far = _run(df, _ep(E, prior * 1.05), date(2026, 12, 29))
    assert far["components"]["entry"] is None and f"your entry day {E}" in far["reason"]


def test_malformed_components_and_coverage_never_raise():
    from stock_analyzer import behind_stop_line as bsl

    def row(**kw):
        r = {"ticker": "X", "stop": 100.0, "basis": "partial", "label": "Partial history",
             "note": "", "binding": "entry", "last_session": date(2026, 12, 23),
             "episode_status": "ok", "degraded": True,
             "floor": {"state": "none", "value": None, "row_as_of": None, "reason": ""},
             "carry": {"state": "n/a"}, "components": {"entry": 1.0, "trailing": None},
             "history_gaps": (M.date(),), "gap_held": True, "gap_days": (M.date(),),
             "gap_sessions_left": 5, "history_covered": True, "buy_day": False}
        r.update(kw)
        return r

    for bad in ({"components": "x"}, {"components": None}, {"components": {}},
                {"history_covered": "maybe"}, {"history_covered": None},
                {"history_covered": 0}):
        v = bsl.split({"X": row(**bad)}, {}, date(2026, 12, 24))
        assert len(v["rows"]) == 1
        assert isinstance(bsl.home_markdown(v), str)
        assert bsl.email_lines(v)
    # a missing coverage value counts as covered; a non-dict `components` is not "no trailing"
    r = bsl.split({"X": row(components="x", history_covered=None)}, {},
                  date(2026, 12, 24))["rows"][0]
    assert r["history_covered"] is True and r["no_trail"] is False
    assert bsl.split({"X": row(history_covered=False)}, {},
                     date(2026, 12, 24))["rows"][0]["history_covered"] is False

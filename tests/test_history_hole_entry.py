"""HistoryHoleOtherReaders leg (1) + HoleEntrySessionDropped (owner 2026-12-23, D1-D4 as
recommended; spec c:/tmp/yahoo_lag/hhor_leg1_planner_spec.md + its ADVERSARIAL PASS).
Lead-written first (TDD). D1: the entry anchor of a buy whose ATR seed bar sits in a
gap's shadow is UNCHANGED (fill - 2 x ATR as Yahoo serves it). D3: a buy dated ON the
missing session keeps its entry anchor when the fill is within HELD_STOP_FILL_TOL_PCT
of the prior close (seed = the day before the gap). Wording: a stop with no trailing
part never says its trailing part "stays at its level"."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import behind_stop_line as bsl
from stock_analyzer import constants as C
from stock_analyzer import data
from stock_analyzer import held_stop as hs

N = 30
M = pd.Timestamp("2026-12-22")
P = dict(initial_mult=2.0, trail_mult=3.0, trail_start=None,
         ratchet_levels=C.STOP_RATCHET_LEVELS, warmup_bars=60, min_bars=15,
         fill_tol_pct=C.HELD_STOP_FILL_TOL_PCT)


def _sessions(start, end):
    return pd.DatetimeIndex([d for d in pd.date_range(start, end)
                             if data.is_trading_day(d.date())])


def _frame(start="2026-01-02", end="2027-03-31"):
    idx = _sessions(start, end)
    rng = np.random.default_rng(7)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.015, len(idx))))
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


# ── D3: a buy dated on the missing session ───────────────────────────────────
def test_buy_on_the_missing_day_keeps_its_exact_entry():
    df = _frame()
    prior = float(df.loc["2026-12-21", "Close"])
    ep = _ep(date(2026, 12, 22), prior * 1.01)                  # within 2%
    full = _run(df, ep, date(2026, 12, 28))
    gapped = _run(df.drop(M), ep, date(2026, 12, 28))
    assert full["components"]["entry"] is not None
    assert gapped["components"]["entry"] == pytest.approx(full["components"]["entry"],
                                                          abs=0.005)
    assert "not a trading session" not in gapped["reason"]
    assert gapped["gap_held"] is True and gapped["basis"] == "partial"


def test_buy_on_the_missing_day_outside_the_band_is_dropped_by_name():
    df = _frame().drop(M)
    prior = float(df.loc["2026-12-21", "Close"])
    ep = _ep(date(2026, 12, 22), prior * 1.05)                  # 5% away
    res = _run(df, ep, date(2026, 12, 28))
    assert res["components"]["entry"] is None
    assert "2026-12-22" in res["reason"] and "missing" in res["reason"]
    assert "not a trading session" not in res["reason"]


def test_a_weekend_entry_date_keeps_the_old_text():
    df = _frame().drop(M)
    ep = _ep(date(2026, 12, 19), float(df.loc["2026-12-18", "Close"]))   # a Saturday
    res = _run(df, ep, date(2026, 12, 28))
    assert "is not a trading session" in res["reason"]


# ── D1: a seed bar in the shadow is unchanged ────────────────────────────────
def test_seed_in_the_shadow_is_fill_minus_two_atr_as_served():
    df = _frame().drop(M)
    fill = float(df.loc["2026-12-24", "Close"])
    res = _run(df, _ep(date(2026, 12, 24), fill), date(2026, 12, 28))
    bars = hs.completed_bars(df, date(2026, 12, 28))
    pe = int(bars.index.searchsorted(pd.Timestamp("2026-12-24")))
    sub = bars.iloc[pe - 60:]
    atr = hs._atr_series(sub["High"], sub["Low"], sub["Close"], 14)
    seed = float(atr.loc[pd.Timestamp("2026-12-23")])
    assert res["components"]["entry"] == pytest.approx(fill - 2.0 * seed, abs=1e-6)


# ── wording: no trailing part ────────────────────────────────────────────────
def test_note_for_a_position_opened_after_the_gap_has_no_trailing_claim():
    df = _frame().drop(M)
    fill = float(df.loc["2026-12-24", "Close"])
    res = _run(df, _ep(date(2026, 12, 24), fill), date(2026, 12, 28))
    assert res["components"]["trailing"] is None and res["gap_held"]
    r = res["reason"]
    assert "no trailing part" in r and "stays at its level" not in r
    assert "resumes" not in r and " yet" not in r
    assert "more session" in r                                   # covered frame: k promise


def test_note_for_a_position_with_trailing_keeps_the_held_text():
    df = _frame().drop(M)
    ep = _ep(date(2026, 8, 3), float(df.loc["2026-08-03", "Close"]))
    res = _run(df, ep, date(2026, 12, 28))
    assert res["components"]["trailing"] is not None and res["gap_held"]
    assert "stays at its level" in res["reason"]


def test_young_listing_makes_no_k_sessions_promise():
    df = _frame(start="2026-11-19").drop(M)                      # ANT-like, 60-bar warm-up
    fill = float(df["Close"].iloc[0])
    ep = _ep(date(2026, 11, 19), fill)
    res = _run(df, ep, date(2026, 12, 28), avg=fill * 0.7)       # a profit-lock rung
    assert res["components"]["trailing"] is None
    assert res.get("history_covered") is False
    assert res["gap_held"] is True and res["basis"] == "partial"  # the gap note runs
    r = res["reason"]
    assert "no trailing part" in r
    assert "more session" not in r and "starts once" not in r     # 60-bar warm-up, not the gap


# ── Home / email line (behind_stop_line) ─────────────────────────────────────
def _row(trailing, *, covered=True, carry=False, stop=212.40, left=30):
    r = {"ticker": "X", "stop": stop, "basis": "partial", "label": "Partial history",
         "note": "", "binding": "entry", "last_session": date(2026, 12, 23),
         "episode_status": "ok", "degraded": True,
         "floor": {"state": "none", "value": None, "row_as_of": None, "reason": ""},
         "carry": ({"state": "applied", "value": stop, "set_on": date(2026, 12, 21),
                    "reason": ""} if carry else {"state": "n/a"}),
         "components": {"entry": 150.0, "trailing": trailing, "ratchet": None},
         "history_gaps": (M.date(),), "gap_held": True, "gap_days": (M.date(),),
         "gap_sessions_left": left, "history_covered": covered, "buy_day": False}
    return r


def test_head_for_no_trailing_rows_only():
    v = bsl.split({"MU": _row(None), "SNOW": _row(None)}, {}, date(2026, 12, 24))
    md = bsl.home_markdown(v)
    assert "these stops have no trailing part" in md
    assert "stays at its level" not in md and "resumes" not in md and " yet" not in md
    assert "starts" in md
    em = "\n".join(bsl.email_lines(v))
    assert "these stops have no trailing part" in em and "stays at its level" not in em


def test_head_criterion_is_trailing_none_even_when_carried():
    v = bsl.split({"MU": _row(None, carry=True)}, {}, date(2026, 12, 24))
    md = bsl.home_markdown(v)
    assert "stays at its level" not in md and "no trailing part" in md


def test_mix_names_each_group():
    v = bsl.split({"META": _row(190.0), "MU": _row(None)}, {}, date(2026, 12, 24))
    md = bsl.home_markdown(v)
    lines = md.split("\n")
    held = [s for s in lines if "stays at its level" in s]
    none = [s for s in lines if "no trailing part" in s and "**MU**" not in s]
    assert held and "META" in held[0] and "MU" not in held[0]
    assert none and "MU" in none[0] and "META" not in none[0]
    for text in (md, "\n".join(bsl.email_lines(v))):
        res_lines = [s for s in text.split("\n") if "resumes" in s]
        assert res_lines, text
        for s in res_lines:
            assert "MU" not in s and "META" in s, s


def test_young_row_makes_no_k_sessions_promise_on_home():
    v = bsl.split({"ANT": _row(None, covered=False)}, {}, date(2026, 12, 24))
    md = bsl.home_markdown(v)
    em = "\n".join(bsl.email_lines(v))
    for text in (md, em):
        assert "more session" not in text
        assert "starts once" not in text and "gets one once" not in text


# ── review round 1 (FIX-FIRST) ────────────────────────────────────────────────
def test_carried_no_trailing_row_is_not_called_an_entry_level():
    v = bsl.split({"MU": _row(None, carry=True)}, {}, date(2026, 12, 24))
    md = bsl.home_markdown(v)
    assert "no trailing part" in md
    assert "entry level or a profit-lock level" not in md
    assert "held by the stop carried" in md


def test_single_holding_grammar():
    md = bsl.home_markdown(bsl.split({"MU": _row(None)}, {}, date(2026, 12, 24)))
    assert "this stop has no trailing part" in md and "these stops" not in md
    v = bsl.split({"META": _row(190.0), "MU": _row(None)}, {}, date(2026, 12, 24))
    md = bsl.home_markdown(v)
    assert "MU; it has no trailing part" in md
    assert "META; its trailing part stays at its level" in md

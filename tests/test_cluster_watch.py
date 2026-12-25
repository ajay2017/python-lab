"""stock_analyzer.cluster_watch: the group cap's line, fed by the REAL `group_cap.read` output.

C4a (docs/plans/cluster-weight-b-c.md section 10) retired the N1 C6 `largest_cluster_read` /
`cluster_read_text` pair; `group_line` renders the cap's own read. The exact strings and the golden-rule
scan over hand-built reads live in tests/test_group_cap_c4a.py; this file pins the contract with the
producer: a read that `group_cap.read` really returns (not a hand-built dict) renders every state, and
the line agrees with `group_cap.decide` on the same read.

Pure module; no streamlit, no db. Thresholds are read from constants, never typed here.
"""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import cluster_watch as cw
from stock_analyzer import group_cap
from stock_analyzer.constants import CORR_MIN_OBS_TRUSTED, GROUP_CEILING

TODAY = date(2026, 12, 21)                       # a Monday: the newest completed session is Fri 12-18
IDX = pd.bdate_range(end="2026-12-18", periods=60)


def _frame(noise, seed, n=60):
    rng = np.random.default_rng(seed)
    base = np.random.default_rng(1).normal(0, 0.02, 60)   # the shared market move
    r = base + rng.normal(0, noise, 60)
    close = 100 * np.cumprod(1 + r)
    return {"df": pd.DataFrame({"Close": close[-n:]}, index=IDX[-n:])}


def _book(weights, **frames):
    held = {t: frames[t] for t in weights}
    return group_cap.read(held, list(weights), weights, TODAY)


def test_a_real_group_over_the_cap_renders_the_held_call():
    rd = _book({"AAA": 20.0, "BBB": 16.0, "CCC": 10.0},
               AAA=_frame(0.002, 2), BBB=_frame(0.002, 3), CCC=_frame(0.05, 4))
    assert rd["state"] == "ok"
    txt = cw.group_line(rd)
    assert txt.startswith("🕸 Correlated-group cap: AAA, BBB move together and are 36.0% of your holdings")
    assert f"at or above your {GROUP_CEILING:g}% group cap" in txt
    assert "linked as of the Fri Dec 18 close" in txt
    assert group_cap.decide(rd, "AAA", held=True)["decision"] == group_cap.HELD


def test_a_real_group_under_the_cap_renders_the_clear_call():
    rd = _book({"AAA": 12.0, "BBB": 10.0, "CCC": 10.0},
               AAA=_frame(0.002, 2), BBB=_frame(0.002, 3), CCC=_frame(0.05, 4))
    txt = cw.group_line(rd)
    assert f"are 22.0% of your holdings" in txt and f"under your {GROUP_CEILING:g}% group cap" in txt
    assert group_cap.decide(rd, "AAA", held=True)["decision"] == group_cap.CLEAR


def test_a_real_book_with_no_group_says_no_add_is_held_and_when_a_new_buy_is():
    rd = _book({"AAA": 20.0, "CCC": 10.0}, AAA=_frame(0.05, 5), CCC=_frame(0.05, 6))
    assert rd["state"] == "ok" and rd["groups"] == []
    assert "so no add is held for group weight today; a new buy is held when" in cw.group_line(rd)


def test_a_real_short_history_holding_says_no_decision_and_when_it_clears():
    # AAA + BBB = 30% (under the cap); with NEW unmeasured the worst case is the whole 36% book
    rd = _book({"AAA": 18.0, "BBB": 12.0, "NEW": 6.0},
               AAA=_frame(0.002, 2), BBB=_frame(0.002, 3), NEW=_frame(0.002, 7, n=10))
    assert [u["ticker"] for u in rd["unmeasured"]] == ["NEW"]
    txt = cw.group_line(rd)
    assert "no buy or add decision today. NEW can't be measured yet" in txt
    assert txt.endswith(f" Clears when NEW has {CORR_MIN_OBS_TRUSTED} daily returns.")
    assert group_cap.decide(rd, "AAA", held=True)["decision"] == group_cap.NO_DECISION


def test_a_real_unpriced_holding_reads_unread_and_the_line_says_so():
    rd = group_cap.read({"AAA": _frame(0.002, 2), "BBB": _frame(0.002, 3)}, ["AAA", "BBB", "GONE"],
                        {"AAA": 20.0, "BBB": 10.0, "GONE": 5.0}, TODAY)
    assert rd["state"] == "unread"
    txt = cw.group_line(rd)
    assert "no buy or add decision today: the group check couldn't run (price data didn't load for GONE)." in txt
    assert txt.endswith("Every buy and add waits until it can.")


def test_no_holdings_is_not_applicable():
    assert cw.group_line(group_cap.read({}, [], {}, TODAY)) == "🕸 Correlated-group cap: not applicable: no holdings."


@pytest.mark.parametrize("bad", [None, {}, [], "x", 5, {"state": "ok"}, {"state": "unread", "reason": None}])
def test_group_line_never_raises_and_always_states_a_call_or_not_applicable(bad):
    txt = cw.group_line(bad)
    assert isinstance(txt, str) and txt.startswith("🕸 Correlated-group cap:")
    assert "no buy or add decision today" in txt


# -- parity: the line never claims a new buy is clear when the cap decides otherwise ------------------
def _bd(seed_noise=0.004):
    rng = np.random.default_rng(1)
    idx = pd.bdate_range("2026-09-01", "2026-12-18")
    n = len(idx)
    f1 = rng.normal(0, .02, n)
    f2 = rng.normal(0, .02, n)
    noise = lambda: rng.normal(0, seed_noise, n)

    def px(r):
        return pd.Series(100 * np.cumprod(1 + r), index=idx)
    closes = {"A": px(f1 + noise()), "B": px(f1 + noise()), "C": px(f2 + noise()),
              "D": px(rng.normal(0, .02, n))}
    held = {t: {"df": pd.DataFrame({"Close": c})} for t, c in closes.items()}
    cand = {"df": pd.DataFrame({"Close": px(0.5 * f1 + 0.5 * f2 + noise() * 0.3)})}
    return held, cand


def test_a_candidate_joining_a_singleton_and_a_group_is_held_while_adds_are_clear():
    held, cand = _bd()
    w = {"A": 15.0, "B": 15.0, "C": 6.0, "D": 64.0}
    rd = group_cap.read(held, list(w), w, TODAY)
    assert [(c["tickers"], c["lo"]) for c in rd["components"] if len(c["tickers"]) >= 2] == [(["A", "B"], 30.0)]
    txt = cw.group_line(rd)
    assert "No add to these two is held for group weight today; any size Grow Today gives one of them, " \
           "and any size Grow Today, 📋 Watchlist, 📈 Analysis, 🏠 Research or a buy email gives a new buy that moves with them, keeps the group " \
           "at or under 35% after the trade; a new buy is held when the holdings it " \
           "moves with together reach 35%, or when its link to them can't be measured." in txt
    assert "Buys and adds into this group" not in txt
    assert group_cap.decide(rd, "A", held=True)["decision"] == group_cap.CLEAR
    d = group_cap.decide(rd, "X", held=False, candidate=cand)
    assert d["decision"] == group_cap.HELD        # C (6%) + A, B (30%) = 36% at or above the cap


def test_a_no_group_book_still_holds_a_candidate_that_reaches_the_cap():
    held, cand = _bd()
    w = {"A": 20.0, "C": 20.0, "D": 60.0}
    rd = group_cap.read({k: held[k] for k in w}, list(w), w, TODAY)
    assert rd["state"] == "ok" and rd["groups"] == []
    txt = cw.group_line(rd)
    assert ", so no add is held for group weight today; a new buy is held when the holdings it moves " \
           "with together reach 35%, or when its links can't be measured. Any size Grow Today, 📋 Watchlist, 📈 Analysis, 🏠 Research or a buy email " \
           "gives a new buy keeps the holdings it moves with at or under 35% after the trade." in txt
    assert "no group limits a buy" not in txt
    assert group_cap.decide(rd, "X", held=False, candidate=cand)["decision"] == group_cap.HELD

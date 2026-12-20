"""ClusterWeightUncapped C1: stock_analyzer.group_cap (the correlated-group cap decision).

Pure module, not wired until C2 (docs/plans/cluster-weight-b-c.md). Thresholds come from
constants, never typed here. Synthetic closes: correlated names share one seeded random walk
plus small noise; independent names use their own seed.
"""
import copy
import math
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import corr_window, group_cap as gc, portfolio_intelligence, trend_hold
from stock_analyzer.constants import (
    CORR_HIGH_PAIRS_THRESHOLD,
    CORR_MIN_OBS_TRUSTED,
    GROUP_CEILING,
    GROUP_LINK_LOOKBACK_SESSIONS,
)

pytestmark = pytest.mark.fast

_ROOT = Path(__file__).resolve().parent.parent
MON = date(2026, 12, 21)          # newest completed session = Fri 2026-12-18
END = pd.Timestamp("2026-12-18")
CAP = GROUP_CEILING
NEED = CORR_MIN_OBS_TRUSTED

FORBIDDEN = ("awareness", "informational", "consider", "no limit on groups", "judgment",
             "may ", "heads-up", "sell", "trim", "$", "**")


# ── synthetic data ────────────────────────────────────────────────────────────
def _rets(seed, n):
    return np.random.default_rng(seed).normal(0.0, 0.01, n)


def _closes(ret, end=END):
    idx = pd.bdate_range(end=end, periods=len(ret) + 1)
    return pd.Series(100.0 * np.cumprod(1.0 + np.concatenate([[0.0], ret])), index=idx)


def _entry(series, key="df"):
    return {key: pd.DataFrame({"Close": series})}


def _book(families, n=200, noise=0.1, short=None):
    """families: list of ticker lists; one shared walk per family (corr ~ 0.99 within,
    ~0 across). short: {ticker: n_bars} keeps only the last bars of that ticker."""
    data = {}
    for fi, fam in enumerate(families):
        base = _rets(1000 + fi, n)
        for ti, t in enumerate(fam):
            r = base + noise * _rets(5000 + 17 * fi + ti, n) if len(fam) > 1 else base
            s = _closes(r)
            if short and t in short:
                s = s.iloc[-short[t]:]
            data[t] = _entry(s)
    return data


def _w(**kw):
    return dict(kw)


def _read(data, weights, today=MON, **kw):
    return gc.read(data, list(data), weights, today, **kw)


def _fill(data, weights, rest=0.5):
    """Weights for every held ticker not already given (small, so they never matter)."""
    out = dict(weights)
    for t in data:
        out.setdefault(t, rest)
    return out


# ── 1. calendar ───────────────────────────────────────────────────────────────
def test_session_ends_weekday_and_weekend():
    assert gc.session_ends(MON, 3) == [date(2026, 12, 18), date(2026, 12, 17), date(2026, 12, 16)]
    assert gc.session_ends(date(2026, 12, 19))[0] == date(2026, 12, 18)    # Saturday
    assert gc.session_ends(date(2026, 12, 20))[0] == date(2026, 12, 18)    # Sunday
    assert len(gc.session_ends(MON)) == GROUP_LINK_LOOKBACK_SESSIONS


def test_session_ends_holiday_dst_and_datetime():
    assert gc.session_ends(date(2026, 12, 25))[0] == date(2026, 12, 24)    # Christmas
    assert gc.session_ends(date(2026, 12, 26))[0] == date(2026, 12, 24)
    got = gc.session_ends(date(2026, 12, 28), 3)
    assert got == [date(2026, 12, 24), date(2026, 12, 23), date(2026, 12, 22)]   # 12-25 skipped
    assert gc.session_ends(date(2027, 3, 14))[0] == date(2027, 3, 12)      # DST change Sunday
    assert gc.session_ends(date(2027, 3, 15))[0] == date(2027, 3, 12)      # DST change Monday
    assert gc.session_ends(datetime(2026, 12, 21, 9, 45), 1) == [date(2026, 12, 18)]
    assert gc.session_ends(datetime(2026, 12, 21, 20, 0), 1) == [date(2026, 12, 18)]


@pytest.mark.parametrize("bad", [0, -3, True, False, 2.5, "5", None])
def test_session_ends_bad_k_reads_as_one(bad):
    assert gc.session_ends(MON, bad) == [date(2026, 12, 18)]


def test_names_and_ids():
    assert (gc.GROW_GATE_ID, gc.WATCH_GATE_ID) == ("G-39g", "G-39")
    assert (gc.CHECK_GROUP, gc.CHECK_GROUP_UNMEASURED, gc.CHECK_GROUP_UNREAD) == (
        "group", "group_unmeasured", "group_unread")
    assert (gc.CLEAR, gc.HELD, gc.NO_DECISION, gc.UNREAD) == ("clear", "held", "no_decision", "unread")


# ── 2. read: groups, boundary, never understated ──────────────────────────────
def _grp_book():
    data = _book([["ANT", "CRWD"], ["X"], ["Y"]])
    return data


def test_read_finds_the_group_and_singletons():
    data = _grp_book()
    r = _read(data, _fill(data, {"ANT": 20.0, "CRWD": 15.0}))
    assert r["state"] == "ok" and r["cap"] == CAP and r["need"] == NEED
    assert r["sessions"][0] == "2026-12-18" and r["as_of"] == "2026-12-18"
    assert [c["tickers"] for c in r["components"]][0] == ["ANT", "CRWD"]
    assert r["components"][0]["lo"] == 35.0
    assert r["groups"] == [0]
    assert r["member_of"]["ANT"] == r["member_of"]["CRWD"] == 0
    assert sorted(t for c in r["components"] for t in c["tickers"]) == ["ANT", "CRWD", "X", "Y"]
    assert r["unmeasured"] == [] and r["unmeasured_weight"] == 0.0
    assert set(r["closes"]) == {"ANT", "CRWD", "X", "Y"}
    assert r["closes"]["ANT"].index.max() <= END


def test_boundary_exactly_at_cap_is_held_and_just_under_is_clear():
    data = _grp_book()
    held = gc.decide(_read(data, _fill(data, {"ANT": 20.0, "CRWD": 15.0})), "ANT", held=True)
    assert held["decision"] == gc.HELD and held["check"] == gc.CHECK_GROUP
    assert held["lo"] == 35.0 == CAP
    under = gc.decide(_read(data, _fill(data, {"ANT": 20.0, "CRWD": 14.9})), "ANT", held=True)
    assert under["decision"] == gc.CLEAR and under["check"] is None and under["reason"] is None
    assert under["room"] == pytest.approx(CAP - 34.9)


@pytest.mark.parametrize("bad", [None, float("nan"), float("inf"), True, "12", "x"])
def test_unknown_member_weight_is_never_zero(bad):
    data = _grp_book()
    w = _fill(data, {"ANT": 20.0, "CRWD": bad})
    r = _read(data, w)
    assert r["held_weights"]["CRWD"] is None
    assert r["components"][r["member_of"]["ANT"]]["lo"] is None
    d = gc.decide(r, "ANT", held=True)
    assert d["decision"] == gc.NO_DECISION and d["check"] == gc.CHECK_GROUP_UNMEASURED
    assert "weight" in d["reason"]


def test_missing_member_weight_key_and_non_mapping_weights():
    data = _grp_book()
    w = _fill(data, {"ANT": 20.0})
    del_w = {k: v for k, v in w.items() if k != "CRWD"}
    assert gc.decide(_read(data, del_w), "ANT", held=True)["decision"] == gc.NO_DECISION
    r = gc.read(data, list(data), [1, 2], MON)
    assert r["state"] == "ok" and all(v is None for v in r["held_weights"].values())
    assert gc.decide(r, "ANT", held=True)["decision"] == gc.NO_DECISION


def test_unmeasured_holding_raises_hi_only():
    data = _book([["ANT", "CRWD"], ["X"], ["YNG"]], short={"YNG": 10})
    r = _read(data, _fill(data, {"ANT": 10.0, "CRWD": 10.0, "YNG": 14.0}))
    assert r["unmeasured"] == [{"ticker": "YNG", "reason": "short_history", "n_returns": 9,
                                "weight": 14.0}]
    assert r["unmeasured_weight"] == 14.0
    assert r["components"][0]["lo"] == 20.0            # lo never includes the unmeasured name
    d = gc.decide(r, "ANT", held=True)     # hi = the whole book (an unmeasured name could link anywhere)
    assert d["decision"] == gc.CLEAR and d["lo"] == 20.0 and d["hi"] == 34.5
    assert d["room"] == pytest.approx(0.5)
    r2 = _read(data, _fill(data, {"ANT": 10.0, "CRWD": 10.0, "YNG": 15.0}))   # whole book = 35.5
    d2 = gc.decide(r2, "ANT", held=True)
    assert d2["decision"] == gc.NO_DECISION and d2["check"] == gc.CHECK_GROUP_UNMEASURED
    assert "YNG" in d2["reason"] and "9 daily returns" in d2["reason"]


def test_range_hi_over_cap_lo_under_is_no_decision_and_lo_over_is_held():
    data = _book([["ANT", "CRWD"], ["X"], ["YNG"]], short={"YNG": 10})
    nd = gc.decide(_read(data, _fill(data, {"ANT": 17.0, "CRWD": 17.0, "YNG": 5.0})), "ANT", held=True)
    assert nd["decision"] == gc.NO_DECISION and nd["lo"] == 34.0 and nd["hi"] == 39.5
    firm = gc.decide(_read(data, _fill(data, {"ANT": 18.0, "CRWD": 17.0, "YNG": 5.0})), "ANT", held=True)
    assert firm["decision"] == gc.HELD and firm["check"] == gc.CHECK_GROUP


def test_unpriced_held_name_means_the_read_couldnt_run():
    data = _grp_book()
    data["GHOST"] = {"df": None}
    w = _fill(data, {"ANT": 10.0, "CRWD": 10.0, "GHOST": 3.0, "MISSING": 4.0})
    r = gc.read(data, list(data) + ["MISSING"], w, MON)
    assert r == {"state": "unread", "reason": "price data didn't load for GHOST, MISSING"}
    one = gc.read({}, ["ONLY"], {"ONLY": 5.0}, MON)         # the one-holding branch too
    assert one == {"state": "unread", "reason": "price data didn't load for ONLY"}


def test_held_young_name_is_no_decision_when_whole_book_at_cap():
    data = _book([["ANT", "CRWD"], ["X"], ["YNG"]], short={"YNG": 10})
    big = gc.decide(_read(data, {"ANT": 12.0, "CRWD": 12.0, "X": 6.0, "YNG": 5.0}), "YNG", held=True)
    assert big["decision"] == gc.NO_DECISION and big["hi"] == 35.0
    small = gc.decide(_read(data, {"ANT": 12.0, "CRWD": 12.0, "X": 5.0, "YNG": 5.0}), "YNG", held=True)
    assert small["decision"] == gc.CLEAR and small["room"] == pytest.approx(CAP - 34.0)


def test_held_ticker_not_in_the_read_is_no_decision():
    data = _grp_book()
    r = _read(data, _fill(data, {"ANT": 1.0, "CRWD": 1.0}))
    d = gc.decide(r, "ZZZ", held=True)
    assert d["decision"] == gc.NO_DECISION and "ZZZ" in d["reason"]


def test_held_singleton_clear_and_with_unmeasured_worst_case():
    data = _book([["ANT", "CRWD"], ["X"], ["YNG"]], short={"YNG": 10})
    r = _read(data, {"ANT": 10.0, "CRWD": 10.0, "X": 4.0, "YNG": 10.0})
    d = gc.decide(r, "X", held=True)               # whole book 34 < 35
    assert d["decision"] == gc.CLEAR and d["room"] == pytest.approx(1.0)
    r2 = _read(data, {"ANT": 10.0, "CRWD": 10.0, "X": 5.0, "YNG": 10.0})
    assert gc.decide(r2, "X", held=True)["decision"] == gc.NO_DECISION
    plain = _grp_book()
    rp = _read(plain, _fill(plain, {"X": 30.0}))
    dp = gc.decide(rp, "X", held=True)
    assert dp["decision"] == gc.CLEAR and dp["room"] is None


# ── 3. lookback (designed windows) ────────────────────────────────────────────
def _independent(tickers=("A", "B", "C", "D")):
    return _book([[t] for t in tickers])


_REAL_LINKS = gc._window_links


def _patch_links(monkeypatch, per_end, calls=None):
    """Keep the real matrix / coverage for each window, replace the links by `per_end[end]`."""
    real = _REAL_LINKS

    def fake(closes, end):
        m, cov, _links = real(closes, end)
        if calls is not None:
            calls.append(end)
        return m, cov, list(per_end.get(end, []))
    monkeypatch.setattr(gc, "_window_links", fake)


def test_independent_book_has_no_groups_so_designed_links_are_the_only_ones():
    data = _independent()
    r = _read(data, _fill(data, {}))
    assert r["groups"] == [] and all(len(c["tickers"]) == 1 for c in r["components"])


def test_lookback_oldest_window_link_counts_and_older_does_not(monkeypatch):
    data = _independent()
    ends = gc.session_ends(MON, 6)
    per_end = {ends[4]: [("A", "B", 0.7)],       # the K-th (oldest read) window
               ends[5]: [("C", "D", 0.9)]}       # one window older than K: never read
    calls = []
    _patch_links(monkeypatch, per_end, calls)
    r = _read(data, _fill(data, {}), k=5)
    comps = sorted(tuple(r["components"][i]["tickers"]) for i in r["groups"])
    assert comps == [("A", "B")]
    assert calls == gc.session_ends(MON, 5)      # exactly K windows, newest first
    # entry is immediate: the same link in the newest window only also counts
    _patch_links(monkeypatch, {ends[0]: [("A", "B", 0.7)]})
    r2 = _read(data, _fill(data, {}), k=5)
    assert [r2["components"][i]["tickers"] for i in r2["groups"]] == [["A", "B"]]
    # k = 1 reads the newest window only
    _patch_links(monkeypatch, {ends[4]: [("A", "B", 0.7)]})
    assert _read(data, _fill(data, {}), k=1)["groups"] == []


def test_lookback_keeps_max_corr_per_pair(monkeypatch):
    data = _independent()
    ends = gc.session_ends(MON, 5)
    _patch_links(monkeypatch, {ends[0]: [("A", "B", 0.7)], ends[2]: [("A", "B", 0.9)]})
    r = _read(data, _fill(data, {}))
    assert r["components"][r["groups"][0]]["links"] == [("A", "B", 0.9)]


def test_chain_member_stays_while_link_in_a_recent_window_and_reflows_after(monkeypatch):
    data = _independent(("ANT", "CRWD", "SNDK", "Z"))
    ends = gc.session_ends(MON, 5)
    w = _fill(data, {"ANT": 12.0, "CRWD": 12.0, "SNDK": 11.0})
    full = {e: [("ANT", "CRWD", 0.8)] for e in ends}
    _patch_links(monkeypatch, {**full, **{e: [("ANT", "CRWD", 0.8), ("ANT", "SNDK", 0.7)] for e in ends[:3]}})
    r = _read(data, w)
    assert [r["components"][i]["tickers"] for i in r["groups"]] == [["ANT", "CRWD", "SNDK"]]
    d = gc.decide(r, "SNDK", held=True)           # chain member is held with the group (35.0)
    assert d["decision"] == gc.HELD and d["group"] == ["ANT", "CRWD", "SNDK"]
    _patch_links(monkeypatch, full)                # the ANT-SNDK link is in none of the K windows
    r2 = _read(data, w)
    assert [r2["components"][i]["tickers"] for i in r2["groups"]] == [["ANT", "CRWD"]]
    assert gc.decide(r2, "SNDK", held=True)["decision"] == gc.CLEAR


def test_links_touching_an_unmeasured_ticker_are_ignored(monkeypatch):
    data = _book([["A"], ["B"], ["YNG"]], short={"YNG": 10})
    ends = gc.session_ends(MON, 5)
    _patch_links(monkeypatch, {ends[1]: [("A", "YNG", 0.9)]})
    r = _read(data, _fill(data, {}))
    assert r["groups"] == [] and [u["ticker"] for u in r["unmeasured"]] == ["YNG"]


def test_k1_parity_with_correlation_clusters():
    data = _book([["A", "B", "C"], ["D", "E"], ["F"], ["G"]], short={"B": 60, "E": 45})
    r = _read(data, _fill(data, {}), k=1)
    got = sorted(tuple(r["components"][i]["tickers"]) for i in r["groups"])
    trunc = {t: {"df": pd.DataFrame({"Close": gc._trunc(gc._closes_of(e), END)})} for t, e in data.items()}
    m = corr_window.corr_matrix(trunc)
    cov = corr_window.corr_coverage(trunc)
    assert cov["n_obs"] >= NEED
    want = sorted(tuple(c["tickers"]) for c in portfolio_intelligence.correlation_clusters(m))
    assert got == want and len(want) == 2


# ── 4. candidates ─────────────────────────────────────────────────────────────
def _cand_book():
    # F1 = {ANT, CRWD} group, F2 = {SNDK} singleton, F3 = {OKTA, X} group, F4 = {Y}
    data = _book([["ANT", "CRWD"], ["SNDK"], ["OKTA", "X"], ["Y"]])
    return data


def _cand_like(fam_seeds, n=200, noise=0.05, seed=9000, bars=None, key="df"):
    base = sum(_rets(1000 + fi, n) for fi in fam_seeds)
    s = _closes(base + noise * _rets(seed, n))
    if bars:
        s = s.iloc[-bars:]
    return _entry(s, key)


def test_candidate_linked_to_a_singleton_forms_a_group_of_two():
    data = _cand_book()
    r = _read(data, _fill(data, {"ANT": 10.0, "CRWD": 10.0, "SNDK": 35.0, "OKTA": 1.0, "X": 1.0}))
    d = gc.decide(r, "NEW", held=False, candidate=_cand_like([1]))
    assert d["decision"] == gc.HELD and d["lo"] == 35.0 and d["check"] == gc.CHECK_GROUP
    assert d["group"] == ["SNDK", "NEW"] and [t for t, _c in d["linked_to"]] == ["SNDK"]
    assert d["linked_to"][0][1] >= CORR_HIGH_PAIRS_THRESHOLD
    assert "NEW moves with SNDK" in d["reason"]
    assert "Not buying today" in d["reason"]


def test_candidate_clear_when_its_group_fits_and_unlinked_when_independent():
    data = _cand_book()
    r = _read(data, _fill(data, {"ANT": 10.0, "CRWD": 10.0, "SNDK": 20.0, "OKTA": 1.0, "X": 1.0}))
    d = gc.decide(r, "NEW", held=False, candidate=_cand_like([1]))
    assert d["decision"] == gc.CLEAR and d["room"] == pytest.approx(CAP - 20.0)
    free = gc.decide(r, "FREE", held=False, candidate=_entry(_closes(_rets(77, 200))))
    assert free["decision"] == gc.CLEAR and free["group"] == [] and free["room"] is None
    assert free["lo"] == 0.0 and free["linked_to"] == []


def test_candidate_bridging_two_groups_merges_their_weights():
    data = _cand_book()
    r0, r1 = _rets(1000, 200), _rets(1001, 200)       # each name carries a dose of the other walk,
    data["ANT"] = _entry(_closes(r0 + 0.3 * r1 + 0.1 * _rets(5000, 200)))   # so the candidate's
    data["CRWD"] = _entry(_closes(r0 + 0.3 * r1 + 0.1 * _rets(5001, 200)))  # r0 + r1 clears the line
    data["SNDK"] = _entry(_closes(r1 + 0.3 * r0))                           # with both groups
    w = _fill(data, {"ANT": 10.0, "CRWD": 10.0, "SNDK": 14.0, "OKTA": 1.0, "X": 1.0})
    r = _read(data, w)
    assert r["member_of"]["ANT"] == r["member_of"]["CRWD"] != r["member_of"]["SNDK"]
    cand = _cand_like([0, 1])            # moves with both the ANT/CRWD walk and the SNDK walk
    d = gc.decide(r, "BR", held=False, candidate=cand)
    assert {t for t, _c in d["linked_to"]} >= {"ANT", "CRWD", "SNDK"}
    assert d["lo"] == 34.0 and d["decision"] == gc.CLEAR      # 20 + 14, one under the cap
    assert d["group"] == ["ANT", "CRWD", "SNDK", "BR"]
    w["SNDK"] = 15.0
    d2 = gc.decide(_read(data, w), "BR", held=False, candidate=cand)
    assert d2["lo"] == 35.0 and d2["decision"] == gc.HELD


def test_candidate_unmeasured_pair_worst_case_fits_or_breaches():
    data = _cand_book()
    young = _cand_like([1], bars=10)      # 9 returns: every pair is unmeasured
    r = _read(data, _fill(data, {"ANT": 10.0, "CRWD": 10.0, "SNDK": 5.0, "OKTA": 1.0, "X": 1.0, "Y": 1.0}))
    d = gc.decide(r, "IPO", held=False, candidate=young)
    # worst case: every component could join: 20 + 5 + 2 + 1 = 28 < 35
    assert d["decision"] == gc.CLEAR and d["hi"] == 28.0 and d["lo"] == 0.0
    assert d["room"] == pytest.approx(CAP - 28.0)
    r2 = _read(data, _fill(data, {"ANT": 15.0, "CRWD": 10.0, "SNDK": 8.0, "OKTA": 1.0, "X": 1.0, "Y": 1.0}))
    d2 = gc.decide(r2, "IPO", held=False, candidate=young)
    assert d2["decision"] == gc.NO_DECISION and d2["check"] == gc.CHECK_GROUP_UNMEASURED
    assert d2["hi"] == 36.0 and "IPO has fewer than" in d2["reason"]
    assert str(NEED) in d2["reason"]


def test_candidate_none_means_every_pair_is_unmeasured():
    data = _cand_book()
    r = _read(data, _fill(data, {"ANT": 15.0, "CRWD": 15.0, "SNDK": 5.0, "OKTA": 1.0, "X": 1.0, "Y": 1.0}))
    d = gc.decide(r, "NODATA", held=False, candidate=None)
    assert d["decision"] == gc.NO_DECISION and "NODATA has no price data" in d["reason"]
    r2 = _read(data, _fill(data, {"ANT": 5.0, "CRWD": 5.0, "SNDK": 5.0, "OKTA": 1.0, "X": 1.0, "Y": 1.0}))
    assert gc.decide(r2, "NODATA", held=False, candidate=None)["decision"] == gc.CLEAR
    assert gc.decide(r2, "NODATA", held=False, candidate="junk")["decision"] == gc.CLEAR


def test_etf_shaped_candidate_and_held_etf_behave_the_same():
    data = _cand_book()
    data["QQQX"] = _cand_like([1], seed=4242, key="history")        # held ETF, history-keyed
    r = _read(data, _fill(data, {"ANT": 5.0, "CRWD": 5.0, "SNDK": 20.0, "QQQX": 15.0}))
    assert r["member_of"]["SNDK"] == r["member_of"]["QQQX"]
    d = gc.decide(r, "SNDK", held=True)
    assert d["decision"] == gc.HELD and d["lo"] == 35.0
    etf_cand = {"history": _cand_like([0], seed=31)["df"]}
    c = gc.decide(r, "SPYX", held=False, candidate=etf_cand)
    assert c["decision"] == gc.CLEAR and {t for t, _ in c["linked_to"]} == {"ANT", "CRWD"}


def test_candidate_link_in_an_older_window_still_counts():
    data = _cand_book()
    w = _fill(data, {"SNDK": 40.0})
    sndk_ret = _rets(1001, 200)
    # moves with SNDK, except one huge own move on the newest session: the newest window's
    # correlation collapses, the window ending one session earlier still links (K = 5)
    rets = np.concatenate([sndk_ret[:-1], [0.6]])
    cand = _entry(_closes(rets))
    d = gc.decide(_read(data, w), "FADE", held=False, candidate=cand)
    assert d["decision"] == gc.HELD and d["linked_to"][0][0] == "SNDK"
    # a read of the newest window alone (k = 1) doesn't see that link
    d1 = gc.decide(_read(data, w, k=1), "FADE", held=False, candidate=cand)
    assert d1["decision"] == gc.CLEAR and d1["linked_to"] == []


# ── 5. read failure states ────────────────────────────────────────────────────
def test_not_applicable_and_single_holding():
    assert gc.read({}, [], {}, MON) == {"state": "not_applicable"}
    assert gc.read({}, [None, "  "], {}, MON) == {"state": "not_applicable"}
    d = gc.decide({"state": "not_applicable"}, "NEW", held=False)
    assert d["decision"] == gc.CLEAR and d["room"] is None
    one = _book([["ONLY"]])
    r = gc.read(one, ["ONLY"], {"ONLY": 12.0}, MON)
    assert r["state"] == "ok" and r["groups"] == [] and r["components"][0]["tickers"] == ["ONLY"]
    assert r["unmeasured"] == []
    cl = gc.decide(r, "NEW", held=False, candidate=_entry(_closes(_rets(5, 200))))
    assert cl["decision"] == gc.CLEAR


def test_single_young_holding_is_unmeasured_not_unread():
    one = _book([["ONLY"]], short={"ONLY": 8})
    r = gc.read(one, ["ONLY"], {"ONLY": 12.0}, MON)
    assert r["state"] == "ok" and r["components"] == []
    assert r["unmeasured"][0]["reason"] == "short_history" and r["unmeasured_weight"] == 12.0


def test_read_unread_states(monkeypatch):
    data = _grp_book()
    w = _fill(data, {})
    r = gc.read(data, None, w, MON)
    assert r == {"state": "unread", "reason": "the holdings list couldn't be read"}
    assert gc.read(data, "ANT", w, MON)["state"] == "unread"
    # two held, one has no prices
    two = {"A": _book([["A"]])["A"], "B": {"df": None}}
    r2 = gc.read(two, ["A", "B"], {"A": 1, "B": 1}, MON)
    assert r2["state"] == "unread" and "fewer than 2 holdings" in r2["reason"]
    # the holding list is fine but the sample's size can't be read
    mon = _grp_book()
    monkeypatch.setattr(corr_window, "corr_coverage", lambda *a, **k: {"n_obs": None, "left_out": []})
    r4 = _read(mon, _fill(mon, {}))
    assert r4["state"] == "unread"
    assert r4["reason"] == "the number of shared daily returns couldn't be read"


def _staggered(shared_positions, n=100):
    """Two counted names (each >= NEED returns) whose bars share only `shared_positions`."""
    a_full, b_full = _closes(_rets(1, n)), _closes(_rets(2, n))
    a_pos = sorted(set(range(0, 62, 2)) | set(shared_positions))
    b_pos = sorted(set(range(1, 62, 2)) | set(shared_positions))
    return {"A": _entry(a_full.iloc[a_pos]), "B": _entry(b_full.iloc[b_pos])}


def test_read_unread_when_two_counted_names_share_too_few_dates():
    r0 = gc.read(_staggered([]), ["A", "B"], {"A": 1, "B": 1}, MON)
    assert r0 == {"state": "unread", "reason": f"only 0 shared daily returns, {NEED} needed"}
    r1 = gc.read(_staggered([61, 63]), ["A", "B"], {"A": 1, "B": 1}, MON)
    assert r1 == {"state": "unread", "reason": f"only 1 shared daily return, {NEED} needed"}


def test_read_unread_flat_closes_all_nan_matrix():
    idx = pd.bdate_range(end=END, periods=60)
    flat = {t: _entry(pd.Series(50.0, index=idx)) for t in ("A", "B", "C")}
    r = gc.read(flat, list(flat), {"A": 1, "B": 1, "C": 1}, MON)
    assert r["state"] == "unread"
    assert r["reason"] == "the correlations couldn't be computed from the price data"


def test_read_unread_on_exception(monkeypatch):
    data = _grp_book()

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(corr_window, "corr_matrix", boom)
    r = _read(data, _fill(data, {}))
    assert r == {"state": "unread", "reason": "the group check didn't complete"}


def test_unread_decides_hold_for_held_and_candidates_and_grow_moves_everything(monkeypatch):
    r = {"state": "unread", "reason": "the group check didn't complete"}
    for held in (True, False):
        d = gc.decide(r, "ANT", held=held, candidate=None)
        assert d["decision"] == gc.UNREAD and d["check"] == gc.CHECK_GROUP_UNREAD
        assert d["reason"].startswith("No buy decision on correlated groups today")
        assert d["clears_when"] == "the group check can run"
    for bad in (None, "x", {"state": "weird"}, {}):
        assert gc.decide(bad, "ANT", held=False)["decision"] == gc.UNREAD
    grow = _grow()
    out = gc.apply_to_grow(grow, r)
    assert out["new_picks"] == [] and out["add_positions"] == []
    recs = out["group_held_picks"] + out["group_held_adds"]
    assert len(recs) == 3 and all(x["gate_id"] is None and x["check"] == gc.CHECK_GROUP_UNREAD for x in recs)
    assert out["group_cap"] == {"state": "unread", "as_of": None}


def test_decide_never_raises(monkeypatch):
    r = _read(_grp_book(), {"ANT": 1.0})
    r["components"] = None                                   # malformed read
    d = gc.decide(r, "ANT", held=True)
    assert d["decision"] == gc.UNREAD
    assert gc.decide(r, None, held=False)["decision"] == gc.UNREAD


# ── 6. time context ───────────────────────────────────────────────────────────
def test_saturday_read_uses_no_bar_dated_saturday_and_a_later_visit_does():
    n = 60
    a_r, b_r = _rets(11, n), _rets(12, n)
    a, b = _closes(a_r), _closes(b_r)
    sat = pd.Timestamp("2026-12-19")
    a_sat = pd.concat([a, pd.Series([a.iloc[-1] * 1.8], index=[sat])])    # same huge move
    b_sat = pd.concat([b, pd.Series([b.iloc[-1] * 1.8], index=[sat])])
    data = {"A": _entry(a_sat), "B": _entry(b_sat)}
    w = {"A": 1.0, "B": 1.0}
    r = gc.read(data, ["A", "B"], w, date(2026, 12, 19))               # Saturday visit
    assert r["state"] == "ok" and r["groups"] == [] and r["as_of"] == "2026-12-18"
    assert r["closes"]["A"].index.max() == END
    assert gc.read(data, ["A", "B"], w, date(2026, 12, 20))["groups"] == []        # Sunday
    assert gc.read(data, ["A", "B"], w, MON)["groups"] == []                       # Monday 09:45
    # control: a Tuesday visit sees the Saturday-dated bar (Mon 12-21 is the newest session)
    ctl = gc.read(data, ["A", "B"], w, date(2026, 12, 22))
    assert ctl["state"] == "ok" and len(ctl["groups"]) == 1


def test_same_answer_at_any_clock_time_on_a_weekday():
    data = _grp_book()
    w = _fill(data, {"ANT": 20.0, "CRWD": 15.0})
    a = gc.read(data, list(data), w, datetime(2026, 12, 21, 9, 45))
    b = gc.read(data, list(data), w, datetime(2026, 12, 21, 15, 0))
    c = gc.read(data, list(data), w, datetime(2026, 12, 21, 20, 0))
    assert gc.signature(a) == gc.signature(b) == gc.signature(c)


# ── 7. wording ────────────────────────────────────────────────────────────────
def _all_decisions():
    out = []
    data = _cand_book()
    young = _cand_like([1], bars=10)
    books = [
        _fill(data, {"ANT": 20.0, "CRWD": 15.0}),                       # firm hold
        _fill(data, {"ANT": 10.0, "CRWD": 10.0}),                       # clear
        _fill(data, {"ANT": 10.0, "CRWD": None}),                       # weight unknown
        _fill(data, {"ANT": 15.0, "CRWD": 15.0, "SNDK": 8.0}),          # worst case breaches
    ]
    for w in books:
        r = _read(data, w)
        for t in ("ANT", "SNDK", "Y"):
            out.append(gc.decide(r, t, held=True))
        for cand in (_cand_like([1]), _cand_like([0, 1]), young, None, _entry(_closes(_rets(3, 200)))):
            out.append(gc.decide(r, "NEW", held=False, candidate=cand))
    yd = _book([["ANT", "CRWD"], ["X"], ["YNG"]], short={"YNG": 10})
    yr = _read(yd, {"ANT": 17.0, "CRWD": 17.0, "X": 1.0, "YNG": 5.0})
    out += [gc.decide(yr, "ANT", held=True), gc.decide(yr, "YNG", held=True),
            gc.decide(yr, "ZZZ", held=True)]
    ghost = dict(yd, GHOST={"df": None})
    gr = gc.read(ghost, list(ghost), {"ANT": 17.0, "CRWD": 17.0, "X": 1.0, "YNG": 5.0, "GHOST": 3.0}, MON)
    out.append(gc.decide(gr, "ANT", held=True))
    out.append(gc.decide({"state": "unread", "reason": "the group check didn't complete"}, "A", held=True))
    out.append(gc.decide({"state": "not_applicable"}, "A", held=True))
    return out


def test_every_decision_text_is_plain_and_decides():
    seen = set()
    for d in _all_decisions():
        seen.add(d["decision"])
        for key in ("reason", "clears_when"):
            txt = d[key]
            if txt is None:
                assert d["decision"] == gc.CLEAR
                continue
            low = txt.lower()
            for bad in FORBIDDEN:
                assert bad not in low, (bad, txt)
            assert txt
    assert seen == {gc.CLEAR, gc.HELD, gc.NO_DECISION, gc.UNREAD}


def test_decision_texts_name_the_cap_and_numbers():
    data = _cand_book()
    r = _read(data, _fill(data, {"ANT": 20.0, "CRWD": 16.0}))
    d = gc.decide(r, "ANT", held=True)
    assert d["reason"] == (f"Not an add today: ANT is in a correlated group (ANT, CRWD) at 36.0% of "
                           f"your book, at or above your {CAP:g}% group cap.")
    assert d["clears_when"] == f"the group is under {CAP:g}% of your book"
    nd = gc.decide(r, "X", held=True)
    assert nd["decision"] == gc.CLEAR


# ── fix round 1 ───────────────────────────────────────────────────────────────
def _probe_book(ant):
    """The reviewer's probe: CRWD + OKTA linked, SNDK alone, Z big, plus ANT (the odd one)."""
    data = _book([["CRWD", "OKTA"], ["SNDK"], ["Z"]])
    data["ANT"] = ant
    return data


_PROBE_W = {"CRWD": 12.0, "OKTA": 12.0, "SNDK": 11.0, "Z": 40.0, "ANT": 7.4}


def test_f1_unpriced_holding_makes_the_whole_read_unread():
    data = _probe_book({"df": None})
    r = _read(data, _PROBE_W)
    assert r == {"state": "unread", "reason": "price data didn't load for ANT"}
    for held in (True, False):
        d = gc.decide(r, "CRWD", held=held)
        assert d["decision"] == gc.UNREAD and d["check"] == gc.CHECK_GROUP_UNREAD
        assert "ANT" in d["reason"]


def test_f1_young_holding_makes_the_worst_case_the_whole_book():
    ant = _entry(_closes(_rets(2222, 200)).iloc[-10:])
    data = _probe_book(ant)
    r = _read(data, _PROBE_W)
    assert r["state"] == "ok" and [u["ticker"] for u in r["unmeasured"]] == ["ANT"]
    d = gc.decide(r, "CRWD", held=True)                       # 24 + the rest could all be one group
    assert d["decision"] == gc.NO_DECISION and d["check"] == gc.CHECK_GROUP_UNMEASURED
    assert d["lo"] == 24.0 and d["hi"] == pytest.approx(82.4)
    assert "ANT can't be measured yet (9 daily returns, 20 needed)" in d["reason"]
    assert gc.decide(r, "SNDK", held=True)["decision"] == gc.NO_DECISION     # a singleton too
    free = gc.decide(r, "FREE", held=False, candidate=_entry(_closes(_rets(77, 200))))
    assert free["decision"] == gc.NO_DECISION and free["hi"] == pytest.approx(82.4)
    assert "ANT" in free["reason"]
    # a firm hold still beats no decision
    firm = _read(data, dict(_PROBE_W, CRWD=20.0, OKTA=15.0))
    assert gc.decide(firm, "CRWD", held=True)["decision"] == gc.HELD
    cand = _cand_like([0], seed=31)       # not linked to this book: its walk is family 0 of _book
    assert gc.decide(firm, "NEW", held=False, candidate=cand)["decision"] == gc.HELD


def test_f1_no_unmeasured_holding_keeps_the_old_room_behaviour():
    data = _probe_book(_entry(_closes(_rets(2222, 200))))
    r = _read(data, _PROBE_W)
    assert r["unmeasured"] == [] and r["unmeasured_weight"] == 0.0
    d = gc.decide(r, "CRWD", held=True)
    assert d["decision"] == gc.CLEAR and d["room"] == pytest.approx(CAP - 24.0)
    s = gc.decide(r, "SNDK", held=True)
    assert s["decision"] == gc.CLEAR and s["room"] is None


def test_f2_candidate_hold_text_names_each_linked_group():
    data = _cand_book()
    r0, r1 = _rets(1000, 200), _rets(1001, 200)
    data["ANT"] = _entry(_closes(r0 + 0.3 * r1 + 0.1 * _rets(5000, 200)))
    data["CRWD"] = _entry(_closes(r0 + 0.3 * r1 + 0.1 * _rets(5001, 200)))
    data["SNDK"] = _entry(_closes(r1 + 0.3 * r0))
    r = _read(data, _fill(data, {"ANT": 10.0, "CRWD": 10.0, "SNDK": 15.0}))
    d = gc.decide(r, "BR", held=False, candidate=_cand_like([0, 1]))
    assert d["decision"] == gc.HELD and d["lo"] == 35.0
    names = [t for t, _c in d["linked_to"]]
    top = {}
    for t, c in d["linked_to"]:
        top.setdefault(r["member_of"][t], (t, c))
    (x, c1), (y, c2) = sorted(top.values(), key=lambda v: -v[1])
    assert d["reason"] == (f"Not buying today: BR moves with {x} ({c1:.2f}) and {y} ({c2:.2f}), "
                           f"joining groups that together are 35.0% of your book, at or above "
                           f"your {CAP:g}% group cap.")
    assert len(names) >= 3          # every linked name is still reported
    big = _read(data, _fill(data, {"SNDK": 35.0}))                 # one linked group: text unchanged
    one = gc.decide(big, "S", held=False, candidate=_cand_like([1]))
    assert one["decision"] == gc.HELD
    assert one["reason"].startswith("Not buying today: S moves with SNDK (")
    assert "whose group is 35.0% of your book" in one["reason"] and "joining" not in one["reason"]


def test_f3_signature_changes_when_a_group_crosses_the_cap():
    data = _grp_book()
    under = gc.signature(_read(data, _fill(data, {"ANT": 20.0, "CRWD": 14.96})))
    over = gc.signature(_read(data, _fill(data, {"ANT": 20.0, "CRWD": 15.02})))
    assert under != over                      # lo 34.96 vs 35.02: both round to 35.0
    assert under[2] == ((("ANT", "CRWD"), 35.0, False),) and over[2] == ((("ANT", "CRWD"), 35.0, True),)
    unk = gc.signature(_read(data, _fill(data, {"ANT": 20.0, "CRWD": None})))
    assert unk[2] == ((("ANT", "CRWD"), None, None),)
    young = _book([["ANT", "CRWD"], ["X"], ["YNG"]], short={"YNG": 10})
    s1 = gc.signature(_read(young, _fill(young, {"ANT": 10.0, "CRWD": 10.0})))
    s2 = gc.signature(_read(_grp_book(), _fill(_grp_book(), {"ANT": 10.0, "CRWD": 10.0})))
    assert s1[-1] is True and s2[-1] is False


def test_f4_tz_aware_today_is_read_in_new_york():
    utc = datetime(2026, 12, 22, 1, 30, tzinfo=timezone.utc)       # Mon 12-21 20:30 ET
    assert gc.session_ends(utc, 1) == [date(2026, 12, 18)]         # not Mon 12-21
    assert gc.session_ends(datetime(2026, 12, 22, 1, 30), 1) == [date(2026, 12, 21)]   # naive: as given
    assert gc.session_ends(date(2026, 12, 22), 1) == [date(2026, 12, 21)]
    east = datetime(2026, 12, 21, 20, 30, tzinfo=timezone.utc).astimezone(
        __import__("zoneinfo").ZoneInfo("America/New_York"))
    assert gc.session_ends(east, 1) == [date(2026, 12, 18)]
    data = _grp_book()
    r = gc.read(data, list(data), _fill(data, {}), utc)
    assert r["sessions"][0] == "2026-12-18"


def test_f5_a_flat_holding_is_unmeasured_and_holds_the_others():
    idx = pd.bdate_range(end=END, periods=100)
    data = _book([["ANT", "CRWD"], ["X"]])
    data["FLAT"] = _entry(pd.Series(50.0, index=idx))
    w = {"ANT": 10.0, "CRWD": 10.0, "X": 5.0, "FLAT": 30.0}
    r = _read(data, w)
    assert r["state"] == "ok"
    assert r["unmeasured"] == [{"ticker": "FLAT", "reason": "flat", "n_returns": 99, "weight": 30.0}]
    assert "FLAT" not in r["member_of"] and "FLAT" not in r["closes"]
    d = gc.decide(r, "ANT", held=True)
    assert d["decision"] == gc.NO_DECISION
    assert "FLAT can't be measured yet (its price didn't move, so its correlation can't be measured)" in d["reason"]
    small = _read(data, {"ANT": 10.0, "CRWD": 10.0, "X": 5.0, "FLAT": 5.0})     # whole book 30 < 35
    assert gc.decide(small, "ANT", held=True)["decision"] == gc.CLEAR


# ── fix round 1: tests the reviewer found missing ─────────────────────────────
def _extend(entry, bars):
    s = gc._closes_of(entry)
    for dt, mult in bars:
        s = pd.concat([s, pd.Series([s.iloc[-1] * mult], index=[pd.Timestamp(dt)])])
    return _entry(s)


def test_candidate_bars_dated_today_or_on_a_weekend_are_ignored():
    data = _cand_book()
    sat_mon = [("2026-12-19", 1.8), ("2026-12-21", 1.8)]          # Saturday and Monday bars
    data["SNDK"] = _extend(data["SNDK"], sat_mon)
    w = _fill(data, {"SNDK": 40.0})
    cand = _extend(_entry(_closes(_rets(4321, 200))), sat_mon)     # independent, then the same jumps
    for today in (date(2026, 12, 20), MON):                        # Sunday, and Monday = the bar's day
        r = _read(data, w, today=today)
        d = gc.decide(r, "NEW", held=False, candidate=cand)
        assert d["decision"] == gc.CLEAR and d["linked_to"] == [], today
    r2 = _read(data, w, today=date(2026, 12, 22))                  # control: Tuesday sees both bars
    d2 = gc.decide(r2, "NEW", held=False, candidate=cand)
    assert d2["decision"] == gc.HELD and d2["linked_to"][0][0] == "SNDK"


def test_candidate_is_no_decision_when_a_linked_groups_weight_is_unknown():
    data = _cand_book()
    r = _read(data, _fill(data, {"SNDK": None}))
    d = gc.decide(r, "NEW", held=False, candidate=_cand_like([1]))
    assert d["decision"] == gc.NO_DECISION and d["check"] == gc.CHECK_GROUP_UNMEASURED
    assert d["lo"] is None and "weight" in d["reason"]


def test_older_window_needs_the_per_pair_shared_return_floor():
    n = 100
    ra = _rets(61, n)
    rb = ra + 0.02 * _rets(62, n)                 # co-moving, so high corr whenever measured
    ra, rb = ra.copy(), rb.copy()
    ra[-1], rb[-1] = 0.5, -0.4                    # the newest session breaks the link
    a_full, b_full = _closes(ra), _closes(rb)
    a_pos = sorted(set(range(0, 80, 2)) | set(range(80, 101)))      # shared: the last 21 bars only
    b_pos = sorted(set(range(1, 80, 2)) | set(range(80, 101)))
    data = {"A": _entry(a_full.iloc[a_pos]), "B": _entry(b_full.iloc[b_pos])}
    # without the floor the window ending 12-17 would link them: 19 shared returns, corr high
    prev = pd.Timestamp("2026-12-17")
    ta = {t: {"df": pd.DataFrame({"Close": gc._trunc(gc._closes_of(e), prev)})} for t, e in data.items()}
    assert corr_window.corr_matrix(ta).loc["A", "B"] >= CORR_HIGH_PAIRS_THRESHOLD
    assert corr_window.corr_coverage(ta)["n_obs"] < NEED
    r = gc.read(data, ["A", "B"], {"A": 20.0, "B": 20.0}, MON)
    assert r["state"] == "ok" and r["groups"] == []
    assert gc.decide(r, "A", held=True)["decision"] == gc.CLEAR


# ── 8. apply_to_grow ──────────────────────────────────────────────────────────
def _grow():
    return {
        "tone": "bull", "entry_hold": None,
        "new_picks": [
            {"ticker": "NEW", "price": 10.0, "composite_score": 70, "score": 66, "sector": "Tech",
             "asset_type": "stock", "sizing": {"shares": 3}},
            {"ticker": "FREE", "price": 20.0, "composite_score": 71, "score": 67, "sector": "Energy",
             "asset_type": "stock", "sizing": {"shares": 2}},
        ],
        "add_positions": [
            {"ticker": "ANT", "score": 80, "sector": "Tech", "asset_type": "stock",
             "sizing": {"shares": 1}},
        ],
        "overflow_picks": [{"ticker": "OVR"}], "flat_day_held": [{"ticker": "FLT"}],
    }


def _grow_read():
    data = _cand_book()
    return _read(data, _fill(data, {"ANT": 20.0, "CRWD": 15.0, "SNDK": 10.0})), data


def test_apply_to_grow_moves_held_picks_and_adds_and_keeps_clear_ones():
    r, _ = _grow_read()
    grow = _grow()
    before = copy.deepcopy(grow)
    cands = {"NEW": _cand_like([0]), "FREE": _entry(_closes(_rets(77, 200)))}
    out = gc.apply_to_grow(grow, r, cands, {"ANT": 55.5})
    assert grow == before                                  # never mutated
    assert [p["ticker"] for p in out["new_picks"]] == ["FREE"]
    assert out["add_positions"] == []
    assert out["overflow_picks"] == grow["overflow_picks"] and out["flat_day_held"] == grow["flat_day_held"]
    pick, add = out["group_held_picks"][0], out["group_held_adds"][0]
    assert pick["ticker"] == "NEW" and pick["gate_id"] == "G-39g" and pick["check"] == gc.CHECK_GROUP
    assert pick["gate_value"] == 35.0 and pick["gate_threshold"] == CAP and pick["counterfactual"] is True
    assert pick["momentum_score"] == 66 and pick["composite_score"] == 70 and pick["price"] == 10.0
    assert add["ticker"] == "ANT" and add["composite_score"] == 80 and add["momentum_score"] is None
    assert add["price"] == 55.5
    for card in out["group_held_pick_cards"] + out["group_held_add_cards"]:
        assert "sizing" not in card
    assert out["group_held_pick_cards"][0]["ticker"] == "NEW"
    assert out["group_cap"] == {"state": "ok", "as_of": "2026-12-18"}


def test_apply_to_grow_record_keys_match_trend_hold_held_item():
    r, _ = _grow_read()
    out = gc.apply_to_grow(_grow(), r, {"NEW": _cand_like([0])})
    ref = trend_hold._held_item({}, {"check": "c", "reason": "r", "clears_when": "w"}, None)
    for rec in out["group_held_picks"] + out["group_held_adds"]:
        assert set(rec) == set(ref)


def test_apply_to_grow_gate_id_only_for_a_firm_hold():
    data = _book([["ANT", "CRWD"], ["X"], ["YNG"]], short={"YNG": 10})
    r = _read(data, _fill(data, {"ANT": 17.0, "CRWD": 17.0, "YNG": 5.0}))      # hi over, lo under
    grow = {"new_picks": [{"ticker": "NEW", "sizing": {}}], "add_positions": [{"ticker": "ANT", "score": 70}]}
    out = gc.apply_to_grow(grow, r, {})
    recs = out["group_held_picks"] + out["group_held_adds"]
    assert {x["ticker"]: (x["gate_id"], x["check"], x["gate_value"], x["gate_threshold"]) for x in recs} == {
        "NEW": (None, gc.CHECK_GROUP_UNMEASURED, None, None),
        "ANT": (None, gc.CHECK_GROUP_UNMEASURED, None, None)}


def test_apply_to_grow_entry_hold_or_bear_moves_nothing_but_keys_exist():
    r, _ = _grow_read()
    for patch in ({"entry_hold": {"check": "x"}}, {"tone": "bear"}):
        grow = {**_grow(), **patch}
        before = copy.deepcopy(grow)
        out = gc.apply_to_grow(grow, r, {"NEW": _cand_like([0])})
        assert grow == before
        assert out["new_picks"] == grow["new_picks"] and out["add_positions"] == grow["add_positions"]
        for k in ("group_held_picks", "group_held_adds", "group_held_pick_cards", "group_held_add_cards"):
            assert out[k] == []
        assert out["group_cap"]["state"] == "ok"


def test_apply_to_grow_non_dict_and_bad_prices():
    assert gc.apply_to_grow(None, {}) is None
    assert gc.apply_to_grow("x", {}) == "x"
    r, _ = _grow_read()
    for bad in (True, float("nan"), -1.0, 0, "9", None):
        out = gc.apply_to_grow({"add_positions": [{"ticker": "ANT", "score": 70}]}, r, None, {"ANT": bad})
        assert out["group_held_adds"][0]["price"] is None


# ── 9. signature ──────────────────────────────────────────────────────────────
def test_signature_changes_with_lo_by_a_tenth_and_with_membership(monkeypatch):
    data = _grp_book()
    base = gc.signature(_read(data, _fill(data, {"ANT": 20.0, "CRWD": 15.0})))
    assert base[0] == "ok" and base[1] == "2026-12-18"
    assert base[2] == ((("ANT", "CRWD"), 35.0, True),) and base[-1] is False
    assert gc.signature(_read(data, _fill(data, {"ANT": 20.0, "CRWD": 14.9}))) != base
    assert gc.signature(_read(data, _fill(data, {"ANT": 20.0, "CRWD": 15.0}))) == base
    ind = _independent(("ANT", "CRWD", "Y"))
    other = gc.signature(_read(ind, _fill(ind, {"ANT": 20.0, "CRWD": 15.0})))
    assert other != base and other[2] == ()
    assert gc.signature(None) == (None,) * 7
    assert len(gc.signature({"state": "unread", "reason": "r"})) == 7


# ── 10. gate file (C1 is not wired; wiring is C2) ───────────────────────────────
def test_group_cap_is_a_gate_file():
    sys.path.insert(0, str(_ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/group_cap.py" in p._GATE_FILES

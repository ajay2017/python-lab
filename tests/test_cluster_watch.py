"""N1 C6 chunk 1: stock_analyzer.cluster_watch (largest correlated group read + text).

Pure module; no streamlit, no db. Thresholds are read from constants, never typed here.
"""
import math
import re

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import cluster_watch as cw
from stock_analyzer import portfolio_intelligence
from stock_analyzer.constants import (
    CORR_DANGER_PAIRS_THRESHOLD,
    CORR_HIGH_PAIRS_THRESHOLD,
    CORR_MIN_OBS_TRUSTED,
    SECTOR_CEILING,
)

HI = CORR_HIGH_PAIRS_THRESHOLD
LOW = 0.1


def _df(tickers, pairs=None, default=LOW):
    """Symmetric correlation frame; `pairs` = {(a, b): value}."""
    n = len(tickers)
    m = np.full((n, n), default, dtype=float)
    np.fill_diagonal(m, 1.0)
    df = pd.DataFrame(m, index=tickers, columns=tickers)
    for (a, b), v in (pairs or {}).items():
        df.loc[a, b] = v
        df.loc[b, a] = v
    return df


_DEFAULT = object()


def _cov(tickers, n_obs=_DEFAULT, lengths=None, left_out=None, n_tickers=None):
    n_obs = CORR_MIN_OBS_TRUSTED + 10 if n_obs is _DEFAULT else n_obs
    return {
        "n_tickers": len(tickers) if n_tickers is None else n_tickers,
        "n_obs": n_obs,
        "n_obs_max": n_obs,
        "shortest_ticker": tickers[0] if tickers else None,
        "shortest_len": 60,
        "longest_len": 60,
        "lengths": {t: 60 for t in tickers} if lengths is None else lengths,
        "min_returns": CORR_MIN_OBS_TRUSTED,
        "left_out": [] if left_out is None else left_out,
    }


def _w(tickers, each=10.0):
    return {t: each for t in tickers}


T4 = ["ANT", "CRWD", "OKTA", "SNDK"]
GROUP4 = {("ANT", "CRWD"): 0.70, ("CRWD", "OKTA"): 0.84, ("OKTA", "SNDK"): 0.66}


# ── unmeasured / not_applicable ──────────────────────────────────────────────
@pytest.mark.parametrize("bad", [None, "x", 5, [[1, 2]], {"a": 1}])
def test_not_a_dataframe_is_unmeasured(bad):
    r = cw.largest_cluster_read(bad, {}, _cov(T4), [])
    assert r["state"] == "unmeasured"
    assert "tickers" not in r


def test_empty_with_no_coverage_is_unmeasured():
    r = cw.largest_cluster_read(pd.DataFrame(), {}, None, [])
    assert r["state"] == "unmeasured"


def test_empty_with_one_priced_holding_is_not_applicable():
    cov = _cov(["ANT"], n_obs=0)
    r = cw.largest_cluster_read(pd.DataFrame(), {"ANT": 100.0}, cov, [])
    assert r["state"] == "not_applicable"
    assert "fewer than two" in cw.cluster_read_text(r)


def test_empty_with_one_priced_but_a_left_out_holding_is_unmeasured():
    cov = _cov(["ANT"], n_obs=0,
               left_out=[{"ticker": "NEW", "reason": "short_history", "n_returns": 3}])
    r = cw.largest_cluster_read(pd.DataFrame(), {}, cov, ["NEW"])
    assert r["state"] == "unmeasured"


def test_empty_but_coverage_says_many_priced_is_unmeasured():
    r = cw.largest_cluster_read(pd.DataFrame(), {}, _cov(T4), [])
    assert r["state"] == "unmeasured"


def test_thin_sample_with_a_hot_pair_is_unmeasured_and_leaks_no_tickers():
    df = _df(["AAA", "BBB"], {("AAA", "BBB"): 0.9})
    cov = _cov(["AAA", "BBB"], n_obs=CORR_MIN_OBS_TRUSTED - 1)
    r = cw.largest_cluster_read(df, _w(["AAA", "BBB"]), cov, [])
    assert r["state"] == "unmeasured"
    txt = cw.cluster_read_text(r)
    assert "AAA" not in txt and "BBB" not in txt
    assert f"only {CORR_MIN_OBS_TRUSTED - 1} shared daily returns" in txt
    assert f"{CORR_MIN_OBS_TRUSTED} needed" in txt
    assert "not a finding that no group exists" in txt


def test_zero_shared_returns_reads_as_fewer_than_two_not_only_zero():
    df = _df(["AAA", "BBB"], {("AAA", "BBB"): 0.9})
    r = cw.largest_cluster_read(df, {}, _cov(["AAA", "BBB"], n_obs=0), [])
    assert r["state"] == "unmeasured"
    assert "only 0" not in cw.cluster_read_text(r)


def test_exactly_the_floor_is_measured():
    df = _df(["AAA", "BBB"], {("AAA", "BBB"): 0.9})
    cov = _cov(["AAA", "BBB"], n_obs=CORR_MIN_OBS_TRUSTED)
    r = cw.largest_cluster_read(df, _w(["AAA", "BBB"]), cov, [])
    assert r["state"] == "cluster"
    assert r["tickers"] == ["AAA", "BBB"]


def test_all_nan_off_diagonal_is_unmeasured_even_with_trusted_coverage():
    df = _df(["AAA", "BBB", "CCC"], default=float("nan"))
    r = cw.largest_cluster_read(df, {}, _cov(["AAA", "BBB", "CCC"]), [])
    assert r["state"] == "unmeasured"


def test_cross_check_clusters_empty_but_pair_over_line_is_unmeasured(monkeypatch):
    monkeypatch.setattr(portfolio_intelligence, "correlation_clusters", lambda *a, **k: [])
    df = _df(["AAA", "BBB"], {("AAA", "BBB"): 0.9})
    r = cw.largest_cluster_read(df, {}, _cov(["AAA", "BBB"]), [])
    assert r["state"] == "unmeasured"


def test_correlation_clusters_raising_is_unmeasured(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(portfolio_intelligence, "correlation_clusters", boom)
    df = _df(["AAA", "BBB"], {("AAA", "BBB"): 0.9})
    r = cw.largest_cluster_read(df, {}, _cov(["AAA", "BBB"]), [])
    assert r["state"] == "unmeasured"


def test_garbage_matrix_never_raises():
    df = pd.DataFrame([["a", "b"], ["c", "d"]], index=["X", "Y"], columns=["X", "Y"])
    r = cw.largest_cluster_read(df, {}, _cov(["X", "Y"]), [])
    assert r["state"] == "unmeasured"


# ── sample unknown ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("bad", [None, True, 25.0])
def test_unusable_n_obs_with_a_group_is_a_cluster_with_unknown_note(bad):
    df = _df(["AAA", "BBB"], {("AAA", "BBB"): 0.9})
    cov = _cov(["AAA", "BBB"], n_obs=bad)
    r = cw.largest_cluster_read(df, _w(["AAA", "BBB"]), cov, [])
    assert r["state"] == "cluster"
    assert r["sample_unknown"] is True
    assert "couldn't be read" in cw.cluster_read_text(r)


@pytest.mark.parametrize("bad", [None, True, 25.0])
def test_unusable_n_obs_without_a_pair_is_none_unverified(bad):
    df = _df(["AAA", "BBB"])
    r = cw.largest_cluster_read(df, {}, _cov(["AAA", "BBB"], n_obs=bad), [])
    assert r["state"] == "none_unverified"


def test_non_dict_coverage_with_matrix_is_sample_unknown():
    df = _df(["AAA", "BBB"], {("AAA", "BBB"): 0.9})
    r = cw.largest_cluster_read(df, _w(["AAA", "BBB"]), None, [])
    assert r["state"] == "cluster" and r["sample_unknown"] is True
    assert r["shortest"] is None


# ── threshold boundary ───────────────────────────────────────────────────────
def test_pair_exactly_at_threshold_joins():
    df = _df(["AAA", "BBB"], {("AAA", "BBB"): HI})
    r = cw.largest_cluster_read(df, _w(["AAA", "BBB"]), _cov(["AAA", "BBB"]), [])
    assert r["state"] == "cluster"


def test_pair_just_below_threshold_does_not_join():
    df = _df(["AAA", "BBB"], {("AAA", "BBB"): HI - 1e-6})
    r = cw.largest_cluster_read(df, _w(["AAA", "BBB"]), _cov(["AAA", "BBB"]), [])
    assert r["state"] == "none_verified"


# ── cluster fields ───────────────────────────────────────────────────────────
def test_one_group_fields():
    tk = T4 + ["ZZZ"]
    df = _df(tk, GROUP4)
    weights = {"ANT": 10.0, "CRWD": 11.1, "OKTA": 12.2, "SNDK": 9.1, "ZZZ": 5.0}
    lengths = {t: 60 for t in tk}
    lengths["ANT"] = 22
    r = cw.largest_cluster_read(df, weights, _cov(tk, lengths=lengths), [])
    assert r["state"] == "cluster"
    assert r["tickers"] == T4
    assert r["combined_weight_pct"] == round(10.0 + 11.1 + 12.2 + 9.1, 1)
    assert r["strongest"] == {"pair": ("CRWD", "OKTA"), "corr": 0.84}
    assert r["shortest"] == {"ticker": "ANT", "n_returns": 21}
    assert r["others"] == []
    assert r["left_out"] == [] and r["unchecked_rest"] == []
    assert r["sample_unknown"] is False and r["weight_unknown"] is False
    assert r["tier"] == "danger"   # a 0.84 link is at/over the danger line


def test_tier_warning_when_no_link_reaches_danger():
    df = _df(["AAA", "BBB"], {("AAA", "BBB"): CORR_DANGER_PAIRS_THRESHOLD - 0.01})
    r = cw.largest_cluster_read(df, _w(["AAA", "BBB"]), _cov(["AAA", "BBB"]), [])
    assert r["tier"] == "warning"


def test_two_groups_larger_combined_weight_wins_and_other_listed():
    tk = ["A1", "A2", "B1", "B2", "B3"]
    df = _df(tk, {("A1", "A2"): 0.9, ("B1", "B2"): 0.7, ("B2", "B3"): 0.7})
    weights = {"A1": 30.0, "A2": 20.0, "B1": 5.0, "B2": 5.0, "B3": 5.0}
    r = cw.largest_cluster_read(df, weights, _cov(tk), [])
    assert r["tickers"] == ["A1", "A2"]
    assert r["others"] == [{"tickers": ["B1", "B2", "B3"], "combined_weight_pct": 15.0}]


def test_tie_equal_weight_avg_corr_decides():
    tk = ["A1", "A2", "B1", "B2"]
    df = _df(tk, {("A1", "A2"): 0.70, ("B1", "B2"): 0.90})
    r = cw.largest_cluster_read(df, _w(tk), _cov(tk), [])
    assert r["tickers"] == ["B1", "B2"]


def test_tie_equal_weight_and_corr_larger_size_wins():
    # Group of 3 with weight 15 vs group of 2 with weight 15; same avg corr 0.7.
    tk = ["A1", "A2", "A3", "B1", "B2"]
    df = _df(tk, {("A1", "A2"): 0.7, ("A2", "A3"): 0.7, ("A1", "A3"): 0.7, ("B1", "B2"): 0.7})
    weights = {"A1": 5.0, "A2": 5.0, "A3": 5.0, "B1": 7.5, "B2": 7.5}
    r = cw.largest_cluster_read(df, weights, _cov(tk), [])
    assert r["tickers"] == ["A1", "A2", "A3"]


def test_all_equal_sorted_tuple_and_deterministic():
    tk = ["B1", "B2", "A1", "A2"]
    df = _df(tk, {("A1", "A2"): 0.7, ("B1", "B2"): 0.7})
    r1 = cw.largest_cluster_read(df, _w(tk), _cov(tk), [])
    r2 = cw.largest_cluster_read(df.loc[["A1", "A2", "B1", "B2"], ["A1", "A2", "B1", "B2"]],
                                 _w(tk), _cov(tk), [])
    assert r1["tickers"] == r2["tickers"] == ["A1", "A2"]


# ── weights are strict ───────────────────────────────────────────────────────
@pytest.mark.parametrize("weights", [
    None,
    {"AAA": 10.0},                       # member missing
    {"AAA": 10.0, "BBB": float("nan")},  # NaN
    {"AAA": 10.0, "BBB": None},          # None member
    {"AAA": 10.0, "BBB": "12"},          # non-numeric
    {"AAA": 10.0, "BBB": True},          # bool is not a weight
    {"AAA": 10.0, "BBB": float("inf")},
    [("AAA", 1)],                        # not a mapping
])
def test_unknown_weight_is_none_never_zero_never_nan(weights):
    df = _df(["AAA", "BBB"], {("AAA", "BBB"): 0.9})
    r = cw.largest_cluster_read(df, weights, _cov(["AAA", "BBB"]), [])
    assert r["state"] == "cluster"
    assert r["combined_weight_pct"] is None
    assert r["weight_unknown"] is True
    txt = cw.cluster_read_text(r)
    assert "nan" not in txt.lower() and "0.0%" not in txt
    assert "combined weight couldn't be read this run" in txt


def test_one_group_unknown_weight_falls_back_to_size_and_reports_unknown():
    tk = ["A1", "A2", "B1", "B2", "B3"]
    df = _df(tk, {("A1", "A2"): 0.9, ("B1", "B2"): 0.7, ("B2", "B3"): 0.7})
    weights = {"A1": 90.0, "A2": 90.0, "B1": 1.0, "B2": 1.0}   # B3 missing
    r = cw.largest_cluster_read(df, weights, _cov(tk), [])
    assert r["tickers"] == ["B1", "B2", "B3"]          # size ordering
    assert r["combined_weight_pct"] is None
    assert r["weight_unknown"] is True
    assert all(o["combined_weight_pct"] is None for o in r["others"])


def test_numpy_weights_are_accepted():
    df = _df(["AAA", "BBB"], {("AAA", "BBB"): 0.9})
    weights = {"AAA": np.float64(10.0), "BBB": np.int64(5)}
    r = cw.largest_cluster_read(df, weights, _cov(["AAA", "BBB"]), [])
    assert r["combined_weight_pct"] == 15.0


# ── unverified readings ──────────────────────────────────────────────────────
YOUNG = {"ticker": "XYZ", "reason": "short_history", "n_returns": 8}


def test_none_unverified_names_young_holding():
    tk = ["AAA", "BBB"]
    df = _df(tk)
    cov = _cov(tk + ["XYZ"], left_out=[YOUNG])
    r = cw.largest_cluster_read(df, {}, cov, ["XYZ"])
    assert r["state"] == "none_unverified"
    txt = cw.cluster_read_text(r)
    assert "XYZ" in txt and "could belong" in txt
    assert "8 daily returns" in txt and f"{CORR_MIN_OBS_TRUSTED} needed" in txt
    assert "isn't verified" in txt


def test_left_out_young_holding_blocks_none_verified_even_if_unchecked_empty():
    tk = ["AAA", "BBB"]
    cov = _cov(tk + ["XYZ"], left_out=[YOUNG])
    r = cw.largest_cluster_read(_df(tk), {}, cov, [])
    assert r["state"] == "none_unverified"


def test_failed_download_worded_separately_from_young():
    tk = ["AAA", "BBB"]
    cov = _cov(tk + ["XYZ"], left_out=[YOUNG])
    r = cw.largest_cluster_read(_df(tk), {}, cov, ["XYZ", "FAIL"])
    assert r["state"] == "none_unverified"
    assert r["unchecked_rest"] == ["FAIL"]
    txt = cw.cluster_read_text(r)
    assert "FAIL failed to load price data" in txt
    assert "XYZ" in txt and "8 daily returns" in txt
    # XYZ is not described as a failed download.
    assert "XYZ failed" not in txt


def test_unchecked_none_with_trusted_sample_and_no_pair_is_none_unverified():
    tk = ["AAA", "BBB"]
    r = cw.largest_cluster_read(_df(tk), {}, _cov(tk), None)
    assert r["state"] == "none_unverified"
    assert r["unchecked_unknown"] is True
    assert "isn't verified" in cw.cluster_read_text(r)


def test_none_verified_text():
    tk = ["AAA", "BBB"]
    r = cw.largest_cluster_read(_df(tk), {}, _cov(tk), [])
    assert r["state"] == "none_verified"
    txt = cw.cluster_read_text(r)
    assert txt.startswith("🕸 Largest correlated group: none.")
    assert f"{HI:.2f}" in txt


def test_cluster_with_partial_reading_adds_could_belong_clause():
    tk = ["AAA", "BBB"]
    df = _df(tk, {("AAA", "BBB"): 0.9})
    cov = _cov(tk + ["XYZ"], left_out=[YOUNG])
    r = cw.largest_cluster_read(df, _w(tk), cov, ["XYZ", "FAIL"])
    assert r["state"] == "cluster"
    assert [x["ticker"] for x in r["left_out"]] == ["XYZ"]
    assert r["unchecked_rest"] == ["FAIL"]
    txt = cw.cluster_read_text(r)
    assert "XYZ" in txt and "FAIL" in txt and "could belong to this group" in txt


def test_cluster_with_unchecked_none_says_unconfirmed():
    tk = ["AAA", "BBB"]
    df = _df(tk, {("AAA", "BBB"): 0.9})
    r = cw.largest_cluster_read(df, _w(tk), _cov(tk), None)
    assert r["state"] == "cluster" and r["unchecked_unknown"] is True
    assert "couldn't be confirmed" in cw.cluster_read_text(r)


# ── shortest history ─────────────────────────────────────────────────────────
def test_shortest_history_is_returns_not_closes():
    tk = ["AAA", "BBB"]
    df = _df(tk, {("AAA", "BBB"): 0.9})
    cov = _cov(tk, lengths={"AAA": 22, "BBB": 40})
    r = cw.largest_cluster_read(df, _w(tk), cov, [])
    assert r["shortest"] == {"ticker": "AAA", "n_returns": 21}
    assert "shortest history: AAA, 21 daily returns" in cw.cluster_read_text(r)


@pytest.mark.parametrize("lengths", [None, {}, {"AAA": None, "BBB": "x"}, {"ZZZ": 5}, "bad"])
def test_missing_lengths_no_clause_no_crash(lengths):
    tk = ["AAA", "BBB"]
    df = _df(tk, {("AAA", "BBB"): 0.9})
    cov = _cov(tk)
    cov["lengths"] = lengths
    r = cw.largest_cluster_read(df, _w(tk), cov, [])
    assert r["state"] == "cluster" and r["shortest"] is None
    assert "shortest history" not in cw.cluster_read_text(r)


def test_shortest_history_only_considers_group_members():
    tk = ["AAA", "BBB", "CCC"]
    df = _df(tk, {("AAA", "BBB"): 0.9})
    cov = _cov(tk, lengths={"AAA": 50, "BBB": 40, "CCC": 21})
    r = cw.largest_cluster_read(df, _w(tk), cov, [])
    assert r["shortest"] == {"ticker": "BBB", "n_returns": 39}


# ── agreement with the 🕸 tab ────────────────────────────────────────────────
def test_agrees_with_correlation_clusters():
    tk = T4 + ["ZZZ", "YYY"]
    df = _df(tk, {**GROUP4, ("ZZZ", "YYY"): 0.7})
    weights = {"ANT": 10.0, "CRWD": 11.1, "OKTA": 12.2, "SNDK": 9.1, "ZZZ": 5.0, "YYY": 4.0}
    tab = portfolio_intelligence.correlation_clusters(df, weights)[0]
    r = cw.largest_cluster_read(df, weights, _cov(tk), [])
    assert r["tickers"] == tab["tickers"]
    assert r["avg_corr"] == tab["avg_internal_corr"]
    assert r["combined_weight_pct"] == tab["combined_weight_pct"]
    assert r["tier"] == tab["tier"]


# ── text over every state ────────────────────────────────────────────────────
def _all_reads():
    tk = ["AAA", "BBB"]
    hot = _df(tk, {("AAA", "BBB"): 0.9})
    cov = _cov(tk)
    young_cov = _cov(tk + ["XYZ"], left_out=[YOUNG])
    big = _df(T4, GROUP4)
    return {
        "unmeasured_none": cw.largest_cluster_read(None, {}, None, None),
        "unmeasured_thin": cw.largest_cluster_read(
            hot, _w(tk), _cov(tk, n_obs=CORR_MIN_OBS_TRUSTED - 1), []),
        "not_applicable": cw.largest_cluster_read(
            pd.DataFrame(), {}, _cov(["AAA"], n_obs=0), []),
        "none_verified": cw.largest_cluster_read(_df(tk), {}, cov, []),
        "none_unverified": cw.largest_cluster_read(_df(tk), {}, young_cov, ["XYZ", "FAIL"]),
        "none_unverified_unknown": cw.largest_cluster_read(_df(tk), {}, cov, None),
        "cluster": cw.largest_cluster_read(big, _w(T4, 10.6), _cov(T4), []),
        "cluster_weight_unknown": cw.largest_cluster_read(big, None, _cov(T4), []),
        "cluster_partial": cw.largest_cluster_read(hot, _w(tk), young_cov, ["XYZ", "FAIL"]),
        "cluster_sample_unknown": cw.largest_cluster_read(hot, _w(tk), _cov(tk, n_obs=None), []),
        "cluster_two_groups": cw.largest_cluster_read(
            _df(["A1", "A2", "B1", "B2"], {("A1", "A2"): 0.7, ("B1", "B2"): 0.9}),
            {"A1": 4.0, "A2": 4.0, "B1": 2.0, "B2": 2.0},
            _cov(["A1", "A2", "B1", "B2"]), []),
    }


_READS = _all_reads()
_BANNED = re.compile(r"\b(trim\w*|sell\w*|reduc\w*|cut\w*|exit\w*)\b", re.IGNORECASE)
_COMPARE = re.compile(r"\b(above|over|exceed\w*|beyond|breach\w*)\b", re.IGNORECASE)


@pytest.mark.parametrize("name", sorted(_READS))
def test_text_is_plain_and_advice_free(name):
    txt = cw.cluster_read_text(_READS[name])
    assert isinstance(txt, str) and txt.startswith("🕸")
    assert "$" not in txt and "**" not in txt and "<" not in txt and ">" not in txt
    assert not _BANNED.search(txt), txt
    assert not _COMPARE.search(txt), txt
    assert "nan" not in txt.lower()


@pytest.mark.parametrize("name", sorted(_READS))
def test_35_clause_only_in_cluster_state_and_from_constant(name):
    read = _READS[name]
    txt = cw.cluster_read_text(read)
    clause = f"{SECTOR_CEILING:g}%"
    if read["state"] == "cluster":
        assert clause in txt
        assert "sector-cap level" in txt
        assert "No group decision: the app has no cap on correlated groups yet." in txt
        assert "Awareness only" not in txt
    else:
        assert clause not in txt


def test_cluster_text_matches_spec_shape():
    r = _READS["cluster"]
    txt = cw.cluster_read_text(r)
    assert txt.startswith("🕸 Largest correlated group: ANT, CRWD, OKTA, SNDK · ")
    assert "% of holdings value" in txt
    assert f"linked by pairs at {HI:.2f} or more" in txt
    assert "strongest CRWD–OKTA 0.84" in txt
    assert ("No group decision: the app has no cap on correlated groups yet. "
            f"Your own override rule uses the {SECTOR_CEILING:g}% sector-cap level.") in txt


def test_other_group_is_mentioned():
    txt = cw.cluster_read_text(_READS["cluster_two_groups"])
    assert "A1, A2" in txt and "B1, B2" in txt


def test_text_never_raises_on_garbage():
    for bad in (None, {}, {"state": "nope"}, {"state": "cluster"}, 5):
        assert isinstance(cw.cluster_read_text(bad), str)
        assert math.isfinite(len(cw.cluster_read_text(bad)))

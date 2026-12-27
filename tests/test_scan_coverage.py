"""Batch 2 C2c: the pure decisions behind the scan coverage lines
(stock_analyzer/scan_coverage.py; docs/plans/batch-2-buys-surface.md).

The read record lives in `DataFrame.attrs`, which pandas drops on `to_json` / `concat` /
some indexing: the tests build frames the way `scanner.scan_sectors` and
`scan_movers_checked` return them, then push them through the same round trips.
"""
from __future__ import annotations

import io
import pickle
import sys
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import constants, scan_coverage as sc

_ROOT = Path(__file__).resolve().parent.parent
_GAIN = f"{constants.MOVER_MIN_DAY_GAIN_PCT:g}"

UNIVERSE = ["AAA", "BBB", "CCC", "DDD", "EEE"]


def _sector_frame(ranked, **attrs) -> pd.DataFrame:
    df = pd.DataFrame({"Rank": range(1, len(ranked) + 1), "Ticker": list(ranked),
                       "Score": [70] * len(ranked)})
    df.attrs.update(attrs)
    return df


def _movers_frame(n_movers=0, **attrs) -> pd.DataFrame:
    df = pd.DataFrame({"Rank": range(1, n_movers + 1),
                       "Ticker": [f"M{i}" for i in range(n_movers)]})
    df.attrs.update(attrs)
    return df


def _names(view):
    return [r["ticker"] for r in view["not_ranked"]]


def _roundtrip_json(df) -> pd.DataFrame:
    return pd.read_json(io.StringIO(df.to_json(orient="split")), orient="split")


# ── read_record ──────────────────────────────────────────────────────────────

def test_read_record_none_for_non_frames_and_attr_less_frames():
    assert sc.read_record(None) is None
    assert sc.read_record("garbage") is None
    assert sc.read_record({"requested": 3}) is None          # a dict is not a frame
    assert sc.read_record(pd.DataFrame()) is None            # no attrs
    assert sc.read_record(_sector_frame(["AAA"])) is None    # attrs empty


def test_read_record_normalises_the_scanner_shapes():
    df = _sector_frame(
        ["AAA"], requested=4, requested_tickers=["aaa", " bbb ", "CCC", "DDD", "aaa"],
        unread=["bbb"], unscored=["CCC"],
        stale=[{"ticker": "ddd", "last_bar": "2026-11-06"}])
    rec = sc.read_record(df)
    assert rec["requested"] == 4
    assert rec["requested_tickers"] == ["AAA", "BBB", "CCC", "DDD"]     # de-duped, upper
    assert rec["unread"] == ["BBB"]
    assert rec["unscored"] == ["CCC"]
    assert rec["stale"] == [{"ticker": "DDD", "last_bar": "2026-11-06"}]
    assert rec["download_failed"] is False
    assert rec["read"] is None                      # a field not recorded stays None, not []


def test_read_record_accepts_a_plain_ticker_list_for_stale_and_dates():
    import datetime as dt
    df = _movers_frame(requested=10, read=7, unread=["A"], stale=["b", "C"])
    rec = sc.read_record(df)
    assert rec["stale"] == [{"ticker": "B", "last_bar": None}, {"ticker": "C", "last_bar": None}]
    df2 = _sector_frame([], stale=[{"ticker": "X", "last_bar": dt.date(2026, 11, 6)},
                                   {"ticker": "Y", "last_bar": pd.Timestamp("2026-11-05 16:00")}])
    assert [s["last_bar"] for s in sc.read_record(df2)["stale"]] == ["2026-11-06", "2026-11-05"]


def test_read_record_download_failed_and_numpy_scalars():
    import numpy as np
    df = _sector_frame([], requested=np.int64(5), unread=["A"], download_failed=np.bool_(True))
    rec = sc.read_record(df)
    assert rec["download_failed"] is True and rec["requested"] == 5


@pytest.mark.parametrize("attrs", [
    {"requested": "many"}, {"requested": -2}, {"requested": float("nan")},
    {"unread": "AAA"}, {"unread": 7}, {"stale": {"a": 1}}, {"zzz": 1},
])
def test_read_record_garbage_attrs_read_as_not_recorded(attrs):
    rec = sc.read_record(_sector_frame([], **attrs))
    assert rec is None or all(rec[k] is None for k in
                              ("requested", "unread", "stale", "requested_tickers"))


def test_read_record_survives_pickle():
    df = _sector_frame(["AAA"], requested=2, requested_tickers=["AAA", "BBB"], unread=["BBB"],
                       unscored=[], stale=[])
    back = pickle.loads(pickle.dumps(df))
    assert sc.read_record(back) == sc.read_record(df)


def test_read_record_survives_copy_and_scanner_relabel_when_present():
    df = _sector_frame(["AAA"], requested=2, requested_tickers=["AAA", "BBB"], unread=["BBB"])
    assert sc.read_record(df.copy()) == sc.read_record(df)
    assert sc.read_record(df.reset_index(drop=True)) is not None
    from stock_analyzer import scanner
    relabel = getattr(scanner, "relabel", None)       # 1b C3c adds it; pin it once it exists
    if relabel is not None:
        try:
            out = relabel(df.copy())
        except Exception:
            pytest.skip("relabel needs columns this stand-in frame lacks")
        assert sc.read_record(out) is not None


# ── sector_view ──────────────────────────────────────────────────────────────

def _full_frame():
    return _sector_frame(
        ["AAA", "EEE"], requested=5, requested_tickers=list(UNIVERSE), unread=["BBB"],
        unscored=["CCC"], stale=[{"ticker": "DDD", "last_bar": "2026-11-06"}])


def test_sector_view_names_every_missing_name_with_its_reason():
    v = sc.sector_view(_full_frame(), universe_all=UNIVERSE, watchlist=[], held=[],
                       surface="scanner")
    assert v["state"] == "some_not_ranked" and v["has_record"] is True
    by = {r["ticker"]: r for r in v["not_ranked"]}
    assert by["BBB"]["why"] == "unread" and by["BBB"]["reason"] == "couldn't be read"
    assert by["CCC"]["why"] == "unscored"
    assert by["CCC"]["reason"] == "couldn't be scored (too little history or unusable data)"
    assert by["DDD"]["why"] == "stale" and by["DDD"]["reason"] == "not trading since 2026-11-06"
    assert by["DDD"]["last_bar"] == "2026-11-06"
    assert v["n_expected"] == 5 and v["n_ranked"] == 2
    line = v["line"]
    assert "3 of 5 names weren't ranked: no momentum call on these." in line
    assert "Couldn't be read: BBB." in line
    assert "Not trading since 2026-11-06: DDD." in line


def test_sector_view_all_ranked_has_no_line():
    df = _sector_frame(UNIVERSE, requested=5, requested_tickers=list(UNIVERSE), unread=[],
                       unscored=[], stale=[])
    v = sc.sector_view(df, universe_all=UNIVERSE, watchlist=["AAA"], held=["BBB"],
                       surface="scanner")
    assert v["state"] == "all_ranked" and v["not_ranked"] == [] and v["line"] is None


def test_sector_view_lines_state_the_call_per_surface():
    s = sc.sector_view(_full_frame(), universe_all=UNIVERSE, surface="scanner")["line"]
    g = sc.sector_view(_full_frame(), universe_all=UNIVERSE, surface="grow")["line"]
    assert "no momentum call on these" in s and "no buy decision" not in s
    assert "no Grow Today pick from these today" in g and "no momentum call" not in g


def test_sector_view_after_to_json_round_trip_names_every_missing_name():
    """The cron frame: to_json -> read_json drops attrs. Nothing is recorded, so every name
    the frame doesn't rank is named, with "doesn't record why", and never all_ranked."""
    df = _full_frame()
    back = _roundtrip_json(df)
    assert sc.read_record(back) is None
    v = sc.sector_view(back, universe_all=UNIVERSE, watchlist=[], held=[], surface="scanner")
    assert v["state"] == "some_not_ranked" and v["has_record"] is False
    assert sorted(_names(v)) == ["BBB", "CCC", "DDD"]
    assert all(r["why"] == "unrecorded" for r in v["not_ranked"])
    assert all("doesn't record why" in r["reason"] for r in v["not_ranked"])
    assert "This saved scan doesn't record why: " in v["line"]
    assert v["state"] != "all_ranked"


def test_sector_view_never_all_ranked_while_a_name_is_missing_across_frames():
    base = _sector_frame(["AAA", "BBB"])
    for frame in (base, _roundtrip_json(base), base.copy(), pd.concat([base])):
        v = sc.sector_view(frame, universe_all=UNIVERSE, surface="scanner")
        assert v["state"] == "some_not_ranked"
        assert sorted(_names(v)) == ["CCC", "DDD", "EEE"]


def test_sector_view_universe_edited_after_the_scan_does_not_invent_misses_on_scanner():
    """On the Scanner a recorded scan expects what it asked for (it can't tell a deselected
    sector from a late add). A name added to the universe afterwards is not "couldn't be
    read": the scan never asked for it."""
    df = _sector_frame(["AAA", "BBB"], requested=2, requested_tickers=["AAA", "BBB"],
                       unread=[], unscored=[], stale=[])
    v = sc.sector_view(df, universe_all=["AAA", "BBB", "NEWCO"], surface="scanner")
    assert v["state"] == "all_ranked" and v["n_expected"] == 2     # Scanner only; Grow below


def test_sector_view_grow_names_a_universe_name_added_after_the_scan():
    df = _sector_frame(["AAA", "BBB"], requested=2, requested_tickers=["AAA", "BBB"],
                       unread=[], unscored=[], stale=[])
    v = sc.sector_view(df, universe_all=["AAA", "BBB", "NEWCO"], surface="grow")
    assert v["state"] == "some_not_ranked" and _names(v) == ["NEWCO"]
    r = v["not_ranked"][0]
    assert r["why"] == "not_in_scan"
    assert r["reason"] == ("not in this scan (added to the sector list after it ran, "
                           "or the scan didn't read the list)")
    assert v["n_expected"] == 3 and "no Grow Today pick from these today" in v["line"]
    # held names stay out on Grow, even when the scan never asked for them
    g = sc.sector_view(df, universe_all=["AAA", "BBB", "NEWCO"], held=["newco"], surface="grow")
    assert g["state"] == "all_ranked"


def test_sector_view_grow_watchlist_only_scan_names_every_universe_name():
    """The universe resolve failed at scan time: the scan read only the watchlist."""
    df = _sector_frame(["WL1"], requested=1, requested_tickers=["WL1"], unread=[],
                       unscored=[], stale=[])
    g = sc.sector_view(df, universe_all=UNIVERSE, watchlist=["WL1"], held=["BBB"],
                       surface="grow")
    assert g["state"] == "some_not_ranked"
    assert _names(g) == ["AAA", "CCC", "DDD", "EEE"]           # held BBB left out
    assert all(r["why"] == "not_in_scan" for r in g["not_ranked"])
    s = sc.sector_view(df, universe_all=UNIVERSE, watchlist=["WL1"], surface="scanner")
    assert s["state"] == "all_ranked"                          # Scanner keeps today's rule


@pytest.mark.parametrize("surface", ["scanner", "grow"])
def test_sector_view_empty_request_is_no_scan_never_all_ranked(surface):
    df = _sector_frame([], requested=0, requested_tickers=[], unread=[], unscored=[], stale=[])
    v = sc.sector_view(df, universe_all=[], surface=surface)
    assert v["state"] == "no_scan" and v["line"] is None and v["has_record"] is True
    assert v["n_expected"] == 0


def test_sector_view_empty_request_with_a_universe_on_grow_names_it():
    df = _sector_frame([], requested=0, requested_tickers=[], unread=[], unscored=[], stale=[])
    v = sc.sector_view(df, universe_all=["AAA"], surface="grow")
    assert v["state"] == "some_not_ranked" and _names(v) == ["AAA"]


@pytest.mark.parametrize("surface", ["scanner", "grow"])
def test_sector_view_attrs_less_ranked_frame_with_unreadable_universe_is_no_scan(surface):
    """A cron / hydrated frame with ranked names, but the universe couldn't be read at render
    time: nothing to compare against = "couldn't check", never all_ranked."""
    back = _roundtrip_json(_sector_frame(UNIVERSE))
    assert sc.read_record(back) is None
    for uni in ([], None):
        v = sc.sector_view(back, universe_all=uni, surface=surface)
        assert v["state"] == "no_scan" and v["line"] is None
        assert v["not_ranked"] == [] and v["has_record"] is False


def test_sector_view_headline_counts_extras_without_saying_in_this_scan():
    df = _sector_frame(["AAA"], requested=3, requested_tickers=["AAA", "BBB", "CCC"],
                       unread=["BBB"], unscored=[], stale=[])
    v = sc.sector_view(df, universe_all=["AAA", "BBB", "CCC"], watchlist=["WLX"],
                       surface="scanner")
    assert v["line"].startswith("3 of 4 names weren't ranked: no momentum call on these.")
    assert "in this scan weren't" not in v["line"]
    one = sc.sector_view(_sector_frame(["AAA"], requested=2, requested_tickers=["AAA", "BBB"],
                                       unread=["BBB"]), universe_all=["AAA", "BBB"],
                         surface="scanner")
    assert one["line"].startswith("1 of 2 names wasn't ranked: no momentum call on these.")


def test_sector_view_rows_are_dollar_escaped_like_the_line():
    df = _sector_frame([], requested=1, requested_tickers=["A$B"], unread=["A$B"])
    v = sc.sector_view(df, universe_all=[], surface="scanner")
    assert v["not_ranked"][0]["ticker"] == "A\\$B"
    assert "\\\\$" not in v["line"]            # escaped once, not twice
    assert "A\\$B" in v["line"]


def test_sector_view_universe_name_removed_after_the_scan_is_still_named():
    df = _sector_frame(["AAA"], requested=2, requested_tickers=["AAA", "GONE"],
                       unread=["GONE"], unscored=[], stale=[])
    v = sc.sector_view(df, universe_all=["AAA"], surface="scanner")
    assert _names(v) == ["GONE"]


def test_sector_view_record_names_unread_even_with_an_empty_universe():
    df = _sector_frame([], requested=2, unread=["XXX", "YYY"], download_failed=True)
    v = sc.sector_view(df, universe_all=[], surface="scanner")
    assert v["state"] == "some_not_ranked" and sorted(_names(v)) == ["XXX", "YYY"]
    assert all(r["why"] == "unread" for r in v["not_ranked"])


def test_sector_view_watchlist_added_after_the_scan_is_named_on_scanner_only():
    df = _sector_frame(["AAA"], requested=1, requested_tickers=["AAA"], unread=[],
                       unscored=[], stale=[])
    s = sc.sector_view(df, universe_all=["AAA"], watchlist=["NEWW"], surface="scanner")
    assert _names(s) == ["NEWW"] and s["not_ranked"][0]["why"] == "not_in_scan"
    assert "added after it ran" in s["not_ranked"][0]["reason"]
    assert s["not_ranked"][0]["tags"] == ["watchlist"]
    g = sc.sector_view(df, universe_all=["AAA"], watchlist=["NEWW"], surface="grow")
    assert g["state"] == "all_ranked" and g["not_ranked"] == []


def test_sector_view_cron_frame_watchlist_only_names_scanner_names_grow_omits():
    cron = _roundtrip_json(_sector_frame(UNIVERSE))          # every universe name ranked
    s = sc.sector_view(cron, universe_all=UNIVERSE, watchlist=["WLONLY", "AAA"],
                       surface="scanner")
    assert s["state"] == "some_not_ranked" and _names(s) == ["WLONLY"]
    r = s["not_ranked"][0]
    assert r["why"] == "not_in_scan"
    # an attrs-less frame can't say which scan it was (morning cron or a Home Refresh)
    assert r["reason"] == "not in this saved scan (🔍 Scan Now adds your watchlist)"
    assert "morning" not in r["reason"]
    g = sc.sector_view(cron, universe_all=UNIVERSE, watchlist=["WLONLY", "AAA"],
                       surface="grow")
    assert g["state"] == "all_ranked" and g["line"] is None


def test_sector_view_grow_leaves_held_names_out_scanner_keeps_them():
    df = _full_frame()
    g = sc.sector_view(df, universe_all=UNIVERSE, held=["bbb", "DDD"], surface="grow")
    assert _names(g) == ["CCC"] and g["n_expected"] == 3
    assert "BBB" not in g["line"] and "DDD" not in g["line"]
    s = sc.sector_view(df, universe_all=UNIVERSE, held=["bbb", "DDD"], surface="scanner")
    assert sorted(_names(s)) == ["BBB", "CCC", "DDD"]


def test_sector_view_grow_all_missing_names_held_reads_all_ranked():
    df = _sector_frame(["AAA"], requested=2, requested_tickers=["AAA", "BBB"], unread=["BBB"],
                       unscored=[], stale=[])
    assert sc.sector_view(df, universe_all=["AAA", "BBB"], held=["BBB"],
                          surface="grow")["state"] == "all_ranked"


def test_sector_view_grow_every_expected_name_held_is_no_scan():
    # Round-3 review pin: on Grow held names are left out, so a frame whose only expected
    # name is held has nothing to compare -> no_scan, never all_ranked, and no line.
    df = _sector_frame([], requested=1, requested_tickers=["BBB"], unread=["BBB"],
                       unscored=[], stale=[])
    v = sc.sector_view(df, universe_all=["BBB"], held=["BBB"], surface="grow")
    assert v["state"] == "no_scan" and v["line"] is None and v["not_ranked"] == []


def test_sector_view_tags_watchlist_first_then_held():
    df = _sector_frame(["AAA"], requested=5, requested_tickers=list(UNIVERSE),
                       unread=["BBB", "CCC", "DDD", "EEE"], unscored=[], stale=[])
    v = sc.sector_view(df, universe_all=UNIVERSE, watchlist=["EEE", "CCC"], held=["BBB", "CCC"],
                       surface="scanner")
    assert _names(v) == ["CCC", "EEE", "BBB", "DDD"]       # watchlist (scan order), held, rest
    tags = {r["ticker"]: r["tags"] for r in v["not_ranked"]}
    assert tags == {"CCC": ["watchlist", "held"], "EEE": ["watchlist"], "BBB": ["held"],
                    "DDD": []}
    assert "CCC (watchlist, held)" in v["line"] and "EEE (watchlist)" in v["line"]


def test_sector_view_stale_without_a_date_and_precedence():
    df = _sector_frame([], requested=1, requested_tickers=["AAA"], unread=["AAA"],
                       stale=["AAA"], unscored=["AAA"])
    r = sc.sector_view(df, universe_all=["AAA"], surface="scanner")["not_ranked"][0]
    assert r["why"] == "stale" and r["reason"] == "no recent price bar"      # stale wins


def test_sector_view_old_record_without_new_attrs_says_it_doesnt_know_why():
    """A frame from before C2a: `requested` / `unread` only. A name not in `unread` is not
    explained, so it reads "doesn't record why", never "all read"."""
    df = _sector_frame(["AAA"], requested=3, unread=["BBB"])
    v = sc.sector_view(df, universe_all=["AAA", "BBB", "CCC"], surface="scanner")
    by = {r["ticker"]: r["why"] for r in v["not_ranked"]}
    assert by == {"BBB": "unread", "CCC": "unrecorded"}


def test_sector_view_line_escapes_dollar_and_is_plain_text():
    df = _sector_frame([], requested=1, requested_tickers=["A$B"], unread=["A$B"])
    line = sc.sector_view(df, universe_all=[], surface="scanner")["line"]
    assert "\\$" in line and "<" not in line and ">" not in line


def test_sector_view_line_makes_no_time_promise():
    line = sc.sector_view(_full_frame(), universe_all=UNIVERSE, surface="scanner")["line"]
    for word in ("minute", "in a few", "soon", "shortly"):
        assert word not in line


@pytest.mark.parametrize("df", [None, "x", 7, [], {}])
def test_sector_view_not_a_frame_is_no_scan(df):
    v = sc.sector_view(df, universe_all=UNIVERSE, surface="scanner")
    assert v["state"] == "no_scan" and v["line"] is None and v["not_ranked"] == []


def test_sector_view_empty_frame_and_empty_universe_is_not_all_ranked():
    v = sc.sector_view(pd.DataFrame(), universe_all=[], surface="scanner")
    assert v["state"] == "no_scan"
    v2 = sc.sector_view(pd.DataFrame(), universe_all=["AAA"], surface="grow")
    assert v2["state"] == "some_not_ranked" and _names(v2) == ["AAA"]


@pytest.mark.parametrize("kw", [
    dict(universe_all=None), dict(universe_all=5), dict(universe_all=[None, 3, "", "aaa"]),
    dict(universe_all=UNIVERSE, watchlist="AAA"), dict(universe_all=UNIVERSE, held=12),
    dict(universe_all=UNIVERSE, surface=None), dict(universe_all=UNIVERSE, surface="???"),
])
def test_sector_view_garbage_inputs_never_raise(kw):
    kw.setdefault("surface", "scanner")
    v = sc.sector_view(_full_frame(), **kw)
    assert v["state"] in ("all_ranked", "some_not_ranked", "no_scan")
    assert isinstance(v["not_ranked"], list)


def test_sector_view_frame_without_ticker_column_ranks_nothing():
    df = pd.DataFrame({"x": [1]})
    df.attrs.update(requested=1, requested_tickers=["AAA"], unread=["AAA"])
    assert _names(sc.sector_view(df, universe_all=["AAA"], surface="scanner")) == ["AAA"]


# ── movers_view ──────────────────────────────────────────────────────────────

def _cov(**attrs):
    return sc.read_record(_movers_frame(**attrs))


def test_movers_view_read_equals_requested_is_no_line():
    v = sc.movers_view(True, _cov(requested=200, read=200, unread=[], stale=[]))
    assert v["state"] == "complete" and v["line"] is None
    assert v["discovery_screened"] is True and v["discovery_n"] == 200


def test_movers_view_partial_gives_counts_and_states_the_call():
    cov = _cov(requested=200, read=170, unread=["U%d" % i for i in range(10)],
               stale=["S%d" % i for i in range(20)])
    v = sc.movers_view(True, cov, n_movers=0, when="today")
    assert v["state"] == "partial"
    assert (v["unread"], v["stale"], v["read"], v["requested"]) == (10, 20, 170, 200)
    line = v["line"]
    assert (f"Breakout movers: none of the 170 discovery names read cleared +{_GAIN}% today; "
            "30 weren't read (20 behind the newest bar, 10 not returned), no call on those; "
            "the next Brief refresh re-reads them (🔄 Refresh Signals at once).") == line
    assert v["discovery_screened"] is True and v["discovery_n"] == 170


def test_movers_view_uses_the_constant_not_a_literal(monkeypatch):
    monkeypatch.setattr(sc, "MOVER_MIN_DAY_GAIN_PCT", 7.5)
    cov = _cov(requested=10, read=9, unread=["A"], stale=[])
    assert "+7.5%" in sc.movers_view(True, cov, n_movers=2)["line"]


def test_movers_view_names_the_count_of_movers_when_known():
    cov = _cov(requested=10, read=8, unread=[], stale=["A", "B"])
    line = sc.movers_view(True, cov, n_movers=3)["line"]
    assert f"3 of the 8 discovery names read cleared +{_GAIN}%" in line
    assert "2 weren't read (2 behind the newest bar)" in line
    line2 = sc.movers_view(True, cov)["line"]          # count unknown: no invented number
    assert "none" not in line2 and "8 discovery names read were checked" in line2


def test_movers_view_singular_and_only_stale_or_only_unread():
    one = sc.movers_view(True, _cov(requested=10, read=9, unread=["A"], stale=[]), n_movers=0)
    assert "1 wasn't read (1 not returned)" in one["line"]
    st = sc.movers_view(True, _cov(requested=10, read=9, unread=[], stale=["A"]), n_movers=0)
    assert "(1 behind the newest bar)" in st["line"] and "not returned" not in st["line"]


def test_movers_view_false_keeps_the_not_checked_text():
    v = sc.movers_view(False, None)
    assert v["state"] == "not_checked" and v["discovery_screened"] is False
    assert v["line"].startswith("⚠️ Breakout movers not checked: the discovery list's day moves")
    assert "so no breakout mover is in today's picks" in v["line"]
    assert "🔄 Refresh Signals retries it at once" in v["line"]
    assert sc.movers_view(False, _cov(requested=1, read=1))["state"] == "not_checked"


def test_movers_view_gapped_names_are_counted_and_the_day_is_named():
    cov = _cov(requested=10, read=6, unread=["A"], stale=["B"], gapped=["C", "D"],
               gap_missing=["2026-12-22"])
    v = sc.movers_view(True, cov, n_movers=0, when="today")
    assert v["state"] == "partial" and v["gapped"] == 2 and v["gapped_names"] == ["C", "D"]
    assert (v["read"], v["unread"], v["stale"]) == (6, 1, 1)
    assert "4 weren't read (1 behind the newest bar, 1 not returned, " \
           "2 with no close for Tue Dec 22), no call on those" in v["line"]


def test_movers_view_gapped_without_a_named_day_says_missing_a_session():
    cov = _cov(requested=5, read=4, unread=[], stale=[], gapped=["C"])
    v = sc.movers_view(True, cov, n_movers=1, when="today")
    assert "(1 missing a session)" in v["line"] and v["gapped"] == 1


def test_movers_view_gapped_record_must_add_up():
    # 5 + 1 + 0 + 0 + 1 = 7 != 10: the counts contradict, so none is trusted
    v = sc.movers_view(True, _cov(requested=10, read=5, unread=["A"], stale=[], gapped=["C"]))
    assert v["state"] == "unrecorded"


def test_movers_view_a_legacy_record_without_the_gapped_keys_stays_consistent():
    v = sc.movers_view(True, _cov(requested=10, read=9, unread=["A"], stale=[]), n_movers=0)
    assert v["state"] == "partial" and v["gapped"] == 0 and v["gapped_names"] == []
    assert "gap" not in v["line"] and "missing a session" not in v["line"]
    full = sc.movers_view(True, _cov(requested=4, read=4, unread=[], stale=[]))
    assert full["state"] == "complete"


def test_read_record_parses_gapped_and_sorts_the_missing_days():
    rec = _cov(requested=3, read=1, unread=[], stale=[], gapped=["b", "a"],
               gap_missing=[date(2026, 12, 22), "2026-12-21", "junk"])
    assert rec["gapped"] == ["B", "A"] and rec["gap_missing"] == ["2026-12-21", "2026-12-22"]
    assert sc.read_record(_movers_frame(requested=3, read=3, unread=[], stale=[]))["gapped"] is None


def test_movers_view_none_means_the_lane_did_not_run():
    v = sc.movers_view(None, _cov(requested=1, read=1))
    assert v["state"] == "not_run" and v["line"] is None and v["discovery_screened"] is False


def test_movers_view_true_with_no_coverage_does_not_count_discovery():
    for cov in (None, {}, "x", _cov(requested=5)):       # older memo / dropped attrs / no read
        v = sc.movers_view(True, cov)
        assert v["state"] == "unrecorded" and v["discovery_screened"] is False
        assert v["discovery_n"] == 0
        assert "didn't record how many discovery names were read" in v["line"]
        assert "isn't counted as screened" in v["line"]


def test_movers_view_nothing_read_is_not_screened():
    v = sc.movers_view(True, _cov(requested=1, read=0, unread=["A"], stale=[]))
    assert v["state"] == "partial" and v["discovery_screened"] is False
    assert v["line"].startswith("Breakout movers: no discovery name was read;")


@pytest.mark.parametrize("attrs", [
    dict(requested=10, read=7, unread=["A"], stale=[]),            # 7 + 1 + 0 != 10
    dict(requested=10, read=7, unread=[], stale=["A", "B", "C", "D"]),   # 7 + 0 + 4 != 10
    dict(requested=10, read=9, unread=[], stale=[]),               # a missing name unaccounted
    dict(requested=10, read=10, unread=["A"], stale=[]),           # more than requested
])
def test_movers_view_inconsistent_record_is_unrecorded_not_contradictory(attrs):
    v = sc.movers_view(True, _cov(**attrs), n_movers=0)
    assert v["state"] == "unrecorded" and v["discovery_screened"] is False
    assert v["discovery_n"] == 0
    assert "didn't record how many discovery names were read" in v["line"]


def test_movers_view_read_above_requested_is_garbage_not_clean():
    assert sc.movers_view(True, {"requested": 5, "read": 9})["state"] == "unrecorded"


def test_movers_view_accepts_a_raw_attrs_dict_and_a_frame():
    raw = {"requested": 10, "read": 9, "unread": ["A"], "stale": []}
    assert sc.movers_view(True, raw)["state"] == "partial"
    assert sc.movers_view(True, _movers_frame(**raw))["state"] == "partial"


def test_movers_view_no_time_promise_and_plain_text():
    line = sc.movers_view(True, _cov(requested=10, read=9, unread=["A"], stale=[]),
                          n_movers=0)["line"]
    assert "minute" not in line and "<" not in line


@pytest.mark.parametrize("checked", [None, True, False, "yes", 1, 0, object()])
@pytest.mark.parametrize("cov", [None, "x", 5, [], {"read": "a"}, {"requested": None}])
def test_movers_view_garbage_never_raises(checked, cov):
    v = sc.movers_view(checked, cov, n_movers="x", when=None)
    assert isinstance(v, dict) and "state" in v


# ── movers_cache_long ────────────────────────────────────────────────────────

def test_movers_cache_long_exactly_at_and_just_below_the_knob():
    assert sc.MOVERS_CACHE_LONG_MIN_READ_PCT == 90
    assert sc.movers_cache_long({"requested": 10, "read": 9}) is True        # exactly 90%
    assert sc.movers_cache_long({"requested": 100, "read": 90}) is True
    assert sc.movers_cache_long({"requested": 110, "read": 99}) is True      # float-safe
    assert sc.movers_cache_long({"requested": 200, "read": 180}) is True
    assert sc.movers_cache_long({"requested": 100, "read": 89}) is False     # just below
    assert sc.movers_cache_long({"requested": 200, "read": 179}) is False
    assert sc.movers_cache_long({"requested": 10, "read": 8}) is False
    assert sc.movers_cache_long({"requested": 10, "read": 10}) is True
    assert sc.movers_cache_long({"requested": 10, "read": 0}) is False


def test_movers_cache_long_missing_or_garbage_is_the_short_cache():
    for attrs in (None, {}, "x", {"requested": 0, "read": 0}, {"requested": 10},
                  {"read": 10}, {"requested": 10, "read": 11}, {"requested": "a", "read": 1}):
        assert sc.movers_cache_long(attrs) is False


def test_movers_cache_long_takes_attrs_a_record_or_a_frame():
    attrs = {"requested": 10, "read": 9, "unread": ["A"], "stale": []}
    assert sc.movers_cache_long(attrs) is True
    assert sc.movers_cache_long(sc.read_record(_movers_frame(**attrs))) is True
    assert sc.movers_cache_long(_movers_frame(**attrs)) is True


def test_movers_cache_knob_is_cache_plumbing_not_in_constants():
    assert not hasattr(constants, "MOVERS_CACHE_LONG_MIN_READ_PCT")


# ── funnel_reach ─────────────────────────────────────────────────────────────

def _scan(ranked, **attrs):
    return _sector_frame(ranked, **attrs)


def test_funnel_reach_counts_what_was_read_not_what_was_requested():
    scan = _scan(["AAA", "BBB", "WL1"], requested=6, requested_tickers=["AAA", "BBB", "CCC",
                 "DDD", "WL1", "WL2"], unread=["CCC", "WL2"], unscored=["DDD"], stale=[])
    f = sc.funnel_reach(scan, ["AAA", "BBB", "CCC", "DDD"], ["WL1", "WL2", "AAA"],
                        sc.read_record(_movers_frame(
                            requested=200, read=170, unread=["U%d" % i for i in range(30)],
                            stale=[])), True)
    assert f["tracked"] == 3          # AAA, BBB ranked + DDD unscored; CCC unread not counted
    assert f["watchlist_only"] == 1   # WL1 only; WL2 unread
    assert f["discovery"] == 170      # coverage["read"], not the 200 asked for
    assert f["screened"] == 174 and f["discovery_counted"] is True
    assert f["src_text"] == "3 tracked + 1 watchlist-only + 170 discovery"


def test_funnel_reach_cron_frame_does_not_count_unrequested_watchlist_names():
    """A cron frame never asked for the watchlist-only names, so they are not "screened"."""
    scan = _roundtrip_json(_scan(["AAA", "BBB"]))
    f = sc.funnel_reach(scan, ["AAA", "BBB", "CCC"], ["ZZZ", "YYY"], None, None)
    assert f["tracked"] == 2 and f["watchlist_only"] == 0 and f["screened"] == 2
    assert f["src_text"] == "2 tracked"


def test_funnel_reach_discovery_only_when_the_movers_lane_read_prices():
    scan = _scan(["AAA"])
    cov = sc.read_record(_movers_frame(requested=10, read=9, unread=["A"], stale=[]))
    for checked in (False, None):
        f = sc.funnel_reach(scan, ["AAA"], [], cov, checked)
        assert f["discovery"] == 0 and f["discovery_counted"] is False
    f = sc.funnel_reach(scan, ["AAA"], [], cov, True)
    assert f["discovery"] == 9 and f["src_text"] == "1 tracked + 9 discovery"


def test_funnel_reach_inconsistent_coverage_is_not_counted_like_movers_view():
    """One detector: counts-without-lists (requested 10, read 9, nothing named) is
    "unrecorded" on movers_view, so the funnel must not caption 9 discovery names either."""
    bad = {"requested": 10, "read": 9}
    assert sc.movers_view(True, bad)["state"] == "unrecorded"
    f = sc.funnel_reach(_scan(["AAA"]), ["AAA"], [], bad, True, finalists=1)
    assert f["discovery"] == 0 and f["discovery_counted"] is False
    assert f["discovery_note"] == "the discovery count wasn't recorded"
    assert "9 discovery" not in f["src_text"] and "9 discovery" not in f["caption"]
    assert f["screened"] == 1


def test_funnel_reach_consistent_partial_and_complete_records_still_count_read():
    for attrs in (dict(requested=10, read=9, unread=["A"], stale=[]),
                  dict(requested=10, read=7, unread=["A"], stale=["B", "C"]),
                  dict(requested=10, read=10, unread=[], stale=[])):
        f = sc.funnel_reach(_scan(["AAA"]), ["AAA"], [], attrs, True)
        assert f["discovery"] == attrs["read"] and f["discovery_counted"] is True
        assert f["discovery_note"] is None


def test_funnel_reach_true_with_no_coverage_does_not_count_discovery():
    f = sc.funnel_reach(_scan(["AAA"]), ["AAA"], [], None, True, finalists=1)
    assert f["discovery"] == 0 and f["discovery_counted"] is False
    assert f["discovery_note"] == "the discovery count wasn't recorded"
    assert "wasn't recorded" in f["caption"] and "no discovery names are counted" in f["caption"]


def test_funnel_reach_sankey_needs_screened_at_least_finalists():
    scan = _scan(["AAA", "BBB", "CCC"])
    uni = ["AAA", "BBB", "CCC"]
    ok = sc.funnel_reach(scan, uni, [], None, None, finalists=3, picks=2)
    assert ok["sankey"] is True and ok["screened"] == 3
    over = sc.funnel_reach(scan, uni, [], None, None, finalists=4, picks=2)
    assert over["sankey"] is False                      # screened 3 < finalists 4
    assert sc.funnel_reach(scan, uni, [], None, None, finalists=3, picks=4)["sankey"] is False
    assert sc.funnel_reach(scan, uni, [], None, None, finalists=0)["sankey"] is False
    assert sc.funnel_reach(scan, uni, [], None, None)["sankey"] is False       # unknown finalists
    assert sc.funnel_reach(scan, uni, [], None, None, finalists=3)["sankey"] is True


def test_funnel_reach_caption_shapes():
    scan = _scan(["AAA", "BBB"])
    f = sc.funnel_reach(scan, ["AAA", "BBB"], [], None, None, finalists=2)
    assert f["caption"] == "🔭 Screened 2 tracked names → 2 reached full composite scoring."
    g = sc.funnel_reach(scan, ["AAA", "BBB"], [], None, None, finalists=0)
    assert g["caption"] == "🔭 Screened 2 tracked names — run Refresh Signals for a fresh pass."
    assert sc.funnel_reach(None, ["AAA"], [], None, None)["caption"] is None


def test_funnel_reach_empty_or_garbage_inputs_are_zero_and_never_raise():
    for scan in (None, "x", pd.DataFrame(), 7):
        f = sc.funnel_reach(scan, None, 5, "x", "y", finalists="z", picks=object())
        assert f["screened"] == 0 and f["sankey"] is False and f["caption"] is None
    f = sc.funnel_reach(_scan(["AAA"]), ["AAA", None, 3], [None], {"read": "x"}, True)
    assert f["tracked"] == 1 and f["discovery"] == 0


def test_funnel_reach_unscored_name_counts_as_read():
    scan = _scan([], requested=2, requested_tickers=["AAA", "BBB"], unread=["BBB"],
                 unscored=["AAA"], stale=[])
    f = sc.funnel_reach(scan, ["AAA", "BBB"], [], None, None)
    assert f["tracked"] == 1 and f["screened"] == 1


# ── grow_paths_show ──────────────────────────────────────────────────────────

def test_grow_paths_show_buying_day_and_trend_holds_only():
    from stock_analyzer import trend_hold
    assert sc.grow_paths_show(None) is True
    assert sc.grow_paths_show({"check": trend_hold.CHECK_TREND}) is True
    assert sc.grow_paths_show({"check": trend_hold.CHECK_UNREAD}) is True
    assert trend_hold.CHECK_TREND == "trend" and trend_hold.CHECK_UNREAD == "trend_unread"


@pytest.mark.parametrize("check", ["tone_unread", "macro_unread", "trades_unread",
                                   "not_today", "macro", "tone", "stale", "news", "whatever"])
def test_grow_paths_show_other_holds_are_false(check):
    assert sc.grow_paths_show({"check": check}) is False


def test_grow_paths_show_bear_and_scan_hold_and_garbage_are_false():
    assert sc.grow_paths_show(None, bear=True) is False
    assert sc.grow_paths_show(None, scan_hold=True) is False
    assert sc.grow_paths_show({"check": "trend"}, bear=True) is False
    for garbage in ("trend", 3, [], {}, {"check": None}, {"check": 5}):
        assert sc.grow_paths_show(garbage) is False


def test_grow_paths_show_agrees_with_entry_day_view_hold_kinds():
    """The kinds entry_day_view classifies: only trend / trend_unread show the lines."""
    from stock_analyzer import entry_day_view as edv
    for check, kind in edv._KIND_BY_CHECK.items():
        assert sc.grow_paths_show({"check": check}) is (kind in ("trend", "trend_unread"))


# ── module hygiene ───────────────────────────────────────────────────────────

def test_scan_coverage_is_a_gate_file():
    sys.path.insert(0, str(_ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/scan_coverage.py" in p._GATE_FILES


def test_scan_coverage_has_no_hardcoded_gain_threshold():
    src = (_ROOT / "stock_analyzer" / "scan_coverage.py").read_text(encoding="utf-8")
    assert "5.0" not in src and "+5%" not in src and "MOVER_MIN_DAY_GAIN_PCT" in src


# ── empty_scan_line (C2g: the empty-scan states) ─────────────────────────────

_HEAD = "No momentum ranking this run: "


def _empty_frame(**attrs):
    df = pd.DataFrame()
    df.attrs.update(attrs)
    return df


def test_empty_scan_line_none_input_says_it_didnt_record_why():
    assert sc.empty_scan_line(None, retry="🔍 Scan Now") == (
        _HEAD + "the scan returned nothing and didn't record why; 🔍 Scan Now retries.")


def test_empty_scan_line_attr_less_frame_is_case_one():
    assert sc.empty_scan_line(pd.DataFrame(), retry="🔍 Scan Now") == sc.empty_scan_line(
        None, retry="🔍 Scan Now")


def test_empty_scan_line_download_failed():
    df = _empty_frame(download_failed=True, requested=3, requested_tickers=["A", "B", "C"])
    assert sc.empty_scan_line(df, retry="🔄 Refresh Signals") == (
        _HEAD + "the price download failed, nothing was read; 🔄 Refresh Signals retries.")


def test_empty_scan_line_nothing_requested_has_no_retry_clause():
    for df in (_empty_frame(requested=0, requested_tickers=[], unread=[], unscored=[], stale=[]),
               _empty_frame(requested_tickers=[]),
               _empty_frame(requested=0)):
        line = sc.empty_scan_line(df, retry="🔍 Scan Now")
        assert line == _HEAD + "no stock was selected to scan."
        assert "retries" not in line


def test_empty_scan_line_all_unread():
    df = _empty_frame(requested=3, requested_tickers=["A", "B", "C"],
                      unread=["A", "B", "C"], unscored=[], stale=[])
    assert sc.empty_scan_line(df, retry="🔍 Scan Now") == (
        _HEAD + "none of the 3 names could be ranked (3 couldn't be read). 🔍 Scan Now retries.")


def test_empty_scan_line_mixed_unread_unscored_stale():
    df = _empty_frame(requested=3, requested_tickers=["A", "B", "C"], unread=["A", "B"],
                      unscored=["C"], stale=[])
    assert sc.empty_scan_line(df, retry="🔍 Scan Now") == (
        _HEAD + "none of the 3 names could be ranked (2 couldn't be read, 1 couldn't be "
        "scored). 🔍 Scan Now retries.")
    df = _empty_frame(requested=6, requested_tickers=list("ABCDEF"), unread=["A"],
                      unscored=["B", "C"],
                      stale=[{"ticker": "D", "last_bar": "2026-12-01"},
                             {"ticker": "E", "last_bar": None},
                             {"ticker": "F", "last_bar": "2026-12-02"}])
    assert sc.empty_scan_line(df, retry="🔍 Scan Now") == (
        _HEAD + "none of the 6 names could be ranked (1 couldn't be read, 2 couldn't be "
        "scored, 3 not trading recently). 🔍 Scan Now retries.")


def test_empty_scan_line_singular_name():
    df = _empty_frame(requested=1, requested_tickers=["A"], unread=["A"], unscored=[], stale=[])
    line = sc.empty_scan_line(df, retry="🔍 Scan Now")
    assert "none of the 1 name could be ranked" in line and "1 names" not in line


def test_empty_scan_line_inconsistent_record_falls_back_to_case_one():
    df = _empty_frame(requested=3, requested_tickers=["A", "B", "C"], unread=[], unscored=[],
                      stale=[])
    assert sc.empty_scan_line(df, retry="🔍 Scan Now") == sc.empty_scan_line(
        None, retry="🔍 Scan Now")


def test_empty_scan_line_escapes_a_dollar_in_the_retry_label():
    line = sc.empty_scan_line(None, retry="Scan $5 now")
    assert "Scan \\$5 now retries." in line
    assert "$5" not in line.replace("\\$5", "")


def test_empty_scan_line_prior_shown_suffix_on_every_case():
    suffix = " The table below is from the last scan."
    frames = [None,
              _empty_frame(download_failed=True),
              _empty_frame(requested=0, requested_tickers=[]),
              _empty_frame(requested=2, requested_tickers=["A", "B"], unread=["A", "B"])]
    for f in frames:
        plain = sc.empty_scan_line(f, retry="🔍 Scan Now")
        shown = sc.empty_scan_line(f, retry="🔍 Scan Now", prior_shown=True)
        assert not plain.endswith(suffix)
        assert shown == plain + suffix


def test_empty_scan_line_never_raises_on_garbage():
    class Boom:
        def __str__(self):
            raise RuntimeError("no")

    assert sc.empty_scan_line(object(), retry="🔍 Scan Now").startswith(_HEAD)
    assert sc.empty_scan_line(None, retry=Boom()).endswith("the button retries.")


def test_empty_scan_line_home_has_no_selection_so_an_empty_list_says_so_and_retries():
    # C2g review: 🏠 Home scans the whole sector list; an empty request there means the list
    # resolved empty, never that the owner picked nothing.
    df = _empty_frame(requested=0, requested_tickers=[], unread=[], unscored=[], stale=[])
    assert sc.empty_scan_line(df, retry="🔄 Refresh Signals", selectable=False) == (
        _HEAD + "the scan list was empty; 🔄 Refresh Signals retries.")
    assert "selected" not in sc.empty_scan_line(df, retry="x", selectable=False)


def test_empty_scan_line_a_self_contradicting_record_is_case_one():
    case1 = sc.empty_scan_line(None, retry="🔍 Scan Now")
    # requested differs from the request list
    assert sc.empty_scan_line(_empty_frame(requested=3, requested_tickers=[]),
                              retry="🔍 Scan Now") == case1
    assert sc.empty_scan_line(_empty_frame(requested=0, requested_tickers=["A"]),
                              retry="🔍 Scan Now") == case1
    # the unranked counts don't add up to what was requested
    df = _empty_frame(requested=3, requested_tickers=["A", "B", "C"], unread=["A"],
                      unscored=[], stale=[])
    assert sc.empty_scan_line(df, retry="🔍 Scan Now") == case1

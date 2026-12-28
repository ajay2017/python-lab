"""GroupReReadAfterTrade, lane B chunk 2 (owner 2026-12-28, variant C' with guards B1-B3b):
`page_sizing._plan` step 3 skips the pre-trade strip only for a cache that carries a real-int
`group_stamp_epoch` equal to the current epoch (written, in a later chunk, by app.py's post-trade
republish), and then aligns the emailed allocation rows to it.

Pinned here through the REAL `budget_view.postpass` cache and the REAL `plan_downstream` / `Ledger`:

  1  the marker: an int equal to the epoch keeps the group stamps; missing, a bool, another epoch or a
     str strips exactly as before; Home's own build (`lane_budget` not None) is unchanged whatever the
     marker says;
  2  B3: an emailed row for a name `group_restamp` re-decided (in `grow_tickers` and `bucket_of`) takes the
     re-stamped `group_set`;
  3  B3b: every other emailed row keeps its stored `group_set` but is flagged `group_stale` (the Ledger
     keeps its members bridged and charges its dollars to every group), only for a re-stamped cache; the
     Opus review's multi-group probe never gets MORE room than the unmarked run;
  4  the caller's `allocs` and cache are never mutated;
  5  the rounding boundary through the real Ledger: weights rounded to 35.0 with an exact 34.96% group
     get no size.
"""
import copy

import pandas as pd
import pytest

from stock_analyzer import budget_view as bv
from stock_analyzer import page_sizing as ps
from tests.test_page_sizing_c4a import (
    EPOCH, MEMO, _ask, _home, _pick, _plan, _sh, _t2_frame,
)

pytestmark = pytest.mark.fast

NEXT = EPOCH + 1                                     # the epoch after one in-app trade


def _spy(monkeypatch):
    """Record the cache and allocs `plan_downstream` is handed."""
    seen = {}
    real = bv.plan_downstream

    def spy(inputs, trades, allocs, c, *a, **k):
        seen["cache"] = c
        seen["allocs"] = allocs
        return real(inputs, trades, allocs, c, *a, **k)
    monkeypatch.setattr(bv, "plan_downstream", spy)
    return seen


def _stamped(allocs=None):
    df = _t2_frame()
    cache, grow = _home([_pick("GT1", 90, 50)], port_df=df, allocs=allocs)
    assert cache["bucket_of"]["GT1"]["group_set"] == []
    return df, cache, grow


def _run(cache, grow, df, *, epoch=NEXT, allocs=None, asks=None, **kw):
    return _plan(cache, asks or [_ask("XX")], mode="analysis", grow=grow, port_df=df, epoch=epoch,
                 allocs=allocs, wl_members=set(), wl_ready={}, **kw)


# ═══ 1. the marker ═══════════════════════════════════════════════════════════
def test_marker_helper_is_true_only_for_equal_real_ints():
    assert ps._marker_ok(8, 8) is True
    for m, e in ((None, 8), (True, 1), (1, True), (True, True), ("8", 8), (8, "8"), (8, 9), (8.0, 8),
                 (8, None), ([], []), (7, 8)):
        assert ps._marker_ok(m, e) is False, (m, e)


def test_marker_equal_to_the_epoch_skips_the_strip(monkeypatch):
    df, cache, grow = _stamped()
    cache["group_stamp_epoch"] = NEXT
    seen = _spy(monkeypatch)
    _run(cache, grow, df)
    assert seen["cache"]["bucket_of"]["GT1"]["group_set"] == []
    assert seen["cache"] is cache or seen["cache"] == cache          # passed through whole


@pytest.mark.parametrize("marker,epoch", [
    ("absent", NEXT),            # today's behaviour: no marker
    (True, 1),                   # a bool is not an epoch, even equal to 1
    (EPOCH, NEXT),               # another epoch (stale re-stamp)
    (NEXT + 1, NEXT),
    (str(NEXT), NEXT),           # a str
    (float(NEXT), NEXT),
    (None, NEXT),
    (NEXT, None),                # no epoch to compare
])
def test_a_missing_bool_other_epoch_or_str_marker_still_strips(monkeypatch, marker, epoch):
    df, cache, grow = _stamped()
    if marker != "absent":
        cache["group_stamp_epoch"] = marker
    seen = _spy(monkeypatch)
    _run(cache, grow, df, epoch=epoch)
    assert "group_set" not in seen["cache"]["bucket_of"]["GT1"]
    assert seen["cache"]["bucket_of"]["GT1"]["sector"] == "Tech"      # only the group side goes


@pytest.mark.parametrize("marker", ["absent", NEXT, EPOCH, True, "7", None])
def test_home_own_build_is_unchanged_whatever_the_marker_says(monkeypatch, marker):
    """The memo's epoch equals the current one (`lane_budget` not None): no strip, and the allocation
    rows are passed as they are, restamped or not."""
    emailed = {"EM": {"shares": 50, "dollars": 5000.0, "sector": "Fin", "sector_exempt": False,
                      "group_set": ["HE"]}}
    df, cache, grow = _stamped(allocs=emailed)
    if marker != "absent":
        cache["group_stamp_epoch"] = marker
    seen = _spy(monkeypatch)
    _run(cache, grow, df, epoch=EPOCH, allocs=emailed)
    assert seen["cache"]["bucket_of"]["GT1"]["group_set"] == []
    assert seen["allocs"]["EM"]["group_set"] == ["HE"]


# ═══ 2 + 3. B3 and B3b ═══════════════════════════════════════════════════════
def _row(**kw):
    r = {"shares": 50, "dollars": 5000.0, "sector": "Fin", "sector_exempt": False}
    r.update(kw)
    return r


def test_b3_an_emailed_row_in_bucket_of_takes_the_restamped_group_set(monkeypatch):
    emailed = {"GT1": _row(group_set=["OLD"])}
    df, cache, grow = _stamped(allocs=emailed)
    cache["bucket_of"]["GT1"]["group_set"] = ["HE"]        # the re-stamped set (post-trade)
    cache["group_stamp_epoch"] = NEXT
    seen = _spy(monkeypatch)
    _run(cache, grow, df, allocs=emailed)
    assert seen["allocs"]["GT1"]["group_set"] == ["HE"]
    assert seen["allocs"]["GT1"]["shares"] == 50           # nothing else of the row changes


def test_b3_the_plan_charges_the_new_set(monkeypatch):
    """GT1 was emailed (50 sh = 5,000) when it joined no held group. After the in-app trade its
    re-stamped set is HE's group: an ask that joins HE's group is charged GT1's dollars there."""
    emailed = {"GT1": _row(group_set=[])}
    df, cache, grow = _stamped(allocs=emailed)
    ask = _ask("ENRG", 190, sector="Energy", group_room={"set": ["HE"], "as_of": None, "worst": False})
    kw = dict(link_states=lambda pairs, today: {p: "clear" for p in pairs})
    cache["group_stamp_epoch"] = NEXT
    before = _sh(_run(cache, grow, df, allocs=emailed, asks=[ask], **kw), "ENRG")
    cache["bucket_of"]["GT1"]["group_set"] = ["HE"]
    after = _sh(_run(cache, grow, df, allocs=emailed, asks=[ask], **kw), "ENRG")
    assert before == 190 and after == 150                  # HE's room 20,000 less GT1's 5,000


def test_b3b_an_emailed_row_not_in_bucket_of_is_flagged_stale_only_when_restamped(monkeypatch):
    emailed = {"EM": _row(group_set=[])}
    df, cache, grow = _stamped(allocs=emailed)
    seen = _spy(monkeypatch)
    # not restamped: the row is passed untouched (the strip only ever touches bucket_of)
    _run(cache, grow, df, allocs=emailed)
    assert seen["allocs"]["EM"]["group_set"] == [] and "group_stale" not in seen["allocs"]["EM"]
    # restamped: its stored stamp is KEPT (it can merge held groups) and the row is flagged stale
    cache["group_stamp_epoch"] = NEXT
    _run(cache, grow, df, allocs=emailed)
    assert seen["allocs"]["EM"]["group_set"] == [] and seen["allocs"]["EM"]["group_stale"] is True
    assert seen["allocs"]["EM"]["sector"] == "Fin"          # the sector side stays exact
    assert "group_stale" not in emailed["EM"]               # the caller's row never carries the flag


def test_b3b_effect_on_a_real_ask_a_stale_empty_stamp_is_charged_to_every_group():
    emailed = {"EM": _row(group_set=[])}
    df = _t2_frame()
    cache, grow = _home([], port_df=df, allocs=emailed)      # no Grow pick: only EM is in play
    ask = _ask("ENRG", 190, sector="Energy", group_room={"set": ["HE"], "as_of": None, "worst": False})
    kw = dict(link_states=lambda pairs, today: {p: "clear" for p in pairs})
    plain = _sh(_run(cache, grow, df, allocs=emailed, asks=[ask], **kw), "ENRG")
    cache["group_stamp_epoch"] = NEXT
    marked = _sh(_run(cache, grow, df, allocs=emailed, asks=[ask], **kw), "ENRG")
    assert plain == 190                                     # EM's stale [] kept it out of HE's group
    assert marked == 150                                    # stale: charged to HE's group (20,000 - 5,000)


def test_released_rows_and_non_dict_rows_are_left_as_they_are(monkeypatch):
    emailed = {"GT1": _row(group_set=["OLD"]),
               "REL": _row(group_set=["OLD"], released_at="2026-12-28T15:00:00+00:00")}
    df, cache, grow = _stamped(allocs=emailed)
    cache["group_stamp_epoch"] = NEXT
    out = ps._align_alloc_stamps({**emailed, "JUNK": "x"}, cache)
    assert out["REL"] == emailed["REL"] and out["JUNK"] == "x"
    assert out["GT1"]["group_set"] == [] and "group_stale" not in out["GT1"]
    # keys are matched upper-cased and stripped, on both sides
    out = ps._align_alloc_stamps({" gt1 ": _row(group_set=["OLD"])}, cache)
    assert out[" gt1 "]["group_set"] == []


def test_a_row_without_a_group_set_key_stays_without_one_and_is_flagged():
    df, cache, grow = _stamped()
    cache["group_stamp_epoch"] = NEXT
    out = ps._align_alloc_stamps({"GT1": _row()}, cache)
    assert "group_set" not in out["GT1"] and out["GT1"]["group_stale"] is True   # UNKNOWN anyway


def test_b3_a_locked_lane_name_in_bucket_of_is_flagged_stale_not_copied():
    """`bucket_of` covers every Home candidate, a locked Watchlist lane card too, which keeps its pre-trade
    `group_room`: only a name in `grow_tickers` (the names `group_restamp` re-decided) is copied."""
    cache = {"grow_tickers": ["GT1"], "lane_tickers": ["LANE"],
             "bucket_of": {"GT1": {"group_set": ["NEW1"]}, "LANE": {"group_set": ["NEW2"]}}}
    allocs = {"GT1": _row(group_set=["OLD1"]), "LANE": _row(group_set=["OLD2"])}
    out = ps._align_alloc_stamps(allocs, cache)
    assert out["GT1"]["group_set"] == ["NEW1"] and "group_stale" not in out["GT1"]
    assert out["LANE"]["group_set"] == ["OLD2"] and out["LANE"]["group_stale"] is True
    assert allocs["LANE"] == _row(group_set=["OLD2"])                        # the input is untouched


def test_b3_a_grow_ticker_with_no_group_set_in_its_bucket_row_is_flagged_stale():
    cache = {"grow_tickers": ["GT1"], "bucket_of": {"GT1": {"sector": "Tech"}}}
    out = ps._align_alloc_stamps({"GT1": _row(group_set=["OLD"])}, cache)
    assert out["GT1"]["group_set"] == ["OLD"] and out["GT1"]["group_stale"] is True


def test_the_reviewers_probe_a_multi_group_stale_row_gives_no_more_room_than_the_unmarked_run():
    """Held A 15k, B 15k, C 35k, D 35k; E emailed 5,000 with a stored set [A, B] (merges A and B); an ask
    stamped [A]. HEAD / the unmarked (strip) run leaves it no room; dropping E's stamp would have given
    it 15,000. The marked run keeps the bridge: no MORE room than the unmarked run."""
    rows = [("HA", 15000.0, "Tech"), ("HB", 15000.0, "Energy"), ("HC", 35000.0, "Health"),
            ("HD", 35000.0, "Fin")]
    df = pd.DataFrame(rows, columns=["Ticker", "Market Value", "Sector"])
    emailed = {"EM": _row(group_set=["HA", "HB"])}
    cache, grow = _home([], port_df=df, allocs=emailed)
    ask = _ask("XX", 100, sector="Media", group_room={"set": ["HA"], "as_of": None, "worst": False})
    kw = dict(link_states=lambda pairs, today: {p: "clear" for p in pairs})
    unmarked = _sh(_run(cache, grow, df, allocs=emailed, asks=[ask], **kw), "XX")
    cache["group_stamp_epoch"] = NEXT
    marked = _sh(_run(cache, grow, df, allocs=emailed, asks=[ask], **kw), "XX")
    assert (marked or 0) <= (unmarked or 0)


@pytest.mark.parametrize("allocs", [None, [], "x", 5])
def test_a_non_dict_allocs_is_returned_unchanged(allocs):
    df, cache, grow = _stamped()
    assert ps._align_alloc_stamps(allocs, cache) is allocs


def test_a_cache_without_bucket_of_flags_every_emailed_row_stale():
    out = ps._align_alloc_stamps({"EM": _row(group_set=["HE"])}, {"bucket_of": None})
    assert out["EM"]["group_set"] == ["HE"] and out["EM"]["group_stale"] is True


# ═══ 4. nothing of the caller's is mutated ═══════════════════════════════════
def test_the_callers_allocs_and_cache_are_never_mutated(monkeypatch):
    emailed = {"GT1": _row(group_set=["OLD"]), "EM": _row(group_set=[]),
               "REL": _row(group_set=["X"], released_at="2026-12-28T15:00:00+00:00")}
    df, cache, grow = _stamped(allocs=emailed)
    cache["bucket_of"]["GT1"]["group_set"] = ["HE"]
    cache["group_stamp_epoch"] = NEXT
    a_before, c_before = copy.deepcopy(emailed), copy.deepcopy(cache)
    seen = _spy(monkeypatch)
    _run(cache, grow, df, allocs=emailed)
    assert emailed == a_before and cache == c_before
    assert seen["allocs"] is not emailed and seen["allocs"]["EM"] is not emailed["EM"]
    assert seen["allocs"]["GT1"]["group_set"] == ["HE"] and "group_stale" not in seen["allocs"]["GT1"]
    assert seen["allocs"]["EM"]["group_set"] == [] and seen["allocs"]["EM"]["group_stale"] is True


# ═══ 5. the rounding boundary, through the real Ledger ═══════════════════════
def test_weights_rounded_to_the_cap_with_an_exact_group_under_it_gets_no_size():
    """The held group is 34.96% by exact market value (40 dollars of room under the cap on a 100,000
    book) while the group read's rounded weights say 35.0. A pick re-stamped with that group's set, asking
    for 24 sh at 100, gets NO share from the Ledger: the exact room is under one share."""
    rows = [("HA", 20000.0, "Tech"), ("HB", 14960.0, "Tech"), ("HE", 20000.0, "Energy"),
            ("HH", 25040.0, "Health"), ("HF", 20000.0, "Fin")]
    df = pd.DataFrame(rows, columns=["Ticker", "Market Value", "Sector"])
    assert sum(r[1] for r in rows) == 100000.0
    cache, grow = _home([_pick("GT1", 90, 50)], port_df=df)
    cache["group_stamp_epoch"] = NEXT
    ask = _ask("NEWG", 24, sector="Comm",
               group_room={"set": ["HA", "HB"], "as_of": None, "worst": False})
    kw = dict(link_states=lambda pairs, today: {p: "clear" for p in pairs})
    out = _run(cache, grow, df, asks=[ask], **kw)
    assert _sh(out, "NEWG") is None
    assert out["results"]["NEWG"]["status"] != "sized"
    # control: with 1,000 dollars more room (HB at 34.0%) the same ask is sized, so the cut above is the room
    rows2 = [("HA", 20000.0, "Tech"), ("HB", 14000.0, "Tech"), ("HE", 20000.0, "Energy"),
             ("HH", 26000.0, "Health"), ("HF", 20000.0, "Fin")]
    df2 = pd.DataFrame(rows2, columns=["Ticker", "Market Value", "Sector"])
    cache2, grow2 = _home([_pick("GT1", 90, 50)], port_df=df2)
    cache2["group_stamp_epoch"] = NEXT
    out2 = _run(cache2, grow2, df2, asks=[ask], **kw)
    assert _sh(out2, "NEWG") == 10

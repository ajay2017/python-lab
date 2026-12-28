"""GroupReReadAfterTrade (owner 2026-12-28, B3b with the Opus review's fix): a live allocation row flagged
`group_stale` True keeps its stored `group_set` MERGED (the held names it bridges stay one bucket) and
charges its dollars to the worst-case group charge (`_unk_grp`: every group bucket), never to the merged
bucket's own committed dollars. A row without the flag, or with any value but `True`, is exactly HEAD.
The flag is set only on an in-memory copy by `page_sizing._align_alloc_stamps`.
"""
import copy

import pytest

from stock_analyzer import cap_room
from stock_analyzer.constants import GROUP_CEILING
from tests.test_cap_room import _frame

pytestmark = pytest.mark.fast

GROSS = 100000.0
CAP_D = GROUP_CEILING / 100.0 * GROSS
# A 15k + B 15k (one group by an emailed stamp), C 35k, D 35k: four sectors so no sector room binds
ROWS = [("A", 15000.0, "Tech"), ("B", 15000.0, "Energy"), ("C", 35000.0, "Health"),
        ("D", 35000.0, "Fin")]


def _row(group_set, **kw):
    r = {"shares": 50, "dollars": 5000.0, "sector": "Comm", "sector_exempt": False,
         "group_set": group_set}
    r.update(kw)
    return r


def _x(tk="X", group=("A",)):
    return cap_room.meta_of({"ticker": tk, "sector": "Media",
                             "group_room": {"set": list(group), "as_of": None, "worst": False}},
                            is_etf=False)


def _ledger(allocs, metas=None, rows=ROWS):
    meta = metas if metas is not None else {"X": _x()}
    rooms = {"frame": _frame(rows), "meta": meta, "extra_committed": None}
    led = cap_room.build_ledger(rooms, {}, allocs)
    assert led is not None
    return led


def _room(led, tk="X", group=("A",)):
    return led.room_for(tk, _x(tk, group))["group"]


def test_the_reviewers_probe_a_stale_multi_group_row_keeps_the_bridge():
    """HEAD: E's stored set [A, B] merges A and B, so X (stamped [A]) finds 30k held + 5k charged =
    nothing left. Dropping E's stamp would lose the merge (room 15k, WIDER): the stale rule must not."""
    head = _room(_ledger({"E": _row(["A", "B"])}))
    assert head["dollars"] == pytest.approx(max(0.0, CAP_D - 30000.0 - 5000.0))
    dropped = _row(["A", "B"])
    del dropped["group_set"]
    assert _room(_ledger({"E": dropped}))["dollars"] > head["dollars"]           # why a pop is wrong
    stale = _room(_ledger({"E": _row(["A", "B"], group_stale=True)}))
    assert stale["dollars"] == pytest.approx(head["dollars"])                    # no wider than HEAD
    assert stale["dollars"] <= head["dollars"] + 1e-9


def test_a_stale_row_charges_the_worst_case_not_the_merged_buckets_own_dollars():
    led = _ledger({"E": _row(["A", "B"], group_stale=True)})
    room = _room(led)
    assert room["unknown"] == pytest.approx(5000.0)                              # `_unk_grp`
    # the merged bucket carries no committed dollars: the room without the worst case is the holdings'
    assert room["dollars_ex_unknown"] == pytest.approx(CAP_D - 30000.0)
    assert room["used_today"] is True
    # and the bridge itself is kept: A + B + the ask are one closure (30k held)
    assert led._unk_grp == pytest.approx(5000.0)
    assert sum(b["committed"] for b in led._buckets.values()) == pytest.approx(0.0)


def test_a_stale_empty_stamp_is_charged_to_every_group_bucket():
    plain = _room(_ledger({"E": _row([])}))                    # HEAD: its own bucket only
    stale = _room(_ledger({"E": _row([], group_stale=True)}))
    assert plain["dollars"] == pytest.approx(CAP_D - 15000.0)
    assert stale["dollars"] == pytest.approx(CAP_D - 15000.0 - 5000.0)
    other = _room(_ledger({"E": _row([], group_stale=True)}, {"Y": _x("Y", ("C",))}), "Y", ("C",))
    assert other["dollars"] == pytest.approx(max(0.0, CAP_D - 35000.0 - 5000.0))


def test_a_stale_row_is_named_as_a_holder_of_every_group_it_is_charged_to():
    led = _ledger({"E": _row(["A", "B"], group_stale=True)}, {"X": _x(), "Y": _x("Y", ("C",))})
    assert [h["ticker"] for h in _room(led)["holders"]] == ["E"]
    assert [h["ticker"] for h in _room(led, "Y", ("C",))["holders"]] == ["E"]    # every group


def test_the_flag_is_honoured_only_when_it_is_exactly_true():
    base = _room(_ledger({"E": _row(["A", "B"])}))
    for flag in (False, None, 1, "yes", "True", [True]):
        assert _room(_ledger({"E": _row(["A", "B"], group_stale=flag)})) == base, flag


def test_a_row_without_the_flag_is_identical_to_head():
    rows = {"E": _row(["A", "B"]), "F": _row([]), "G": _row(["C"])}
    before = copy.deepcopy(rows)
    a = _ledger(rows)
    b = _ledger({k: dict(v, group_stale=False) for k, v in rows.items()})
    assert rows == before
    for tk, grp in (("X", ("A",)), ("Y", ("C",)), ("Z", ())):
        assert a.room_for(tk, _x(tk, grp)) == b.room_for(tk, _x(tk, grp))
    assert a.summary() == b.summary()


def test_the_sector_side_of_a_stale_row_is_unchanged():
    stale = _ledger({"E": _row(["A", "B"], group_stale=True)})
    plain = _ledger({"E": _row(["A", "B"])})
    for led in (stale, plain):
        assert led._sec_comm == {"Comm": 5000.0}
    sx = stale.room_for("X", _x())["sector"]
    px = plain.room_for("X", _x())["sector"]
    assert sx == px


def test_bridges_unknown_reads_a_stale_bought_name_as_untrusted():
    # X stamped [A, E]: E (bought, not held) is in X's closure
    meta = _x("X", ("A", "E"))
    plain = _ledger({"E": _row(["A", "B"])}, {"X": meta})
    stale = _ledger({"E": _row(["A", "B"], group_stale=True)}, {"X": meta})
    assert plain.bridges_unknown("X", meta) is False
    assert stale.bridges_unknown("X", meta) is True
    gone = _row(["A", "B"])
    del gone["group_set"]
    assert _ledger({"E": gone}, {"X": meta}).bridges_unknown("X", meta) is True      # UNKNOWN, as before


def test_a_zero_dollar_stale_row_changes_nothing():
    base = _room(_ledger({}))
    assert _room(_ledger({"E": _row(["A", "B"], group_stale=True, dollars=0.0, shares=0)})) == base

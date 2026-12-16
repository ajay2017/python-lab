"""#25 review fix (docs/plans/report-day-earnings.md): a MAYBE report-day earnings trim
(`action["report_conditional"]`, "If it hasn't reported yet, trim ...; if it already has, this
trim no longer applies") is CONDITIONAL, so no coordination reader may count it as a definite
N-share sale (the class `conditional_exit.is_conditional` fixed for the watch-the-close stop).
It must not cover, absorb or demote another sale: the definite trim stays visible at full size."""
import copy

import pytest

from stock_analyzer import act_sell_cover as asc
from stock_analyzer import act_trim_fold as fold_mod
from stock_analyzer import brief_trim_merge as btm
from stock_analyzer import held_trim_owner as hto
from stock_analyzer import report_window as rw
from tests.test_act_trim_fold import _act, _earn as _fold_earn
from tests.test_brief_trim_merge import _acts, earn, lock, weak

pytestmark = pytest.mark.fast


def _maybe(item, n_state=rw.MAYBE):
    """`item` (an earnings TRIM_TO_TARGET review item) as the MAYBE report-day card."""
    it = copy.deepcopy(item)
    it["action"]["report_conditional"] = True
    it["action"]["report_state"] = n_state
    return it


# -- the predicate ---------------------------------------------------------------------------

@pytest.mark.parametrize("item,expected", [
    ({"action": {"type": "TRIM_TO_TARGET", "report_conditional": True}}, True),
    ({"report_conditional": True}, True),
    ({"action": {"type": "TRIM_TO_TARGET", "report_conditional": False}}, False),
    ({"action": {"type": "TRIM_TO_TARGET"}}, False),
    ({"action": {"report_conditional": None}}, False),
    ({"action": "TRIM", "report_conditional": False}, False),
    ({"action": None}, False),
    ({}, False),
    (None, False),
    ("x", False),
    ([{"report_conditional": True}], False),
    (7, False),
])
def test_is_conditional_trim_boundaries(item, expected):
    assert rw.is_conditional_trim(item) is expected


# -- act_sell_cover.item_covers / held_trim_owner.brief_sell_names_ticker ---------------------

def test_a_maybe_earnings_trim_covers_nothing_but_the_same_item_without_the_flag_covers():
    base = earn(n=20)
    assert asc.item_covers(base) == {"AAA": {"exit": False, "shares": 20}}
    assert asc.item_covers(_maybe(base)) == {}
    assert asc.sell_cover_summary([], [_maybe(base)]) == {}


def test_a_maybe_trim_does_not_defer_a_standing_surface_but_a_definite_one_does():
    base = earn(n=20)
    assert hto.brief_sell_names_ticker(base, "AAA") is True
    assert hto.brief_sell_names_ticker(_maybe(base), "AAA") is False
    assert hto.brief_sell_tickers([], [_maybe(base)]) == set()
    # a definite trim on the name still covers beside the conditional one
    cov = asc.sell_cover_summary([], [_maybe(base), lock(n=25)])
    assert cov == {"AAA": {"exit": False, "shares": 25}}


# -- brief_trim_merge -------------------------------------------------------------------------

def test_a_larger_maybe_earnings_trim_does_not_demote_a_smaller_profit_lock_trim():
    e, lk = earn(n=40), lock(n=25)
    # control: with a definite earnings trim the lock IS demoted (this is the merge we guard)
    ctl = btm.one_trim_per_name([e, lk])
    assert [i["action"]["type"] for i in ctl if i["icon"] == "📍"] == ["TIGHTEN_ONLY"]
    out = btm.one_trim_per_name([_maybe(e), lk])
    locks = [i for i in out if i["icon"] == "📍"]
    assert locks[0]["action"]["type"] == "TRIM_AND_TIGHTEN"
    assert locks[0]["action"]["trim_shares"] == 25
    [mine] = [i for i in out if i["icon"] == "📅"]
    assert mine["action"]["trim_shares"] == 40 and mine["action"]["report_conditional"] is True
    assert len(_acts(out)) == 2 and "also covers" not in mine["why"]


def test_a_larger_maybe_earnings_trim_does_not_demote_a_smaller_weak_large_trim():
    e, w = earn(n=40), weak(n=30)
    ctl = btm.one_trim_per_name([e, w])
    assert [i["action"]["type"] for i in ctl if i["icon"] == "🔍"] == ["WATCH"]
    out = btm.one_trim_per_name([_maybe(e), w])
    [wk] = [i for i in out if i["icon"] == "🔍"]
    assert wk["action"]["type"] == "TRIM_TO_TARGET" and wk["action"]["trim_shares"] == 30
    assert "covered_by" not in wk["action"]
    assert len(_acts(out)) == 2


def test_a_smaller_maybe_trim_beside_a_definite_one_leaves_both_as_built():
    out = btm.one_trim_per_name([_maybe(earn(n=10)), weak(n=30)])
    assert len(_acts(out)) == 2
    assert all(i["action"].get("covered_by") is None for i in out)


# -- act_trim_fold._settle_subject ------------------------------------------------------------

def test_settle_subject_leaves_a_maybe_earnings_candidate_as_built():
    act = _act("deterioration_trim", n=10)
    item = _fold_earn(40)
    # control: a definite (non-MAYBE) earnings candidate settles to a payload
    ctl = fold_mod._settle_subject([item], [], act)
    assert ctl is not None and ctl[0] is not None and ctl[0]["trim_shares"] == 40
    open_ = copy.deepcopy(item)
    open_["action"]["report_state"] = rw.OPEN
    assert fold_mod._settle_subject([open_], [], act)[0]["trim_shares"] == 40
    maybe = copy.deepcopy(item)
    maybe["action"]["report_state"] = rw.MAYBE
    maybe["action"]["report_conditional"] = True
    assert fold_mod._settle_subject([maybe], [], act) is None
    # also when a definite candidate is beside it
    assert fold_mod._settle_subject([maybe, _fold_stop_lock()], [], act) is None


def _fold_stop_lock():
    from tests.test_act_trim_fold import _stop
    return _stop(True, shares=25)

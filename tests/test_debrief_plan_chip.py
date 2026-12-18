"""DebriefAmLabelsOnLateBuild: the 🌙 Evening Debrief header chip words the live-Brief plan from
the build's own time phase (evening_debrief.live_plan_chip)."""
from stock_analyzer import evening_debrief as ed
from stock_analyzer import tone_freshness as tf


def _brief(hold):
    return {"grow_today": {"entry_hold": hold}}


def _not_today(phase):
    return {"check": tf.CHECK_NOT_TODAY, "phase": phase}


def test_after_close_build_is_not_called_an_am_plan():
    chip = ed.live_plan_chip(_brief(_not_today(tf.PHASE_AFTER_CLOSE)), closed=False)
    assert chip == ed.LIVE_PLAN_CHIP_AFTER_CLOSE
    assert "AM plan" not in chip
    assert "after the close" in chip


def test_unread_hold_carrying_after_close_phase_reads_after_close():
    hold = {"check": tf.CHECK_UNREAD, "phase": tf.PHASE_AFTER_CLOSE}
    assert ed.live_plan_chip(_brief(hold), closed=False) == ed.LIVE_PLAN_CHIP_AFTER_CLOSE


def test_pre_open_and_in_session_builds_keep_the_drift_wording():
    pre = ed.live_plan_chip(_brief(_not_today(tf.PHASE_PRE_OPEN)), closed=False)
    assert pre == ed.LIVE_PLAN_CHIP_DRIFT
    assert "may have drifted from open" in pre
    assert ed.live_plan_chip(_brief(None), closed=False) == ed.LIVE_PLAN_CHIP_DRIFT
    assert ed.live_plan_chip({"grow_today": {}}, closed=False) == ed.LIVE_PLAN_CHIP_DRIFT


def test_closed_day_keeps_the_no_drift_form_whatever_the_phase():
    assert ed.live_plan_chip(_brief(_not_today(tf.PHASE_AFTER_CLOSE)), closed=True) == ed.LIVE_PLAN_CHIP_CLOSED
    assert "drifted" not in ed.LIVE_PLAN_CHIP_CLOSED


def test_bad_input_never_raises():
    for bad in (None, "x", 3, {"grow_today": "x"}, {"grow_today": {"entry_hold": "x"}}):
        assert ed.live_plan_chip(bad, closed=False) == ed.LIVE_PLAN_CHIP_DRIFT

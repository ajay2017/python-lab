"""R3 C4: memo currency on the all-clear and DB-write surfaces (pure functions).

`memo_state` says whether Home's Brief memo is still the Brief for today's book;
`summary_act_mode`, `thesis_write_allowed`, `signals_step_down` and `pre_trade_line`
are the decisions Summary Act Today, the weekly State-of-Portfolio write and the
Signals headline take from it. Date is checked first, so a missing epoch on a dated
memo is "book_changed", never "current".
"""
import pytest

from stock_analyzer import home_currency as hc

pytestmark = pytest.mark.fast

TODAY = "2026-12-04"


def _memo(**kw):
    m = {"date": TODAY, "epoch": 3}
    m.update(kw)
    return m


# ── memo_state ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("memo", [None, "x", [], 5, ("date", TODAY)])
def test_absent_for_none_or_non_dict(memo):
    assert hc.memo_state(memo, TODAY, 3) == "absent"


def test_other_day_when_date_missing_or_different():
    assert hc.memo_state({"epoch": 3}, TODAY, 3) == "other_day"
    assert hc.memo_state(_memo(date="2026-12-03"), TODAY, 3) == "other_day"
    assert hc.memo_state(_memo(date=None), TODAY, 3) == "other_day"


def test_date_is_checked_before_epoch():
    # wrong day AND wrong epoch -> other_day, not book_changed
    assert hc.memo_state(_memo(date="2026-12-03", epoch=1), TODAY, 3) == "other_day"
    # no epoch, no date
    assert hc.memo_state({}, TODAY, 3) == "other_day"


def test_book_changed_when_epoch_missing_not_int_or_different():
    assert hc.memo_state({"date": TODAY}, TODAY, 3) == "book_changed"
    assert hc.memo_state(_memo(epoch=None), TODAY, 3) == "book_changed"
    assert hc.memo_state(_memo(epoch="3"), TODAY, 3) == "book_changed"
    assert hc.memo_state(_memo(epoch=3.0), TODAY, 3) == "book_changed"
    assert hc.memo_state(_memo(epoch=2), TODAY, 3) == "book_changed"
    assert hc.memo_state(_memo(epoch=4), TODAY, 3) == "book_changed"


def test_bool_epoch_is_not_an_int():
    # True == 1 in Python: a bool epoch must never match epoch 1 (or 0)
    assert hc.memo_state(_memo(epoch=True), TODAY, 1) == "book_changed"
    assert hc.memo_state(_memo(epoch=False), TODAY, 0) == "book_changed"


def test_current_only_for_same_day_and_same_epoch():
    assert hc.memo_state(_memo(), TODAY, 3) == "current"
    assert hc.memo_state(_memo(epoch=0), TODAY, 0) == "current"


def test_extra_memo_keys_do_not_matter():
    assert hc.memo_state(_memo(bundle={"x": 1}, built_at="09:40"), TODAY, 3) == "current"


# ── summary_act_mode ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("state,mode", [
    ("current", "normal"),
    ("book_changed", "pre_trade"),
    ("absent", "needs_home"),
    ("other_day", "needs_home"),
])
def test_summary_act_mode_mapping(state, mode):
    assert hc.summary_act_mode(state) == mode


@pytest.mark.parametrize("state", ["book_changed", "absent", "other_day", "", None, "junk"])
def test_summary_act_mode_is_never_normal_unless_current(state):
    assert hc.summary_act_mode(state) != "normal"


def test_unknown_state_fails_closed_to_needs_home():
    assert hc.summary_act_mode("junk") == "needs_home"
    assert hc.summary_act_mode(None) == "needs_home"


# ── pre_trade_line ───────────────────────────────────────────────────────────
def test_pre_trade_line_afternoon():
    assert hc.pre_trade_line("14:05") == (
        "Checked before your holdings last changed (🏠 Home's Brief from 2:05 PM) — "
        "open 🏠 Home to re-check against your current holdings.")


def test_pre_trade_line_morning_zero_padded():
    assert "from 9:05 AM)" in hc.pre_trade_line("09:05")


def test_pre_trade_line_noon_and_midnight_edges():
    assert "from 12:00 PM)" in hc.pre_trade_line("12:00")
    assert "from 12:30 AM)" in hc.pre_trade_line("00:30")


_BARE = ("Checked before your holdings last changed — "
         "open 🏠 Home to re-check against your current holdings.")


@pytest.mark.parametrize("bad", [None, "junk", "", "25:00", "14:61", 1405, "14", "14:05:09x"])
def test_pre_trade_line_without_a_readable_time(bad):
    assert hc.pre_trade_line(bad) == _BARE


@pytest.mark.parametrize("built_at", ["14:05", "09:05", None, "junk"])
def test_pre_trade_line_is_plain_text(built_at):
    t = hc.pre_trade_line(built_at)
    assert "$" not in t and "<" not in t and ">" not in t and "**" not in t


# ── thesis_write_allowed ─────────────────────────────────────────────────────
@pytest.mark.parametrize("state", ["current", "book_changed", "other_day", "absent", None, "junk"])
@pytest.mark.parametrize("fresh", [True, False])
def test_thesis_write_truth_table(state, fresh):
    assert hc.thesis_write_allowed(state, fresh) is (state == "current" and fresh is True)


def test_thesis_write_needs_a_real_true():
    assert hc.thesis_write_allowed("current", 1) is False
    assert hc.thesis_write_allowed("current", "yes") is False
    assert hc.thesis_write_allowed("current", None) is False


# ── signals_step_down ────────────────────────────────────────────────────────
def _head(kind, text="All clear", note="a note"):
    return {"kind": kind, "text": text, "note": note}


def test_clear_steps_down_to_unchecked_when_the_book_changed():
    got = hc.signals_step_down(_head("clear"), "book_changed")
    assert got["kind"] == "unchecked"
    assert got["text"] == ("Nothing flagged — but 🏠 Home's Brief was built before your "
                           "holdings last changed. Open 🏠 Home to re-check.")
    assert got["note"] == "a note"


@pytest.mark.parametrize("state", ["other_day", "absent"])
def test_clear_steps_down_when_the_brief_is_not_from_today(state):
    got = hc.signals_step_down(_head("clear"), state)
    assert got["kind"] == "unchecked"
    assert "isn't built for today" in got["text"]
    assert got["text"].startswith("Nothing flagged — but 🏠 Home's Brief")
    assert got["text"].endswith("Open 🏠 Home to re-check.")
    assert got["note"] == "a note"


def test_step_down_carries_every_key_the_renderer_reads():
    got = hc.signals_step_down(_head("clear"), "book_changed")
    assert {"kind", "text", "note"} <= set(got)


def test_step_down_returns_a_copy_and_leaves_the_input_alone():
    head = _head("clear")
    got = hc.signals_step_down(head, "book_changed")
    assert got is not head
    assert head == _head("clear")


def test_step_down_keeps_extra_keys():
    head = dict(_head("clear"), extra=7)
    assert hc.signals_step_down(head, "book_changed")["extra"] == 7


def test_clear_with_a_current_memo_is_unchanged():
    head = _head("clear")
    assert hc.signals_step_down(head, "current") == head


@pytest.mark.parametrize("kind", ["act", "attention", "unchecked", "act_elsewhere", "offline"])
@pytest.mark.parametrize("state", ["book_changed", "other_day", "absent", "current"])
def test_other_kinds_are_unchanged_in_every_state(kind, state):
    head = _head(kind)
    assert hc.signals_step_down(head, state) == head


def test_non_dict_head_passes_through():
    assert hc.signals_step_down(None, "book_changed") is None


# ── signals_no_alerts_step_down (Opus C4 review B1) ───────────────────────────
_OK = {"tone": "success", "text": "✅ No active alerts — portfolio is within normal parameters."}


def test_green_no_alerts_line_steps_down_when_the_book_changed():
    got = hc.signals_no_alerts_step_down(dict(_OK), "book_changed")
    assert got["tone"] == "info"
    assert got["text"] == ("No active alerts in 🏠 Home's last check, which predates your "
                           "latest holdings change. Open 🏠 Home to re-check.")


@pytest.mark.parametrize("state", ["other_day", "absent"])
def test_green_no_alerts_line_steps_down_when_not_from_today(state):
    got = hc.signals_no_alerts_step_down(dict(_OK), state)
    assert got["tone"] == "info" and "isn't built for today" in got["text"]


def test_no_alerts_line_unchanged_when_current_or_not_green():
    assert hc.signals_no_alerts_step_down(dict(_OK), "current") == _OK
    neutral = {"tone": "info", "text": "x"}
    assert hc.signals_no_alerts_step_down(neutral, "book_changed") is neutral
    assert hc.signals_no_alerts_step_down(None, "book_changed") is None

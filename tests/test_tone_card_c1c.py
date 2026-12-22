"""Batch 1b C1c (docs/plans/batch-1b-golden-rule-legs.md "C1c: the Home tone headline states
the hold"): ToneLabelGrowthOnHeldDay + the Market tone tile's pass wording +
HeldHoldBoxOnBreach.

* ``tone_freshness.tone_card_view(..., day_state=)``: on a held / protect / offline Grow Today
  day the card's label states the hold instead of "Growth Mode" / "Hold Steady"; ``card_tone``
  carries the colour key, ``tone_key`` stays the raw tone.
* ``entry_eligibility.analysis_gate_tiles``: the Market tone pass text claims only what
  ``check_tone`` checks (the one-day S&P move).
* ``analysis_verdict_line.held_hold_box``: a held Hold under a breached stop states the exit,
  not a second Hold voice.
No network, no DB."""
import pathlib
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import analysis_verdict_line as avl
from stock_analyzer import entry_day_view
from stock_analyzer import entry_eligibility as ee
from stock_analyzer import tone_freshness as tf
from stock_analyzer.constants import MARKET_TONE_BEAR_PCT
from tests.test_analysis_entry_hold import _decide

pytestmark = pytest.mark.fast

ET = ZoneInfo("America/New_York")
ROOT = pathlib.Path(__file__).resolve().parent.parent
APP = (ROOT / "app.py").read_text(encoding="utf-8")
NOW = datetime(2026, 11, 25, 11, 0, tzinfo=ET)          # a Wednesday, mid-session

_GROWTH = "📈 Growth Mode — Markets Up"
_HOLD_STEADY = "📊 Hold Steady — Mixed Market"
_PROTECT = "🛡️ Protect Mode — Markets Down"
_HELD = "⏸ New Entries Held"
_OFFLINE = "⚪ No Buy Decision — Today's Brief Didn't Build"
_UNREAD = "⚠️ Market Move Not Read"

_STATES = ("offline", "held", "protect", "no_setups", "buying", "buying_partial",
           "buying_unsized", "unknown")


def _mc(tone="bull", pct=0.8, **kw):
    c = {"tone": tone, "sp500_pct": pct, "nasdaq_pct": 1.0, "leading_sectors": [],
         "tone_available": True}
    c.update(kw)
    return c


_CTX = {
    "bull": _mc("bull", 1.2),
    "flat": _mc("flat", 0.0),
    "bear": _mc("bear", -2.0),
    "unread": {"tone": "bull", "sp500_pct": 1.0, "tone_available": False},
}


@pytest.mark.parametrize("state", _STATES)
@pytest.mark.parametrize("ctx_name", list(_CTX))
def test_label_and_card_tone_per_state(ctx_name, state):
    ctx = _CTX[ctx_name]
    base = tf.tone_card_view(ctx, NOW)
    v = tf.tone_card_view(ctx, NOW, day_state={"state": state})
    # nothing but the label / card_tone ever moves
    for k in ("tone_key", "sp_line", "nq_line", "note", "date_text", "is_stale",
              "last_close_text"):
        assert v[k] == base[k], k
    if ctx_name == "unread":
        assert v["label"] == _UNREAD and v["card_tone"] == "unread"
    elif ctx_name == "bear":
        assert v["label"] == _PROTECT and v["card_tone"] == "bear"
    elif state in ("held", "protect"):
        assert v["label"] == _HELD and v["card_tone"] == "held"
    elif state == "offline":
        assert v["label"] == _OFFLINE and v["card_tone"] == "held"
    else:
        assert v["label"] == (_GROWTH if ctx_name == "bull" else _HOLD_STEADY)
        assert v["card_tone"] == v["tone_key"] == ctx_name


def test_the_owners_1221_screenshot_reads_held_not_growth_mode():
    now = datetime(2026, 12, 21, 8, 0, tzinfo=ET)           # Mon pre-open
    ctx = _mc("bull", 1.46)
    v = tf.tone_card_view(ctx, now, day_state={
        "state": "held", "hold_kind": "pre_open", "also_trend": True})
    assert v["label"] == _HELD
    assert v["card_tone"] == "held"
    assert "Growth Mode" not in v["label"]
    assert v["tone_key"] == "bull"                          # the raw tone is unchanged
    assert v["sp_line"] == "S&P 500 +1.46%"


@pytest.mark.parametrize("ds", [None, "x", 5, [], ("held",)])
def test_no_or_non_dict_day_state_is_todays_behaviour(ds):
    v = tf.tone_card_view(_CTX["bull"], NOW, day_state=ds)
    assert v["label"] == _GROWTH and v["card_tone"] == "bull"
    v = tf.tone_card_view(_CTX["flat"], NOW, day_state=ds)
    assert v["label"] == _HOLD_STEADY and v["card_tone"] == "flat"


def test_omitting_day_state_is_the_same_as_none():
    assert tf.tone_card_view(_CTX["bull"], NOW) == tf.tone_card_view(
        _CTX["bull"], NOW, day_state=None)


@pytest.mark.parametrize("ds", [{}, {"state": None}, {"state": 3}, {"state": ["held"]},
                                {"state": "weird"}])
def test_malformed_day_state_keeps_the_old_label_and_never_raises(ds):
    v = tf.tone_card_view(_CTX["bull"], NOW, day_state=ds)
    assert v["label"] == _GROWTH and v["card_tone"] == "bull"


# ═════════════════════ the Market tone tile's pass wording ═════════════════════
def test_market_tone_pass_text_claims_only_the_one_day_move():
    tiles = {t["label"]: t for t in ee.analysis_gate_tiles(_decide())}
    tile = tiles["Market tone"]
    assert tile["state"] is True
    assert tile["detail"] == f"S&P 500 not down {abs(MARKET_TONE_BEAR_PCT):g}% or more"
    assert "risk-off" not in tile["detail"]
    assert "Not a down day" not in tile["detail"]


# ═════════════════════ held_hold_box ═══════════════════════════════════════════
@pytest.mark.parametrize("breached", [False, None, 0, "yes", 1])
def test_held_hold_box_is_none_unless_breached_is_true(breached):
    assert avl.held_hold_box(breached, "Exit now.") is None


def test_held_hold_box_relays_the_breach_caption():
    cap = "⛔ Exit: your held stop at \\$95.00 is breached."
    assert avl.held_hold_box(True, cap) == cap


@pytest.mark.parametrize("cap", [None, "", 5, ["x"]])
def test_held_hold_box_falls_back_to_the_default(cap):
    assert avl.held_hold_box(True, cap) == avl.BREACHED_DEFAULT


@pytest.mark.parametrize("cap", ["📉 Your stop at \\$95.00 is not breached.", "Exit now.",
                                 " ⛔ leading space", "x⛔"])
def test_held_hold_box_uses_only_a_breach_caption(cap):
    # N2: a caption that isn't the breach line (the page's pd.isna gap test can disagree with
    # the caption's own) gives the default, never a non-breach line where the Hold box was.
    assert avl.held_hold_box(True, cap) == avl.BREACHED_DEFAULT


# ═════════════════════ the real producer, end to end (review B1) ═══════════════
def test_a_crashed_brief_reads_offline_only_when_the_app_passes_none():
    # The crashed-Brief stub's grow_today is {} (a dict): day_state calls that "no_setups", so
    # the app passes None for an offline Brief; None is the real producer's "offline".
    assert entry_day_view.day_state({}, tone="bull")["state"] == "no_setups"
    ds = entry_day_view.day_state(None, tone="bull")
    assert ds["state"] == "offline"
    v = tf.tone_card_view(_CTX["bull"], NOW, day_state=ds)
    assert v["label"] == _OFFLINE and v["card_tone"] == "held"
    stub = tf.tone_card_view(_CTX["bull"], NOW,
                             day_state=entry_day_view.day_state({}, tone="bull"))
    assert stub["label"] == _GROWTH            # why the app must pass None


def test_a_real_pre_open_entry_hold_reads_new_entries_held():
    now = datetime(2026, 12, 21, 8, 0, tzinfo=ET)           # Mon pre-open
    ctx = _mc("bull", 1.46, tone_read_at=now)
    hold = tf.grow_entry_hold(ctx, now.date(), now)         # the producer the app uses
    assert hold is not None and hold["check"] == tf.CHECK_NOT_TODAY
    ds = entry_day_view.day_state({"entry_hold": hold, "new_picks": [], "add_positions": []},
                                  tone="bull")
    assert ds["state"] == "held" and ds["hold_kind"] == "pre_open"
    v = tf.tone_card_view(ctx, now, day_state=ds)
    assert v["label"] == _HELD and v["card_tone"] == "held"
    assert "Growth Mode" not in v["label"]


# ═════════════════════ source pins on app.py ═══════════════════════════════════
def test_home_passes_the_day_state_and_colours_read_card_tone():
    assert ("tone_freshness.tone_card_view(_market_context, _db_now_et, day_state=_grow_day)"
            in " ".join(APP.split()))
    i = APP.index("tone_freshness.tone_card_view(_market_context, _db_now_et,")
    seg = " ".join(APP[i:i + 1200].split())     # app.py aligns its assignments with spaces
    assert '_card_tone = _tone_view.get("card_tone", _tone_view["tone_key"])' in seg
    assert '_tone_color = ("#14532d" if _card_tone == "bull"' in seg
    assert '"#451a03" if _card_tone in ("unread", "held")' in seg
    assert '"#f59e0b" if _card_tone in ("unread", "held")' in seg


def test_the_hold_branch_states_the_exit_when_breached():
    i = APP.index("_hold_breached = bool(_hold_stop) and buy_decision.stop_breached(")
    j = APP.index("analysis_verdict_line.held_hold_box(", i)
    k = APP.index("buy_decision.hold_add_box(", j)
    assert i < j < k
    assert "stop_breached=_hold_breached" in APP[k:k + 600]
    seg = APP[i:k]
    assert "_held_stop_view.held_exit_stop_caption(_sa_holding, price, _now_et())" in seg
    assert "st.caption(_hold_exit)" in seg


def test_home_passes_none_to_day_state_for_an_offline_brief():
    i = APP.index("_grow_day = entry_day_view.day_state(")
    seg = " ".join(APP[i:i + 400].split())
    assert "None if is_offline_brief(_daily_brief) else _db_grow" in seg

"""R2-A A2: `act_window.act_by_phrase` -- when the Brief's "act before close" is true.
Time-context matrix: weekend, NYSE holidays, early close, DST change, after hours, pre-open."""
from datetime import datetime, timezone

import pytest

from datetime import date

from stock_analyzer import act_window
import stock_analyzer.daily_briefing as db_mod
from stock_analyzer import market_time
from stock_analyzer.constants import LARGE_POSITION_WEIGHT_PCT, WEAK_CONVICTION_SCORE
from tests.conftest import find_item, make_port_df
from stock_analyzer.market_time import ET

pytestmark = pytest.mark.fast


def _et(y, m, d, h, mi=0):
    return ET.localize(datetime(y, m, d, h, mi))


@pytest.mark.parametrize("now,expected", [
    (_et(2026, 12, 2, 9, 30), "before close"),          # the open itself
    (_et(2026, 12, 2, 12, 0), "before close"),
    (_et(2026, 12, 2, 15, 59), "before close"),
    (_et(2026, 12, 2, 16, 0), "at tomorrow's open"),     # the close itself: no longer open
    (_et(2026, 12, 2, 21, 0), "at tomorrow's open"),     # after hours Wed
    (_et(2026, 12, 2, 9, 29), "at today's open"),        # before the open, a trading day
    (_et(2026, 12, 2, 4, 0), "at today's open"),
    (_et(2026, 12, 4, 17, 0), "at Monday's open"),       # Friday after the close
    (_et(2026, 11, 28, 11, 0), "at Monday's open"),      # Saturday (seen live)
    (_et(2026, 11, 29, 11, 0), "at tomorrow's open"),     # Sunday: Monday is the next calendar day
    (_et(2026, 11, 26, 11, 0), "at tomorrow's open"),     # Thanksgiving: next session Fri 11-27
    (_et(2026, 11, 25, 17, 0), "at Friday's open"),      # Wed before Thanksgiving, after close
    (_et(2026, 11, 27, 12, 59), "before close"),         # early-close day, before 13:00
    (_et(2026, 11, 27, 13, 0), "at Monday's open"),
    (_et(2026, 12, 24, 12, 59), "before close"),
    (_et(2026, 12, 24, 13, 0), "at Monday's open"),      # 12-25 holiday, weekend
    (_et(2026, 12, 24, 15, 0), "at Monday's open"),      # a normal-close assumption would say "before close"
    (_et(2026, 12, 25, 10, 0), "at Monday's open"),      # Christmas
    (_et(2027, 1, 1, 10, 0), "at Monday's open"),        # New Year's Day (Fri)
    (_et(2026, 12, 31, 17, 0), "at Monday's open"),      # Thu, 1-1 holiday then weekend
    (_et(2026, 11, 1, 11, 0), "at tomorrow's open"),     # Sunday of the fall DST change
    (_et(2027, 3, 14, 11, 0), "at tomorrow's open"),     # Sunday of the spring DST change
    (_et(2027, 3, 15, 12, 0), "before close"),           # Monday after the spring change
])
def test_act_by_phrase_matrix(now, expected):
    assert act_window.act_by_phrase(now) == expected


def test_a_utc_clock_is_read_in_et():
    # 02:00 UTC Thu 2026-12-03 is 21:00 ET Wed 12-02: after hours, not in-session.
    assert act_window.act_by_phrase(datetime(2026, 12, 3, 2, 0, tzinfo=timezone.utc)) == "at tomorrow's open"
    # 17:00 UTC Wed 2026-12-02 is 12:00 ET: in-session.
    assert act_window.act_by_phrase(datetime(2026, 12, 2, 17, 0, tzinfo=timezone.utc)) == "before close"


def test_an_unreadable_clock_keeps_the_legacy_wording_and_never_raises():
    assert act_window.act_by_phrase(None) == "before close"
    assert act_window.act_by_phrase(datetime(2026, 12, 2, 20, 0)) == "before close"   # naive


# -- wiring: the two Brief triggers read the clock through the helper --------------

_TODAY = date(2026, 11, 27)


def _sell_df():
    return make_port_df([{"ticker": "AAA", "signal": "Sell", "score": 28.0, "pnl_pct": -6.0,
                          "weight": 9.0}])


def _weak_large_df():
    return make_port_df([{
        "ticker": "AAA", "weight": LARGE_POSITION_WEIGHT_PCT + 2,
        "score": WEAK_CONVICTION_SCORE - 10, "price": 100.0, "shares": 1000,
    }])


@pytest.mark.parametrize("now,phrase", [
    (_et(2026, 11, 25, 11, 0), "before close"),
    (_et(2026, 11, 28, 11, 0), "at Monday's open"),
])
def test_sell_signal_trigger_names_when_you_can_act(monkeypatch, now, phrase):
    monkeypatch.setattr(market_time, "now_et", lambda: now)
    card = find_item(db_mod._act_today(_sell_df(), [], [], [], [], _TODAY), "AAA")
    # re-pinned (SellSignalEitherOr): the Sell is a sized trim and the trigger is the sell timing,
    # read from the build's clock (here the patched `market_time.now_et`)
    assert card["trigger"] == (f"Sell {phrase}. The rest stays under its held stop: a close below "
                               "it is a full exit at the next open.")


@pytest.mark.parametrize("now,phrase", [
    (_et(2026, 11, 25, 11, 0), "before close"),
    (_et(2026, 11, 28, 11, 0), "at Monday's open"),
])
def test_weak_large_trigger_names_when_you_can_act(monkeypatch, now, phrase):
    monkeypatch.setattr(market_time, "now_et", lambda: now)
    item = find_item(db_mod._review_list(_weak_large_df(), [], [], {}, _TODAY,
                                         portfolio_value=100_000.0), "AAA")
    assert item["trigger"] == f"Already flagged — act {phrase}, don't wait."


# -- A3: the redeploy headline's Protect Mode text names the session of the S&P move ----

def _protect(as_of):
    from stock_analyzer.entry_posture import new_entry_posture, redeploy_call
    from stock_analyzer.constants import MARKET_TONE_BEAR_PCT
    from stock_analyzer.entry_eligibility import resolve_tone_state
    from stock_analyzer.rr_readout import redeploy_headline
    from stock_analyzer.constants import COMPOSITE_BUY, RR_ENTRY_MIN
    tone = resolve_tone_state(None, False, None, MARKET_TONE_BEAR_PCT, True)
    post = new_entry_posture(tone)
    post["as_of"] = as_of
    hl = redeploy_headline([{"ticker": "XYZ", "sector": "Energy", "score": COMPOSITE_BUY + 5,
                             "rr": RR_ENTRY_MIN + 1.0, "passes": True}])
    return redeploy_call(hl, post)["text"]


@pytest.mark.parametrize("as_of,phrase", [
    (_et(2026, 11, 28, 11, 0), "in the last session (Fri Nov 27)"),   # Saturday
    (_et(2026, 11, 26, 11, 0), "in the last session (Wed Nov 25)"),   # Thanksgiving
    (_et(2027, 1, 1, 11, 0), "in the last session (Thu Dec 31)"),     # New Year's Day
])
def test_protect_text_names_the_earlier_session(as_of, phrase):
    txt = _protect(as_of)
    assert phrase in txt
    assert "deferred today" not in txt and "isn't an entry today" not in txt
    assert "Protect Mode" in txt


def test_protect_text_keeps_today_on_a_live_in_session_read():
    txt = _protect(_et(2026, 12, 2, 11, 0))
    assert "last session" not in txt
    assert "new entries are deferred today" in txt and "it isn't an entry today." in txt


def test_protect_text_unchanged_without_a_read_time():
    txt = _protect(None)
    assert "new entries are deferred today" in txt and "last session" not in txt


def test_protect_text_pre_open_names_the_prior_session():
    txt = _protect(_et(2026, 12, 2, 8, 0))     # Wed 08:00: the move is Tue Dec 1's
    assert "in the last session (Tue Dec 1)" in txt

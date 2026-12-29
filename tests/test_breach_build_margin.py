"""BreachBuildMarginSplit (S2a): the Act Today stop-breach card is built when the last COMPLETED
close broke the stop even though the live gap is above zero but inside the recovery margin.

Before: the build needed `Gap to Stop (%) <= 0` (on the live price) while `act_today_view` keeps a
breach active until the gap passes `STOP_RECOVERY_MARGIN_PCT`, so a name whose last close was at or
below the stop and whose live price sat 0 < gap <= 0.5 above it had the 09:45 email saying sell and
Act Today showing nothing.

Clocks are pinned (a suite run at another time of day must read the same).  Mon 2026-12-07 is a
trading day; its previous trading day is Fri 12-04.  The margin is read from constants, never
hardcoded here."""
from datetime import date, datetime

import pandas as pd
import pytest

from stock_analyzer import daily_briefing as db_brief
from stock_analyzer import stop_breach_text as sbtx
from stock_analyzer import stop_breach_timing as sbtm
from stock_analyzer.act_today_view import act_today_view
from stock_analyzer.constants import STOP_RECOVERY_MARGIN_PCT as MARGIN
from stock_analyzer.market_time import ET
from tests.conftest import find_item, make_port_df

pytestmark = pytest.mark.fast


def _at(y, m, d, hh, mm=0):
    return ET.localize(datetime(y, m, d, hh, mm))


MON_PRE = _at(2026, 12, 7, 8)
MON_10 = _at(2026, 12, 7, 10)
MON_17 = _at(2026, 12, 7, 17)
SAT = _at(2026, 12, 5, 12)
XMAS = _at(2026, 12, 25, 12)             # NYSE holiday (Fri); previous trading day Thu 12-24
DST_SUN = _at(2027, 3, 14, 12)           # the spring-forward Sunday
DST_MON = _at(2027, 3, 15, 10)           # first session after it (previous trading day Fri 3-12)
TODAY = date(2026, 12, 7)

BELOW, ABOVE = 95.0, 105.0               # the last close vs a stop of 100.0
STOP = 100.0


def _row(gap, last_close, session="2026-12-04", **extra):
    price = STOP * (1 + gap / 100.0)
    df = make_port_df([{"ticker": "ZZZ", "gap_to_stop": gap, "shares": 2, "stop": STOP,
                        "price": price}])
    df["Stop Last Close"] = last_close
    df["Stop Last Session"] = session
    for k, v in extra.items():
        df[k] = v
    return df


def _cards(df, now):
    items = db_brief._act_today(df, [], [], [], [], TODAY, now_et=now)
    return [i for i in items if i["kind"] == "stop_breach" and i["ticker"] == "ZZZ"]


# ── the build at the margin ─────────────────────────────────────────────────
@pytest.mark.parametrize("gap", [-0.1, 0.0, 0.25, MARGIN])
def test_a_close_breach_builds_the_card_up_to_the_margin_inclusive(gap):
    cards = _cards(_row(gap, BELOW), MON_10)
    assert len(cards) == 1
    assert cards[0]["breach_timing"]["when"] == sbtm.SELL_NOW


def test_a_close_breach_just_outside_the_margin_builds_nothing():
    # the view would call a card at this gap "recovered"
    assert _cards(_row(MARGIN + 0.01, BELOW), MON_10) == []


@pytest.mark.parametrize("gap", [-0.1, 0.0])
def test_an_intraday_only_breach_keeps_its_card_at_or_below_zero(gap):
    cards = _cards(_row(gap, ABOVE), MON_10)
    assert len(cards) == 1 and cards[0]["breach_timing"]["when"] == sbtm.WATCH_CLOSE


@pytest.mark.parametrize("gap", [0.25, MARGIN])
def test_an_intraday_only_breach_inside_the_margin_builds_nothing(gap):
    assert _cards(_row(gap, ABOVE), MON_10) == []


def test_an_unreadable_last_close_builds_nothing_above_zero():
    assert sbtm.close_breached(_row(0.25, None).iloc[0], MON_10) is False
    assert _cards(_row(0.25, None), MON_10) == []
    # ... and at or below zero the card still builds, as before (CHECK_CLOSE in session)
    assert _cards(_row(-0.1, None), MON_10)[0]["breach_timing"]["when"] == sbtm.CHECK_CLOSE


def test_a_manual_stop_set_after_the_close_with_no_auto_stop_builds_nothing_above_zero():
    df = _row(0.25, BELOW, **{"Stop Type": "Manual", "Auto Stop": None,
                              "Manual Stop Set At": "2026-12-07T09:00:00-05:00"})
    assert sbtm.close_breached(df.iloc[0], MON_10) is False
    assert _cards(df, MON_10) == []


def test_a_manual_stop_set_before_the_close_judges_the_close_against_it():
    df = _row(0.25, BELOW, **{"Stop Type": "Manual", "Auto Stop": 90.0,
                              "Manual Stop Set At": "2026-12-03T14:00:00-05:00"})
    assert sbtm.close_breached(df.iloc[0], MON_10) is True
    assert len(_cards(df, MON_10)) == 1


def test_a_position_bought_today_has_no_close_breach():
    df = _row(0.25, BELOW, **{"Stop Since": "2026-12-07"})
    assert sbtm.close_breached(df.iloc[0], MON_10) is False
    assert _cards(df, MON_10) == []


# ── the time matrix at +0.25 with a close breach ────────────────────────────
def test_pre_open_says_todays_open():
    c = _cards(_row(0.25, BELOW), MON_PRE)[0]
    assert c["breach_timing"]["when"] == sbtm.TODAY_OPEN
    assert c["directive"] == "Sell all 2 shares at today's open — mechanical stop rule."
    assert c["action"] == "SELL — Stop Breached"
    assert c["trigger"] == "Already breached — this is the exit signal, not a watch."


def test_in_session_says_sell_now():
    c = _cards(_row(0.25, BELOW), MON_10)[0]
    assert c["breach_timing"]["when"] == sbtm.SELL_NOW
    assert c["directive"] == ("Sell all 2 shares now: the stop broke at Friday's close and "
                              "today's open has passed.")


def test_after_the_close_of_a_trading_day_the_row_cannot_show_todays_close_so_no_card():
    # as_of is today's ET date, so the row ends at the PREVIOUS session; the most recent completed
    # close is today's, which the live price stands for and which is above the stop at gap > 0.
    df = _row(0.25, BELOW)
    assert sbtm.close_breached(df.iloc[0], MON_17) is False
    assert _cards(df, MON_17) == []
    # at or below zero the card is unchanged: the next open, dated
    c = _cards(_row(-0.1, BELOW), MON_17)[0]
    assert c["breach_timing"]["when"] == sbtm.NEXT_OPEN
    assert c["directive"] == "Sell all 2 shares at the next open (Tue Dec 8) — mechanical stop rule."


def test_saturday_judges_fridays_close_and_names_the_next_open():
    c = _cards(_row(0.25, BELOW, session="2026-12-04"), SAT)[0]
    assert c["breach_timing"]["when"] == sbtm.NEXT_OPEN
    assert c["directive"] == "Sell all 2 shares at the next open (Mon Dec 7) — mechanical stop rule."


def test_a_holiday_judges_the_previous_trading_days_close():
    c = _cards(_row(0.25, BELOW, session="2026-12-24"), XMAS)[0]
    assert c["breach_timing"]["when"] == sbtm.NEXT_OPEN
    assert "(Mon Dec 28)" in c["directive"]


def test_a_holiday_with_a_stale_row():
    # the row ends two sessions back. A close at or below the stop is still a close breach
    # (`breach_cause` reads g <= 0 before the staleness check); a close above it can't be confirmed
    # as the last close (UNKNOWN), so no card.
    assert len(_cards(_row(0.25, BELOW, session="2026-12-23"), XMAS)) == 1
    assert _cards(_row(0.25, ABOVE, session="2026-12-23"), XMAS) == []


def test_dst_sunday_and_the_first_session_after_it():
    sun = _cards(_row(0.25, BELOW, session="2027-03-12"), DST_SUN)[0]
    assert sun["breach_timing"]["when"] == sbtm.NEXT_OPEN and "(Mon Mar 15)" in sun["directive"]
    mon = _cards(_row(0.25, BELOW, session="2027-03-12"), DST_MON)[0]
    assert mon["breach_timing"]["when"] == sbtm.SELL_NOW


def test_a_naive_or_missing_clock_is_never_a_close_breach_and_never_raises():
    r = _row(0.25, BELOW).iloc[0]
    for bad in (None, "x", 5, datetime(2026, 12, 7, 10)):
        assert sbtm.close_breached(r, bad) is False
        assert sbtm.margin_close_breach(0.25, r, bad) is False
    assert sbtm.close_breached(None, MON_10) is False


def test_margin_close_breach_bounds():
    r = _row(0.25, BELOW).iloc[0]
    assert sbtm.margin_close_breach(0.25, r, MON_10) is True
    assert sbtm.margin_close_breach(MARGIN, r, MON_10) is True
    assert sbtm.margin_close_breach(MARGIN + 0.01, r, MON_10) is False
    assert sbtm.margin_close_breach(0.0, r, MON_10) is False     # gap <= 0 is the caller's own test
    assert sbtm.margin_close_breach(-1.0, r, MON_10) is False
    assert sbtm.margin_close_breach(None, r, MON_10) is False
    assert sbtm.margin_close_breach(float("nan"), r, MON_10) is False


# ── the why text ────────────────────────────────────────────────────────────
def test_why_new_branch_exact():
    t = sbtx.breach_why(100.30, 100.00, "", 0.3, close_breach=True)
    assert t == ("Price $100.30 is just above the stop $100.00 (gap +0.3%), within the "
                 f"{MARGIN:g}% recovery margin, and the last close the app has was at or below "
                 "it, so the breach stands.")


def test_why_other_branches_are_unchanged():
    assert sbtx.breach_why(100.0, 100.0, "", 0.0) == (
        "Price $100.00 is at or just above the stop $100.00 (gap +0.0%): a gap that rounds to 0 "
        "counts as a breach.")
    # a True flag does not touch a price below the stop
    assert sbtx.breach_why(99.0, 100.0, "", -1.0, close_breach=True) == (
        "Price $99.00 is below the stop $100.00 (gap -1.0%).")
    assert sbtx.breach_why(99.0, 100.0, "", -1.0) == (
        "Price $99.00 is below the stop $100.00 (gap -1.0%).")


def test_the_built_card_uses_the_new_why_only_for_a_margin_breach():
    margin = _cards(_row(0.3, BELOW), MON_10)[0]
    assert "within the" in margin["why"] and "so the breach stands" in margin["why"]
    zero = _cards(_row(0.0, BELOW), MON_10)[0]
    assert "a gap that rounds to 0" in zero["why"]
    below = _cards(_row(-1.0, BELOW), MON_10)[0]
    assert "is below the stop" in below["why"]


# ── one name, one call: the approaching-stop item ───────────────────────────
def _review_items(df, act, now):
    items = db_brief._review_list(df, [], [], None, TODAY, portfolio_value=10000.0,
                                  act_today=act, now_et=now)
    return [i for i in items if str(i.get("ticker", "")).upper() == "ZZZ"]


def test_a_margin_breach_has_one_card_and_no_approaching_stop_item():
    df = _row(0.25, BELOW)
    act = db_brief._act_today(df, [], [], [], [], TODAY, now_et=MON_10)
    assert len(_cards(df, MON_10)) == 1
    assert [i for i in _review_items(df, act, MON_10) if i.get("icon") == "📍"] == []


def test_the_approaching_stop_item_still_builds_for_a_name_with_no_breach_card():
    # intraday-only at +0.25: no breach card, so the name keeps its (unchanged) approaching item
    df = _row(0.25, ABOVE)
    act = db_brief._act_today(df, [], [], [], [], TODAY, now_et=MON_10)
    assert find_item([i for i in act if i["kind"] == "stop_breach"], "ZZZ") is None
    assert [i for i in _review_items(df, act, MON_10) if i.get("icon") == "📍"]


# ── end to end through the view ─────────────────────────────────────────────
def _brief(items):
    return {"act_today": items, "review_list": [], "awareness": []}


def test_the_built_card_at_plus_025_is_active_in_the_view_not_resolved():
    df = _row(0.25, BELOW)
    act = db_brief._act_today(df, [], [], [], [], TODAY, now_et=MON_10)
    v = act_today_view(_brief(act), False, df, {}, MARGIN, now=MON_10)
    assert v["state"] == "act" and v["n_active"] == 1
    assert [i["ticker"] for i in v["active"]] == ["ZZZ"] and v["resolved"] == []
    assert v["active"][0]["_breach_state"] == "active"


def test_outside_the_margin_the_build_makes_nothing_and_the_view_is_clear():
    df = _row(MARGIN + 0.01, BELOW)
    act = db_brief._act_today(df, [], [], [], [], TODAY, now_et=MON_10)
    assert [i for i in act if i["kind"] == "stop_breach"] == []
    v = act_today_view(_brief(act), False, df, {}, MARGIN, now=MON_10)
    assert v["resolved"] == [] and v["n_active"] == 0


# ── goldens: rows outside the new band are byte-identical ───────────────────
@pytest.mark.parametrize("gap", [-2.0, -0.1, 0.0, MARGIN + 0.01, 3.0, None])
@pytest.mark.parametrize("last_close", [BELOW, ABOVE, None])
def test_rows_at_or_below_zero_or_outside_the_margin_build_as_before(gap, last_close):
    df = _row(gap if gap is not None else 1.0, last_close)
    if gap is None:
        df["Gap to Stop (%)"] = None
    cards = _cards(df, MON_10)
    if gap is not None and gap <= 0:
        assert len(cards) == 1
    else:
        assert cards == []


# ── the Home memo hit test (held_stop_wiring.brief_breached_set) ────────────
def _memo_df(gap, last_close=BELOW):
    df = _row(gap, last_close)
    return df


def test_a_price_falling_into_the_margin_is_a_new_breach_and_a_memo_miss():
    from stock_analyzer import held_stop_wiring as hw
    built = hw.brief_breached_set(_memo_df(MARGIN + 0.1), now_et=MON_10)   # +0.6: no card
    assert built == set()
    now = hw.brief_breached_set(_memo_df(0.25), now_et=MON_10)             # the price fell to +0.25
    assert now == {"ZZZ"}
    assert bool(now - built)                      # the memo's own `_breached_now - _breached_at_build`
    # a card that was built inside the margin is not "new" again at the same state
    assert not (now - hw.brief_breached_set(_memo_df(0.25), now_et=MON_10))


def test_without_a_clock_brief_breached_set_is_unchanged():
    from stock_analyzer import held_stop_wiring as hw
    assert hw.brief_breached_set(_memo_df(0.25)) == set()
    assert hw.brief_breached_set(_memo_df(0.25), now_et=None) == set()
    assert hw.brief_breached_set(_memo_df(-0.1)) == {"ZZZ"}
    assert hw.brief_breached_set(_memo_df(0.0), now_et=MON_10) == {"ZZZ"}


def test_the_memo_set_matches_the_cards_the_build_makes():
    from stock_analyzer import held_stop_wiring as hw
    for gap, lc, now in [(0.25, BELOW, MON_10), (0.25, ABOVE, MON_10), (MARGIN + 0.01, BELOW, MON_10),
                         (0.25, BELOW, MON_17), (0.25, BELOW, MON_PRE), (-0.1, ABOVE, MON_10)]:
        df = _memo_df(gap, lc)
        assert (hw.brief_breached_set(df, now_et=now) == {"ZZZ"}) == (len(_cards(df, now)) == 1), \
            (gap, lc, now)


# ── the prior_session basis with no applied carry ───────────────────────────
def test_a_prior_session_stop_with_no_carry_is_unknown_above_zero_so_no_card():
    # that stop is rebuilt every day as the prior close minus a multiple of ATR, so with the last
    # close above it the cause is UNKNOWN (never INTRADAY, never CLOSE): no card at +0.25
    df = _row(0.25, ABOVE, **{"Stop Basis": "prior_session", "Stop Carried": None})
    assert sbtm.breach_cause(
        stop=STOP, last_close=ABOVE, last_session="2026-12-04", expected_session=date(2026, 12, 4),
        stop_type="", auto_stop=None, manual_set_at=None, stop_since=None, today=TODAY,
        stop_basis="prior_session", carried=None)["cause"] == sbtm.UNKNOWN
    assert sbtm.close_breached(df.iloc[0], MON_10) is False
    assert _cards(df, MON_10) == []
    # a close at or below that stop is still a close breach, as before
    below = _row(0.25, BELOW, **{"Stop Basis": "prior_session", "Stop Carried": None})
    assert len(_cards(below, MON_10)) == 1


# ── the other surfaces read the same breach (held_stop_view / alerts / stale_withhold) ──────────
def _margin_row(last_close=BELOW):
    return _row(0.25, last_close)


def test_held_exit_stop_caption_reads_a_margin_close_breach_as_breached(monkeypatch):
    from stock_analyzer import held_stop_view as hv
    from stock_analyzer import market_time
    df = _margin_row()
    row = df.iloc[0].to_dict()
    px = float(row["Price"])
    cap = hv.held_exit_stop_caption(row, px, now_et=MON_10)
    assert cap.startswith("⛔") and "is breached" in cap and "Today's Brief says" in cap
    assert "if a session closes below it" not in cap
    # the same wording as a gap at or below zero (the existing breached branch)
    zero = hv.held_exit_stop_caption(_row(-0.1, BELOW).iloc[0].to_dict(), 99.9, now_et=MON_10)
    assert zero.startswith("⛔") and "is breached" in zero
    # an intraday-only name inside the margin is not breached
    ok = hv.held_exit_stop_caption(_margin_row(ABOVE).iloc[0].to_dict(), px, now_et=MON_10)
    assert ok.startswith("📉") and "if a session closes below it" in ok
    # after the close the row cannot show today's close: no margin breach, as before
    after = hv.held_exit_stop_caption(row, px, now_et=MON_17)
    assert after.startswith("📉")
    # None is the live clock (the function's existing meaning): pinned to MON_10 it reads breached
    monkeypatch.setattr(market_time, "now_et", lambda: MON_10)
    assert hv.held_exit_stop_caption(row, px).startswith("⛔")
    monkeypatch.setattr(market_time, "now_et", lambda: MON_17)
    assert hv.held_exit_stop_caption(row, px).startswith("📉")


def _stop_alerts(df, now):
    from stock_analyzer import portfolio as pf
    return [a for a in pf.alerts(df, None, now_et=now) if a["category"] == "stop"]


def test_alerts_counts_a_margin_close_breach_as_the_breached_alert(monkeypatch):
    from stock_analyzer import market_time
    out = _stop_alerts(_margin_row(), MON_10)
    assert len(out) == 1 and out[0].get("breached") is True and out[0]["level"] == "danger"
    assert "within" not in out[0]["msg"] and "breached" in out[0]["msg"]
    assert out[0]["timing"]["when"] == sbtm.SELL_NOW
    # an intraday-only name inside the margin keeps the approaching (danger, not breached) alert
    near = _stop_alerts(_margin_row(ABOVE), MON_10)
    assert len(near) == 1 and not near[0].get("breached") and "within" in near[0]["msg"]
    # after the close: unchanged (not a breach)
    assert not _stop_alerts(_margin_row(), MON_17)[0].get("breached")
    # a gap at or below zero is breached as before; outside the margin is not
    assert _stop_alerts(_row(-0.1, ABOVE), MON_10)[0].get("breached") is True
    assert not _stop_alerts(_row(MARGIN + 0.01, BELOW), MON_10)[0].get("breached")
    # now_et=None is the live clock (existing meaning)
    from stock_analyzer import portfolio as pf
    monkeypatch.setattr(market_time, "now_et", lambda: MON_10)
    live = [a for a in pf.alerts(_margin_row(), None) if a["category"] == "stop"]
    assert live[0].get("breached") is True


@pytest.mark.parametrize("gap,lc,now", [(0.25, BELOW, MON_10), (0.25, ABOVE, MON_10),
                                       (MARGIN + 0.01, BELOW, MON_10), (0.25, BELOW, MON_17),
                                       (-0.1, ABOVE, MON_10), (0.0, BELOW, MON_PRE)])
def test_alerts_breached_matches_the_brief_breached_set_with_one_clock(gap, lc, now):
    from stock_analyzer import held_stop_wiring as hw
    df = _row(gap, lc)
    marked = {a["ticker"] for a in _stop_alerts(df, now) if a.get("breached")}
    assert marked == hw.brief_breached_set(df, now_et=now)
    assert (marked == {"ZZZ"}) == (len(_cards(df, now)) == 1)


def _sw_inputs(now):
    from stock_analyzer import stale_withhold as sw
    from stock_analyzer import trim_sizing
    df = _margin_row()
    row = df.iloc[0].to_dict()
    bt = sbtm.decide_for_row(row, MON_10)
    card = {"kind": "stop_breach", "ticker": "ZZZ", "shares": 2.0, "breach_timing": bt,
            "directive": sbtm.directive(bt, trim_sizing.fmt_shares(2.0)), "priority": "critical"}
    brief = {"act_today": [card], "review_list": [], "grow_today": {}}
    book = {"state": sw.CHANGED, "touched": frozenset({"ZZZ"}), "sold": frozenset(),
            "built_at": "10:05"}
    return sw, brief, book, {"ZZZ": row}


def test_stale_withhold_keeps_a_margin_close_breach_card_with_a_clock():
    sw, brief, book, rows = _sw_inputs(MON_10)
    out, withheld = sw.filtered_brief(brief, book, frame_rows=rows, frame_current=True,
                                      now_et=MON_10)
    assert withheld == [] and [i["ticker"] for i in out["act_today"]] == ["ZZZ"]
    # an intraday-only margin row is no longer a breach: withheld
    sw2, brief2, book2, _ = _sw_inputs(MON_10)
    rows2 = {"ZZZ": _margin_row(ABOVE).iloc[0].to_dict()}
    out2, withheld2 = sw2.filtered_brief(brief2, book2, frame_rows=rows2, frame_current=True,
                                         now_et=MON_10)
    assert out2["act_today"] == [] and len(withheld2) == 1


def test_stale_withhold_without_a_clock_keeps_todays_rule():
    sw, brief, book, rows = _sw_inputs(None)
    out, withheld = sw.filtered_brief(brief, book, frame_rows=rows, frame_current=True)
    assert out["act_today"] == [] and len(withheld) == 1       # gap > 0 withheld, as before
    out, withheld = sw.filtered_brief(brief, book, frame_rows=rows, frame_current=True,
                                      now_et=None)
    assert out["act_today"] == [] and len(withheld) == 1
    # a gap at or below zero still stands with no clock
    sw3, brief3, book3, _ = _sw_inputs(None)
    rows3 = {"ZZZ": _row(-0.1, BELOW).iloc[0].to_dict()}
    out3, w3 = sw3.filtered_brief(brief3, book3, frame_rows=rows3, frame_current=True)
    assert w3 == [] and len(out3["act_today"]) == 1

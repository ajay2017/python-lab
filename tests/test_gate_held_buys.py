"""Tests for stock_analyzer/gate_held_buys.py (TrendHeldBuys C1).

Covers: the gate classification anti-rot guard, the ledger contracts (None /
{} / partial), the counterfactual and composite filters, the date window edges,
the Watchlist held-name rule, ETFs via G-37g, and several buys of one name.
"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import pytest

from stock_analyzer import gate_held_buys as ghb
from stock_analyzer.constants import COMPOSITE_BUY, SELF_TRACK_MATCH_LOOKBACK_DAYS
from stock_analyzer.gate_registry import GATE_IDS

pytestmark = pytest.mark.fast

LB = SELF_TRACK_MATCH_LOOKBACK_DAYS


def _row(ticker="CPA", gate="G-37g", lane="new_pick", rec_date="2026-12-17",
         cf=True, comp=None, source="app"):
    return {"ticker": ticker, "gate_id": gate, "lane": lane, "rec_date": rec_date,
            "counterfactual": cf, "composite_score": comp, "source": source}


def _trades(*rows):
    return pd.DataFrame(
        [{"ticker": t, "action": a, "shares": s, "traded_at": at} for t, a, s, at in rows],
        columns=["ticker", "action", "shares", "traded_at"],
    )


def _holds(rows, ticker, trade_day, trades=None):
    prepared = ghb.prepare_holds(rows)
    return ghb.holds_for(prepared, ticker, trade_day,
                         trade_day - timedelta(days=LB), trades)


# ── classification anti-rot ─────────────────────────────────────────────────

def test_every_gate_id_is_in_exactly_one_set():
    sets = [ghb.HELD_CALL_IDS, ghb.SELL_SIDE_CONFLICT_GATES, ghb.NO_TICKER_GATES,
            ghb.OWNER_CAUSED_GATES, ghb.SHADOW_GATES]
    for gid in GATE_IDS:
        assert sum(gid in s for s in sets) == 1, f"{gid} must be in exactly one set"


def test_no_classified_id_is_unregistered():
    for s in (ghb.HELD_CALL_IDS, ghb.SELL_SIDE_CONFLICT_GATES, ghb.NO_TICKER_GATES,
              ghb.OWNER_CAUSED_GATES, ghb.SHADOW_GATES):
        assert s <= set(GATE_IDS)


def test_held_call_lists_match_the_plan():
    # G-39 / G-39g: ClusterWeightUncapped C2a (the correlated-group cap)
    # G-40: B3 / entry timing C1 (the price-stretch hold on the Watchlist)
    # G-42: D1 C2 (the own-chart EXIT hold on the Watchlist); G-42g: D1 C3 (the same hold on Grow Today)
    assert ghb.HELD_CALL_GATES["downgrade"] == {
        "G-37", "G-28", "G-29", "G-05", "G-06", "G-13", "G-39", "G-40", "G-42"}
    assert ghb.HELD_CALL_GATES["new_pick"] == {"G-37g", "G-07", "G-16", "G-30", "G-06g", "G-39g",
                                               "G-42g"}
    assert ghb.HELD_CALL_GATES["add_winner"] == {
        "G-37g", "G-25", "G-26", "G-30", "G-06g", "G-31", "G-04", "G-16", "G-39g"}
    assert ghb.SELL_SIDE_CONFLICT_GATES == {"G-01", "G-02", "G-09", "G-18", "G-20"}
    assert ghb.NO_TICKER_GATES == {"G-23"}
    assert ghb.OWNER_CAUSED_GATES == {"G-24"}


def test_every_held_call_gate_has_a_phrase_and_every_lane_a_surface():
    assert set(ghb.GATE_PHRASES) == set(ghb.HELD_CALL_IDS)
    assert set(ghb.LANE_SURFACES) == set(ghb.HELD_CALL_GATES)
    assert ghb.lane_surface("new_pick") == "Grow Today"
    assert ghb.lane_surface("add_winner") == "Grow Today"
    assert ghb.lane_surface("downgrade") == "Watchlist"
    assert ghb.gate_phrase("G-37g") == "the S&P 500 trend hold"
    assert ghb.gate_phrase("G-37") == "the S&P 500 trend hold"
    assert ghb.gate_phrase("G-01") is None
    assert ghb.gate_phrase(None) is None


@pytest.mark.parametrize("gid", sorted(ghb.SELL_SIDE_CONFLICT_GATES | ghb.NO_TICKER_GATES
                                       | ghb.OWNER_CAUSED_GATES))
def test_sell_side_no_ticker_and_owner_caused_gates_never_tag(gid):
    for lane in ("new_pick", "add_winner", "downgrade", "add_suppressed", "tone"):
        assert ghb.prepare_holds([_row(gate=gid, lane=lane)]) == {}


def test_gate_in_the_wrong_lane_does_not_count():
    # G-37 is a Watchlist gate; G-37g a Grow Today one.
    assert ghb.prepare_holds([_row(gate="G-37", lane="new_pick")]) == {}
    assert ghb.prepare_holds([_row(gate="G-37g", lane="downgrade")]) == {}
    assert ghb.prepare_holds([_row(gate="G-24", lane="new_pick")]) == {}


# ── ledger contracts ────────────────────────────────────────────────────────

def test_none_ledger_is_not_checked():
    assert ghb.prepare_holds(None) is None
    assert ghb.holds_for(None, "CPA", date(2026, 12, 17), date(2026, 12, 14)) is None
    assert ghb.coverage_start(None) is None
    assert ghb.held_by_ids(None) is None


def test_empty_ledger_is_checked_and_clean():
    assert ghb.prepare_holds([]) == {}
    assert ghb.prepare_holds(pd.DataFrame()) == {}
    assert ghb.holds_for({}, "CPA", date(2026, 12, 17), date(2026, 12, 14)) == []
    assert ghb.coverage_start([]) is None


@pytest.mark.parametrize("missing", ["ticker", "gate_id", "rec_date", "lane", "counterfactual"])
def test_partial_frame_is_not_checked(missing):
    df = pd.DataFrame([_row()]).drop(columns=[missing])
    assert ghb.prepare_holds(df) is None
    rows = [_row()]
    del rows[0][missing]
    assert ghb.prepare_holds(rows) is None


@pytest.mark.parametrize("bad", ["not a ledger", b"x", {"a": 1}, 5, [1, 2]])
def test_unreadable_container_is_not_checked(bad):
    assert ghb.prepare_holds(bad) is None


def test_dataframe_ledger_matches_row_list():
    rows = [_row(), _row(ticker="META", gate="G-37", lane="downgrade", rec_date="2026-12-16")]
    assert ghb.prepare_holds(pd.DataFrame(rows)) == ghb.prepare_holds(rows)


def test_coverage_start_is_earliest_rec_date():
    rows = [_row(rec_date="2026-12-17"), _row(ticker="X", gate="G-01", rec_date="2026-08-27"),
            _row(rec_date=None)]
    assert ghb.coverage_start(rows) == date(2026, 8, 27)
    assert ghb.coverage_start([_row(rec_date=None)]) is None


# ── counterfactual truthiness ───────────────────────────────────────────────

@pytest.mark.parametrize("cf", [True, 1, "true", "True", "t", "1", "yes"])
def test_truthy_counterfactual_counts(cf):
    assert "CPA" in ghb.prepare_holds([_row(cf=cf)])


@pytest.mark.parametrize("cf", [False, 0, "false", "f", "0", "no", "", None, float("nan")])
def test_non_binding_counterfactual_does_not_count(cf):
    assert ghb.prepare_holds([_row(cf=cf)]) == {}


def test_ticker_is_normalised_and_blank_dropped():
    out = ghb.prepare_holds([_row(ticker=" cpa "), _row(ticker=""), _row(ticker=None)])
    assert list(out) == ["CPA"]


def test_unreadable_rec_date_row_is_skipped():
    assert ghb.prepare_holds([_row(rec_date="garbage"), _row(rec_date=None)]) == {}


# ── composite filter (G-07 / G-16 new-pick lane only) ───────────────────────

@pytest.mark.parametrize("gid", ["G-07", "G-16"])
def test_composite_boundary_on_new_pick_rows(gid):
    assert ghb.prepare_holds([_row(gate=gid, comp=COMPOSITE_BUY)]) != {}
    assert ghb.prepare_holds([_row(gate=gid, comp=COMPOSITE_BUY + 5)]) != {}
    assert ghb.prepare_holds([_row(gate=gid, comp=COMPOSITE_BUY - 0.01)]) == {}


@pytest.mark.parametrize("comp", [None, float("nan"), float("inf"), float("-inf"), "70", True])
def test_unreadable_composite_on_new_pick_g07_g16_is_out(comp):
    assert ghb.prepare_holds([_row(gate="G-07", comp=comp)]) == {}
    assert ghb.prepare_holds([_row(gate="G-16", comp=comp)]) == {}


def test_g16_add_lane_needs_no_composite():
    assert ghb.prepare_holds([_row(gate="G-16", lane="add_winner", comp=None)]) != {}
    assert ghb.prepare_holds([_row(gate="G-16", lane="add_winner", comp=10)]) != {}


@pytest.mark.parametrize("gid", ["G-37g", "G-30", "G-06g"])
def test_other_new_pick_gates_have_no_composite_filter(gid):
    assert ghb.prepare_holds([_row(gate=gid, comp=None)]) != {}


# ── window edges (SELF_TRACK_MATCH_LOOKBACK_DAYS = 3, calendar days) ────────

def test_friday_hold_monday_buy_is_in():
    rows = [_row(rec_date="2026-12-11")]          # Fri
    assert [h["rec_date"] for h in _holds(rows, "CPA", date(2026, 12, 14))] == [date(2026, 12, 11)]


def test_thursday_hold_monday_buy_is_out():
    rows = [_row(rec_date="2026-12-10")]          # Thu
    assert _holds(rows, "CPA", date(2026, 12, 14)) == []


def test_window_is_exactly_the_lookback():
    D = date(2026, 12, 16)
    assert _holds([_row(rec_date=(D - timedelta(days=LB)).isoformat())], "CPA", D) != []
    assert _holds([_row(rec_date=(D - timedelta(days=LB + 1)).isoformat())], "CPA", D) == []


def test_same_day_hold_is_in_and_later_hold_never_matches():
    D = date(2026, 12, 17)
    assert _holds([_row(rec_date="2026-12-17")], "CPA", D) != []
    assert _holds([_row(rec_date="2026-12-18")], "CPA", D) == []


def test_thanksgiving_window_wed_hold_fri_buy_in():
    assert _holds([_row(rec_date="2026-11-25")], "CPA", date(2026, 11, 27)) != []


def test_christmas_calendar_day_limit_is_pinned():
    # Thu 12-24 hold, Mon 12-28 buy: 4 calendar days, so OUT (known limit: calendar days).
    assert _holds([_row(rec_date="2026-12-24")], "CPA", date(2026, 12, 28)) == []


def test_other_ticker_never_matches():
    assert _holds([_row(ticker="META")], "CPA", date(2026, 12, 17)) == []


def test_ticker_argument_is_normalised():
    assert _holds([_row()], " cpa ", date(2026, 12, 17)) != []


def test_unreadable_days_cannot_check():
    prepared = ghb.prepare_holds([_row()])
    assert ghb.holds_for(prepared, "CPA", None, date(2026, 12, 14)) is None
    assert ghb.holds_for(prepared, "CPA", date(2026, 12, 17), None) is None


def test_trade_day_datetime_uses_the_et_day():
    # 2026-12-18 00:30 UTC is 19:30 EST on 12-17: the ET day is 12-17.
    prepared = ghb.prepare_holds([_row(rec_date="2026-12-17")])
    out = ghb.holds_for(prepared, "CPA", "2026-12-18T00:30:00+00:00", date(2026, 12, 14))
    assert out is not None and len(out) == 1


# ── Watchlist lane: names already held ──────────────────────────────────────

WL = dict(gate="G-37", lane="downgrade", source="cron")


def test_watchlist_row_on_a_held_name_is_not_counted():
    trades = _trades(("CPA", "BUY", 5, "2026-12-10T10:00:00-05:00"))
    rows = [_row(rec_date="2026-12-15", **WL)]
    assert _holds(rows, "CPA", date(2026, 12, 17), trades) == []


def test_watchlist_row_when_not_held_is_counted():
    trades = _trades(("OTHER", "BUY", 1, "2026-12-10T10:00:00-05:00"))
    rows = [_row(rec_date="2026-12-16", **WL)]
    assert len(_holds(rows, "CPA", date(2026, 12, 17), trades)) == 1


def test_watchlist_row_same_day_as_the_first_buy_is_counted():
    # The buy itself is on the row's day: position at the START of the day is zero.
    trades = _trades(("META", "BUY", 2, "2026-12-16T10:29:00-05:00"))
    rows = [_row(ticker="META", rec_date="2026-12-16", **WL)]
    assert len(_holds(rows, "META", date(2026, 12, 16), trades)) == 1


def test_watchlist_row_after_sold_out_then_rebought_is_counted():
    trades = _trades(
        ("CPA", "BUY", 5, "2026-12-01T10:00:00-05:00"),
        ("CPA", "SELL", 5, "2026-12-08T10:00:00-05:00"),
    )
    rows = [_row(rec_date="2026-12-15", **WL)]
    assert len(_holds(rows, "CPA", date(2026, 12, 16), trades)) == 1


def test_watchlist_row_partial_sell_is_still_held():
    trades = _trades(
        ("CPA", "BUY", 5, "2026-12-01T10:00:00-05:00"),
        ("CPA", "SELL", 2, "2026-12-08T10:00:00-05:00"),
    )
    rows = [_row(rec_date="2026-12-15", **WL)]
    assert _holds(rows, "CPA", date(2026, 12, 16), trades) == []


def test_watchlist_row_with_unknowable_position_is_not_counted():
    rows = [_row(rec_date="2026-12-16", **WL)]
    assert _holds(rows, "CPA", date(2026, 12, 17), None) == []
    bad = pd.DataFrame([{"ticker": "CPA"}])
    assert _holds(rows, "CPA", date(2026, 12, 17), bad) == []


def test_new_pick_rows_do_not_need_the_journal():
    rows = [_row(gate="G-37g", lane="new_pick", rec_date="2026-12-16")]
    assert len(_holds(rows, "CPA", date(2026, 12, 17), None)) == 1


def test_grow_today_add_row_counts_for_a_name_held_at_the_start_of_its_day():
    trades = _trades(("CPA", "BUY", 5, "2026-12-10T10:00:00-05:00"))
    rows = [_row(gate="G-37g", lane="add_winner", rec_date="2026-12-16")]
    assert len(_holds(rows, "CPA", date(2026, 12, 17), trades)) == 1


def test_add_row_for_a_name_flat_at_day_start_does_not_count():
    # the add lane exists only for a held name: a row for a flat name can only follow a
    # same-day buy (the first Home build after a logged buy)
    rows = [_row(gate="G-37g", lane="add_winner", rec_date="2026-12-17")]
    bought_today = _trades(("CPA", "BUY", 5, "2026-12-17T10:00:00-05:00"))
    assert _holds(rows, "CPA", date(2026, 12, 17), bought_today) == []
    assert _holds(rows, "CPA", date(2026, 12, 17), _trades()) == []
    sold_out = _trades(("CPA", "BUY", 5, "2026-12-01T10:00:00-05:00"),
                       ("CPA", "SELL", 5, "2026-12-08T10:00:00-05:00"))
    assert _holds(rows, "CPA", date(2026, 12, 17), sold_out) == []


def test_add_row_with_an_unknowable_position_does_not_count():
    rows = [_row(gate="G-37g", lane="add_winner", rec_date="2026-12-16")]
    assert _holds(rows, "CPA", date(2026, 12, 17), None) == []
    assert _holds(rows, "CPA", date(2026, 12, 17), pd.DataFrame([{"ticker": "CPA"}])) == []


def test_same_day_g24_cooldown_row_after_a_buy_is_not_a_hold():
    # the owner's own buy sets the post-add cooldown off; it must never tag that buy
    rows = [_row(gate="G-24", lane="add_winner", rec_date="2026-12-17")]
    held = _trades(("CPA", "BUY", 5, "2026-12-10T10:00:00-05:00"))
    assert ghb.prepare_holds(rows) == {}
    assert _holds(rows, "CPA", date(2026, 12, 17), held) == []


def test_trend_hold_new_pick_row_wins_over_a_same_date_g24_add_row():
    rows = [_row(gate="G-37g", lane="new_pick", rec_date="2026-12-17"),
            _row(gate="G-24", lane="add_winner", rec_date="2026-12-17")]
    held = _trades(("CPA", "BUY", 5, "2026-12-10T10:00:00-05:00"))
    out = _holds(rows, "CPA", date(2026, 12, 17), held)
    assert ghb.held_by_ids(out) == ["G-37g"]
    assert ghb.pick_hold(out)["gate_id"] == "G-37g"


# ── position_at_day_start ───────────────────────────────────────────────────

def test_position_nets_buys_and_sells_before_the_day():
    t = _trades(("CPA", "BUY", 5, "2026-12-01T10:00:00-05:00"),
                ("CPA", "SELL", 2, "2026-12-03T10:00:00-05:00"),
                ("CPA", "BUY", 1, "2026-12-05T10:00:00-05:00"),
                ("META", "BUY", 9, "2026-12-01T10:00:00-05:00"))
    assert ghb.position_at_day_start(t, "CPA", date(2026, 12, 4)) == 3
    assert ghb.position_at_day_start(t, "CPA", date(2026, 12, 6)) == 4
    assert ghb.position_at_day_start(t, "CPA", date(2026, 12, 1)) == 0


def test_position_split_row_sets_the_net_to_its_shares():
    # M3a (HeldBuySplitPosition): a journal SPLIT row stores the post-split TOTAL
    t = _trades(("CPA", "BUY", 5, "2026-12-01T10:00:00-05:00"),
                ("CPA", "SPLIT", 15, "2026-12-02T10:00:00-05:00"))
    assert ghb.position_at_day_start(t, "CPA", date(2026, 12, 10)) == 15
    # before the split date the net is still the pre-split count
    assert ghb.position_at_day_start(t, "CPA", date(2026, 12, 2)) == 5


def test_position_buy_split_sell_nets_to_the_post_split_balance():
    t = _trades(("CPA", "BUY", 10, "2026-12-01T10:00:00-05:00"),
                ("CPA", "SPLIT", 100, "2026-12-02T10:00:00-05:00"),
                ("CPA", "SELL", 50, "2026-12-03T10:00:00-05:00"))
    assert ghb.position_at_day_start(t, "CPA", date(2026, 12, 10)) == 50.0


def test_position_replays_in_traded_at_then_id_order_not_row_order():
    t = pd.DataFrame([
        {"id": 3, "ticker": "CPA", "action": "SELL", "shares": 50, "traded_at": "2026-12-03T15:00:00+00:00"},
        {"id": 2, "ticker": "CPA", "action": "SPLIT", "shares": 100, "traded_at": "2026-12-02T15:00:00+00:00"},
        {"id": 1, "ticker": "CPA", "action": "BUY", "shares": 10, "traded_at": "2026-12-01T15:00:00+00:00"},
    ])
    assert ghb.position_at_day_start(t, "CPA", date(2026, 12, 10)) == 50.0


def test_position_split_row_the_replay_skips_is_skipped_not_unknown():
    # M3a: the replay skips a SPLIT row whose shares or price is unreadable or <= 0
    for sh, px in ((None, 50.0), ("x", 50.0), (0, 50.0), (-3, 50.0), (15, 0), (15, -1),
                   (15, None), (15, "x")):
        # plain row dicts, so a None stays None (a pandas float column would make it NaN)
        t = [{"ticker": "CPA", "action": "BUY", "shares": 5, "price": 100.0,
              "traded_at": "2026-12-01T10:00:00-05:00"},
             {"ticker": "CPA", "action": "SPLIT", "shares": sh, "price": px,
              "traded_at": "2026-12-02T10:00:00-05:00"}]
        assert ghb.position_at_day_start(t, "CPA", date(2026, 12, 10)) == 5, (sh, px)
    ok = pd.DataFrame([
        {"ticker": "CPA", "action": "BUY", "shares": 5, "price": 100.0,
         "traded_at": "2026-12-01T10:00:00-05:00"},
        {"ticker": "CPA", "action": "SPLIT", "shares": 15, "price": 33.3,
         "traded_at": "2026-12-02T10:00:00-05:00"}])
    assert ghb.position_at_day_start(ok, "CPA", date(2026, 12, 10)) == 15


def test_position_split_with_an_unreadable_date_is_unknown_but_skipped_split_is_not():
    bad2 = _trades(("CPA", "BUY", 5, "2026-12-01T10:00:00-05:00"),
                   ("CPA", "SPLIT", 15, "garbage"))
    assert ghb.position_at_day_start(bad2, "CPA", date(2026, 12, 10)) is None
    skipped = _trades(("CPA", "BUY", 5, "2026-12-01T10:00:00-05:00"),
                      ("CPA", "SPLIT", 0, "garbage"))
    assert ghb.position_at_day_start(skipped, "CPA", date(2026, 12, 10)) == 5


def test_position_unknowable_cases():
    assert ghb.position_at_day_start(None, "CPA", date(2026, 12, 10)) is None
    assert ghb.position_at_day_start(pd.DataFrame([{"ticker": "CPA"}]), "CPA", date(2026, 12, 10)) is None
    bad_date = _trades(("CPA", "BUY", 5, "garbage"))
    assert ghb.position_at_day_start(bad_date, "CPA", date(2026, 12, 10)) is None
    bad_sh = _trades(("CPA", "BUY", None, "2026-12-01T10:00:00-05:00"))
    assert ghb.position_at_day_start(bad_sh, "CPA", date(2026, 12, 10)) is None
    assert ghb.position_at_day_start(_trades(), "CPA", None) is None
    # an unreadable row of ANOTHER ticker does not matter
    other = _trades(("META", "BUY", 5, "garbage"), ("CPA", "BUY", 2, "2026-12-01T10:00:00-05:00"))
    assert ghb.position_at_day_start(other, "CPA", date(2026, 12, 10)) == 2


def test_position_empty_journal_is_zero():
    assert ghb.position_at_day_start(_trades(), "CPA", date(2026, 12, 10)) == 0.0


@pytest.mark.parametrize("traded_at,day,expected", [
    # DST fall-back day 2026-11-01: a 23:30 ET fill is still 11-01 in ET (04:30 UTC 11-02).
    ("2026-11-01T23:30:00-05:00", date(2026, 11, 2), 5),
    ("2026-11-01T23:30:00-05:00", date(2026, 11, 1), 0),
    # DST spring-forward day 2027-03-14.
    ("2027-03-14T10:00:00-04:00", date(2027, 3, 15), 5),
    ("2027-03-14T10:00:00-04:00", date(2027, 3, 14), 0),
    # After-hours 17:30 ET.
    ("2026-12-10T17:30:00-05:00", date(2026, 12, 11), 5),
    ("2026-12-10T17:30:00-05:00", date(2026, 12, 10), 0),
    # Weekend-dated fill (Sat).
    ("2026-12-12T11:00:00-05:00", date(2026, 12, 13), 5),
    ("2026-12-12T11:00:00-05:00", date(2026, 12, 12), 0),
    # Evening ET fill stored as the next UTC day (19:30 EST = 00:30 UTC): still the ET day.
    ("2026-12-11T00:30:00+00:00", date(2026, 12, 11), 5),
    ("2026-12-11T00:30:00+00:00", date(2026, 12, 10), 0),
    # Untimed placeholder (bare date string): that date.
    ("2026-12-10", date(2026, 12, 11), 5),
    ("2026-12-10", date(2026, 12, 10), 0),
])
def test_position_time_context_matrix(traded_at, day, expected):
    t = _trades(("CPA", "BUY", 5, traded_at))
    assert ghb.position_at_day_start(t, "CPA", day) == expected


# ── ETFs and several buys ───────────────────────────────────────────────────

def test_etf_pick_held_under_g37g_is_a_hold():
    rows = [_row(ticker="QQQ", gate="G-37g", lane="new_pick", rec_date="2026-12-16")]
    assert ghb.held_by_ids(_holds(rows, "QQQ", date(2026, 12, 17))) == ["G-37g"]


def test_several_buys_of_one_name_are_judged_separately():
    rows = [_row(rec_date="2026-12-10"), _row(rec_date="2026-12-16", gate="G-07", comp=COMPOSITE_BUY)]
    prepared = ghb.prepare_holds(rows)
    first = ghb.holds_for(prepared, "CPA", date(2026, 12, 11), date(2026, 12, 8))
    second = ghb.holds_for(prepared, "CPA", date(2026, 12, 17), date(2026, 12, 14))
    assert ghb.held_by_ids(first) == ["G-37g"]
    assert ghb.held_by_ids(second) == ["G-07"]


def test_held_by_ids_sorted_and_distinct():
    rows = [_row(rec_date="2026-12-15", gate="G-37g"), _row(rec_date="2026-12-16", gate="G-37g"),
            _row(rec_date="2026-12-16", gate="G-30")]
    assert ghb.held_by_ids(_holds(rows, "CPA", date(2026, 12, 17))) == ["G-30", "G-37g"]


def test_hold_rows_are_oldest_first_and_carry_source():
    rows = [_row(rec_date="2026-12-16", source="cron"), _row(rec_date="2026-12-15", source="app")]
    out = _holds(rows, "CPA", date(2026, 12, 17))
    assert [h["rec_date"] for h in out] == [date(2026, 12, 15), date(2026, 12, 16)]
    assert [h["source"] for h in out] == ["app", "cron"]


# ── pick_hold / holds_on_day / log_trade_caption (TrendHeldBuys C3, C4, C6) ──

def test_pick_hold_latest_date_then_app_source_then_grow_today_lane():
    h = lambda gate, lane, day, source: {"gate_id": gate, "lane": lane,
                                         "rec_date": date.fromisoformat(day), "source": source}
    rows = [h("G-37g", "new_pick", "2026-12-16", "app"),
            h("G-37", "downgrade", "2026-12-17", "cron"),
            h("G-28", "downgrade", "2026-12-17", "app")]
    assert ghb.pick_hold(rows)["gate_id"] == "G-28"          # latest date, app source
    rows.append(h("G-37g", "new_pick", "2026-12-17", "app"))
    assert ghb.pick_hold(rows)["gate_id"] == "G-37g"         # Grow Today lane before Watchlist
    assert ghb.pick_hold([]) is None and ghb.pick_hold(None) is None


def test_pick_hold_exact_tie_names_the_trend_hold_first_then_the_fixed_order():
    h = lambda gate, lane="downgrade": {"gate_id": gate, "lane": lane,
                                        "rec_date": date(2026, 12, 17), "source": "app"}
    # gate-id string order would name G-05 (and G-13, G-28 before G-37)
    assert ghb.pick_hold([h("G-05"), h("G-37")])["gate_id"] == "G-37"
    assert ghb.pick_hold([h("G-37"), h("G-05")])["gate_id"] == "G-37"
    assert ghb.pick_hold([h("G-13"), h("G-28"), h("G-05")])["gate_id"] == "G-28"
    assert ghb.pick_hold([h("G-04", "add_winner"), h("G-37g", "add_winner")])["gate_id"] == "G-37g"
    assert ghb.pick_hold([h("G-31", "add_winner"), h("G-30", "add_winner")])["gate_id"] == "G-30"
    # an id outside the order sorts last
    assert ghb.pick_hold([h("G-99"), h("G-13")])["gate_id"] == "G-13"
    # the order never overrides the earlier keys: a later date still wins
    later = dict(h("G-13"), rec_date=date(2026, 12, 18))
    assert ghb.pick_hold([h("G-37"), later])["gate_id"] == "G-13"


def test_every_held_call_gate_has_a_pick_rank():
    for gid in ghb.HELD_CALL_IDS:
        assert gid in ghb._PICK_ORDER, gid


def test_buy_call_tickers_and_log_trade_caption_any_call_wins():
    recs = pd.DataFrame([
        {"ticker": "cpa", "rec_type": "new_pick"},
        {"ticker": "META", "rec_type": "add_winner"},
        {"ticker": "AMD", "rec_type": "enter_now", "already_held": True},   # not a call
        {"ticker": "NVDA", "rec_type": "enter_now", "already_held": False},
        {"ticker": "XYZ", "rec_type": "buy_candidate"},                     # retired type
    ])
    assert ghb.buy_call_tickers(recs) == {"CPA", "META", "NVDA"}
    assert ghb.buy_call_tickers(pd.DataFrame()) == set()
    assert ghb.buy_call_tickers(None) is None
    assert ghb.buy_call_tickers(pd.DataFrame([{"ticker": "CPA"}])) is None
    led = [_row("CPA", gate="G-37g", rec_date="2026-12-17")]
    d = date(2026, 12, 17)
    assert ghb.log_trade_caption(led, "CPA", d, call_tickers={"CPA"}) is None
    assert ghb.log_trade_caption(led, "CPA", d, call_tickers={"META"}) is not None
    assert ghb.log_trade_caption(led, "CPA", d, call_tickers=None) is not None
    assert ghb.log_trade_caption(led, "CPA", d, call_tickers=set()) is not None


def test_holds_on_day_is_that_day_only_and_none_when_unreadable():
    prepared = ghb.prepare_holds([_row("CPA", rec_date="2026-12-17"),
                                  _row("META", rec_date="2026-12-16")])
    out = ghb.holds_on_day(prepared, date(2026, 12, 17))
    assert list(out) == ["CPA"]
    assert ghb.holds_on_day(prepared, date(2026, 12, 18)) == {}
    assert ghb.holds_on_day(None, date(2026, 12, 17)) is None
    assert ghb.holds_on_day(prepared, "junk") is None


def test_holds_on_day_applies_the_watchlist_held_name_rule():
    prepared = ghb.prepare_holds([_row("META", gate="G-37", lane="downgrade",
                                       rec_date="2026-12-17")])
    held = _trades(("META", "BUY", 5, "2026-11-02T15:00:00+00:00"))
    assert ghb.holds_on_day(prepared, date(2026, 12, 17), held) == {}
    assert list(ghb.holds_on_day(prepared, date(2026, 12, 17), _trades())) == ["META"]
    assert ghb.holds_on_day(prepared, date(2026, 12, 17)) == {}      # no journal: unknowable


def test_log_trade_caption_exact_text_and_never_a_guess():
    led = [_row("CPA", gate="G-37g", rec_date="2026-12-17")]
    d = date(2026, 12, 17)
    assert ghb.log_trade_caption(led, "cpa", d) == (
        "\U0001F4C9 The app held CPA back today (the S&P 500 trend hold) \u2014 "
        "it was not a buy call.")
    assert ghb.log_trade_caption(None, "CPA", d) is None            # ledger unreadable
    assert ghb.log_trade_caption([], "CPA", d) is None              # checked, not held
    assert ghb.log_trade_caption(led, "CPA", date(2026, 12, 18)) is None   # not today's row
    assert ghb.log_trade_caption(led, "META", d) is None
    assert ghb.log_trade_caption([_row("CPA", cf=False, rec_date="2026-12-17")], "CPA", d) is None


def test_log_trade_caption_watchlist_row_on_a_held_name_gives_none():
    led = [_row("META", gate="G-37", lane="downgrade", rec_date="2026-12-17")]
    held = _trades(("META", "BUY", 5, "2026-11-02T15:00:00+00:00"))
    d = date(2026, 12, 17)
    assert ghb.log_trade_caption(led, "META", d, held) is None
    assert ghb.log_trade_caption(led, "META", d, _trades()) is not None
    assert "the S&P 500 trend hold" in ghb.log_trade_caption(led, "META", d, _trades())

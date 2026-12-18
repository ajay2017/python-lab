"""B3 C1 (SplitBrokerAdjusted + SplitRowRedated): the split basis by ratio, not by date.

docs/plans/b3-split-basis.md, "Q1 rule" and "Tests the build must include". The detector
used to count Yahoo splits strictly AFTER the latest journal SPLIT row's date. A SPLIT row
is stamped with the Apply moment, so a redated row, a moved Yahoo ex-date or a rebaselined
journal made an already-applied split flag again (and Apply would then halve it twice).
`split_basis` replays the journal exactly as `db.recalculate_from_trades` does and asks
whether the Yahoo splits since the position began are already reflected in its SPLIT rows
(by RATIO). Anything inconsistent falls back to the C4 date rule.

Chunk C2 (rows_hidden_by_split, the log-time finding) is NOT covered here.
"""
import itertools
import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import split_basis as sb
from stock_analyzer import split_detector as sd
from stock_analyzer.constants import BROKER_DRIFT_SHARE_TOL, SPLIT_PREVIEW_RATIO_REL_TOL
from stock_analyzer.db import recalculate_from_trades

_ROOT = Path(__file__).resolve().parent.parent
TODAY = date(2026, 12, 14)       # pinned "today": the lookback window is 730 days back from it


@pytest.fixture(autouse=True)
def _pinned_today(monkeypatch):
    monkeypatch.setattr(sd, "_today_et", lambda: TODAY)

EX = date(2026, 11, 10)          # a Tuesday: the 2:1 ex-date in most tests
_ids = itertools.count(1)


def _splits(*pairs):
    """A Yahoo-shaped split Series: tz-aware (New York) midnight index."""
    idx = pd.DatetimeIndex([p[0] for p in pairs], tz="America/New_York")
    return pd.Series([float(p[1]) for p in pairs], index=idx)


def _j(*rows):
    """rows = (ticker, action, shares, price, traded_at). Ids follow entry order."""
    return pd.DataFrame(
        [{"id": i, "ticker": t, "action": a, "shares": s, "price": p, "traded_at": ts}
         for i, (t, a, s, p, ts) in enumerate(rows, start=1)],
        columns=["id", "ticker", "action", "shares", "price", "traded_at"],
    )


def _buy(d, shares=20.0, price=100.0, t="AAA", hh="15:00:00"):
    return (t, "BUY", shares, price, f"{d}T{hh}+00:00")


def _sell(d, shares, price=100.0, t="AAA", hh="15:00:00"):
    return (t, "SELL", shares, price, f"{d}T{hh}+00:00")


def _split_row(d, shares, price, t="AAA", hh="15:00:00"):
    return (t, "SPLIT", shares, price, f"{d}T{hh}+00:00")


def _detect(journal, splits, shares, cost, price, t="AAA"):
    bases = sb.by_ticker(journal)
    return sd.detect_split_adjustment(
        t, shares, cost, price, splits=splits,
        recorded_through=sd.recorded_through_by_ticker(journal).get(t),
        basis=bases.get(t), basis_known=True)


# 20 sh @ $100 bought 2026-10-01; 2:1 ex 2026-11-10; Apply on 11-11 wrote SPLIT 40 @ $50.
APPLIED = _j(_buy("2026-10-01"), _split_row("2026-11-11", 40.0, 50.0))
YAHOO_2 = _splits(("2026-11-10", 2.0))


# ── by_ticker ────────────────────────────────────────────────────────────────

def test_by_ticker_unreadable_journal_is_none():
    assert sb.by_ticker(None) is None
    assert sb.by_ticker("not a frame") is None
    assert sb.by_ticker(pd.DataFrame({"ticker": ["AAA"], "action": ["BUY"]})) is None


def test_by_ticker_empty_journal_is_readable_and_empty():
    assert sb.by_ticker(pd.DataFrame()) == {}
    assert sb.by_ticker(_j()) == {}


def test_by_ticker_start_journal_ratio_and_recorded_through():
    b = sb.by_ticker(APPLIED)["AAA"]
    assert b["start"] == date(2026, 10, 1)
    assert b["journal_ratio"] == pytest.approx(2.0)
    assert b["shares"] == pytest.approx(40.0)
    assert b["recorded_through"] == date(2026, 11, 11)


def test_by_ticker_no_split_rows_ratio_one_and_no_recorded_through():
    b = sb.by_ticker(_j(_buy("2026-10-01")))["AAA"]
    assert b["journal_ratio"] == 1.0 and b["recorded_through"] is None


def test_by_ticker_start_is_the_et_date_of_the_first_buy():
    # 01:00 UTC on 10-02 is still the evening of 10-01 in New York.
    b = sb.by_ticker(_j(("AAA", "BUY", 5.0, 10.0, "2026-10-02T01:00:00+00:00")))["AAA"]
    assert b["start"] == date(2026, 10, 1)


def test_by_ticker_tickers_are_stripped_and_uppercased():
    b = sb.by_ticker(_j((" aaa ", "BUY", 5.0, 10.0, "2026-10-01T15:00:00+00:00")))
    assert set(b) == {"AAA"}


def test_by_ticker_flat_position_is_dropped():
    j = _j(_buy("2026-10-01", 10), _sell("2026-10-05", 10))
    assert sb.by_ticker(j) == {}


def test_by_ticker_start_resets_when_the_position_goes_flat_and_is_bought_again():
    j = _j(_buy("2026-09-01", 10), _sell("2026-09-15", 10), _buy("2026-11-20", 5, 80.0))
    b = sb.by_ticker(j)["AAA"]
    assert b["start"] == date(2026, 11, 20)
    assert b["shares"] == pytest.approx(5.0)
    assert b["journal_ratio"] == 1.0


def test_by_ticker_partial_sell_keeps_the_original_start():
    j = _j(_buy("2026-09-01", 10), _sell("2026-09-15", 4))
    b = sb.by_ticker(j)["AAA"]
    assert b["start"] == date(2026, 9, 1) and b["shares"] == pytest.approx(6.0)


def test_by_ticker_split_row_whose_share_ratio_disagrees_makes_ratio_none():
    # 7 sh @ 100, SPLIT 15 @ 50 (a 2:1 would be 14 sh): cash in lieu / odd lot.
    j = _j(_buy("2026-10-01", 7), _split_row("2026-11-11", 15.0, 50.0))
    assert sb.by_ticker(j)["AAA"]["journal_ratio"] is None


def test_by_ticker_rounding_inside_the_share_agreement_still_counts():
    # Apply rounds shares to 2 places: 7 x 2 = 14.00 vs a row of 14.01 still agrees.
    j = _j(_buy("2026-10-01", 7), _split_row("2026-11-11", 14.01, 50.0))
    assert sb.by_ticker(j)["AAA"]["journal_ratio"] == pytest.approx(2.0)


def test_by_ticker_split_row_with_no_prior_position_has_no_start_or_ratio():
    b = sb.by_ticker(_j(_split_row("2026-11-11", 40.0, 50.0)))["AAA"]
    assert b["start"] is None and b["journal_ratio"] is None
    assert b["recorded_through"] == date(2026, 11, 11)


def test_by_ticker_three_for_two_and_reverse_ratios():
    b = sb.by_ticker(_j(_buy("2026-10-01", 10, 150.0), _split_row("2026-11-11", 15.0, 100.0)))
    assert b["AAA"]["journal_ratio"] == pytest.approx(1.5)
    b = sb.by_ticker(_j(_buy("2026-10-01", 100, 1.0), _split_row("2026-11-11", 10.0, 10.0)))
    assert b["AAA"]["journal_ratio"] == pytest.approx(0.1)


def test_by_ticker_replays_in_time_order_then_id_not_row_order():
    # Row order says SELL first; time order says BUY first (a late-logged BUY).
    df = pd.DataFrame([
        {"id": 2, "ticker": "AAA", "action": "SELL", "shares": 4.0, "price": 100.0,
         "traded_at": "2026-09-15T15:00:00+00:00"},
        {"id": 3, "ticker": "AAA", "action": "BUY", "shares": 10.0, "price": 100.0,
         "traded_at": "2026-09-01T15:00:00+00:00"},
    ])
    b = sb.by_ticker(df)["AAA"]
    assert b["shares"] == pytest.approx(6.0) and b["start"] == date(2026, 9, 1)


# ── parity with db.recalculate_from_trades ───────────────────────────────────

_PARITY_FRAMES = {
    "plain": _j(_buy("2026-10-01"), _buy("2026-10-05", 10, 120.0)),
    "applied": APPLIED,
    "applied_then_buy": _j(_buy("2026-10-01"), _split_row("2026-11-11", 40.0, 50.0),
                           _buy("2026-11-20", 5, 45.0)),
    "flat_then_rebought": _j(_buy("2026-09-01", 10), _sell("2026-09-15", 10),
                             _buy("2026-11-20", 5, 80.0)),
    "oversell": _j(_buy("2026-10-01", 5), _sell("2026-10-02", 9)),
    "sell_without_buy": _j(_sell("2026-10-02", 9)),
    "split_without_buy": _j(_split_row("2026-11-11", 40.0, 50.0)),
    "late_sell_after_split": _j(_buy("2026-10-01"), _split_row("2026-11-11", 40.0, 50.0),
                                _sell("2026-11-12", 5, 55.0)),
    "two_tickers": _j(_buy("2026-10-01"), _buy("2026-10-01", 3, 9.0, t="BBB"),
                      _sell("2026-10-09", 1, 10.0, t="BBB")),
    "zero_shares_row": _j(_buy("2026-10-01"), ("AAA", "BUY", 0.0, 100.0, "2026-10-02T15:00:00+00:00")),
    "same_timestamp_by_id": _j(_buy("2026-10-01", 10), _sell("2026-10-01", 4)),
}


@pytest.mark.parametrize("name", sorted(_PARITY_FRAMES))
def test_by_ticker_shares_equal_recalculate_from_trades(name):
    df = _PARITY_FRAMES[name]
    replay = recalculate_from_trades(df)["holdings_df"]
    want = {str(r["Ticker"]): float(r["Shares"]) for _, r in replay.iterrows()}
    got = {t: b["shares"] for t, b in sb.by_ticker(df).items()}
    assert got.keys() == want.keys()
    for t in want:
        assert got[t] == pytest.approx(want[t])


# ── pending: the ratio rule ──────────────────────────────────────────────────

def test_an_applied_two_for_one_is_reflected():
    assert sb.pending(sb.by_ticker(APPLIED)["AAA"], YAHOO_2).empty


def test_an_applied_two_for_one_then_a_forty_percent_fall_does_not_flag():
    # cost $50 after Apply, price $30: the journal-blind rule reads 2:1 again.
    assert _detect(APPLIED, YAHOO_2, 40.0, 50.0, 30.0) is None


def test_a_split_row_redated_to_before_the_ex_date_does_not_flag():
    j = _j(_buy("2026-10-01"), _split_row("2026-11-05", 40.0, 50.0))
    # the C4 date rule would count the 11-10 split as new (it is after 11-05) ...
    assert not sd.splits_after(YAHOO_2, sd.recorded_through_by_ticker(j)["AAA"]).empty
    # ... the ratio rule knows the journal already holds a 2:1.
    assert _detect(j, YAHOO_2, 40.0, 50.0, 30.0) is None


def test_a_yahoo_date_moved_past_the_split_row_does_not_flag():
    moved = _splits(("2026-11-20", 2.0))
    assert not sd.splits_after(moved, sd.recorded_through_by_ticker(APPLIED)["AAA"]).empty
    assert _detect(APPLIED, moved, 40.0, 50.0, 30.0) is None


def test_a_rebaseline_buy_dated_after_the_ex_date_does_not_flag():
    j = _j(_buy("2026-11-15", 40.0, 50.0))          # synthetic BUY at today's basis
    assert _detect(j, YAHOO_2, 40.0, 50.0, 30.0) is None


def test_the_first_buy_on_the_ex_date_counts_the_split():
    j = _j(_buy("2026-11-10", 20.0, 100.0))
    p = sb.pending(sb.by_ticker(j)["AAA"], YAHOO_2)
    assert list(p) == [2.0]
    adj = _detect(j, YAHOO_2, 20.0, 100.0, 50.0)
    assert adj is not None and adj["split_ratio"] == pytest.approx(2.0)
    assert adj["adj_shares"] == pytest.approx(40.0)


def test_a_buy_the_day_before_the_ex_date_counts_the_split():
    j = _j(_buy("2026-11-09", 20.0, 100.0))
    assert _detect(j, YAHOO_2, 20.0, 100.0, 50.0) is not None


def test_a_buy_the_day_after_the_ex_date_does_not_count_it_the_named_residual():
    # a pre-split BUY logged with a date AFTER the ex-date reads as already reflected
    # (the plan's named residual; the Robinhood count line stays visible).
    j = _j(_buy("2026-11-11", 20.0, 100.0))
    assert sb.pending(sb.by_ticker(j)["AAA"], YAHOO_2).empty


def test_an_applied_two_for_one_then_an_unapplied_two_for_one_flags_with_two():
    j = _j(_buy("2026-10-01"), _split_row("2026-10-21", 40.0, 50.0))
    y = _splits(("2026-10-20", 2.0), ("2026-11-10", 2.0))
    adj = _detect(j, y, 40.0, 50.0, 25.0)
    assert adj is not None
    assert adj["split_ratio"] == pytest.approx(2.0)
    assert adj["adj_shares"] == pytest.approx(80.0) and adj["adj_avg_cost"] == pytest.approx(25.0)
    assert adj["split_date"] == EX


def test_pending_returns_the_latest_k_splits_in_order():
    j = _j(_buy("2026-10-01", 10.0, 120.0), _split_row("2026-10-21", 20.0, 60.0))
    y = _splits(("2026-10-20", 2.0), ("2026-11-10", 3.0), ("2026-11-20", 2.0))
    p = sb.pending(sb.by_ticker(j)["AAA"], y)            # in scope 12 / journal 2 = 6
    assert list(p) == [3.0, 2.0]


def test_three_for_two_applied_is_reflected_and_unapplied_is_pending():
    j_applied = _j(_buy("2026-10-01", 10, 150.0), _split_row("2026-11-11", 15.0, 100.0))
    y = _splits(("2026-11-10", 1.5))
    assert sb.pending(sb.by_ticker(j_applied)["AAA"], y).empty
    j_open = _j(_buy("2026-10-01", 10, 150.0))
    assert list(sb.pending(sb.by_ticker(j_open)["AAA"], y)) == [1.5]


def test_one_for_ten_reverse_split_unapplied_flags_and_applied_does_not():
    y = _splits(("2026-11-10", 0.1))
    j_open = _j(_buy("2026-10-01", 100, 1.0))
    adj = _detect(j_open, y, 100.0, 1.0, 10.0)
    assert adj is not None and adj["split_type"] == "Reverse"
    assert adj["adj_shares"] == pytest.approx(10.0)
    j_applied = _j(_buy("2026-10-01", 100, 1.0), _split_row("2026-11-11", 10.0, 10.0))
    assert _detect(j_applied, y, 10.0, 10.0, 6.0) is None


def test_fractional_shares_that_break_the_ratio_agreement_fall_back_to_the_date_rule():
    # 7 sh, a 2:1 SPLIT row of 15 (not 14) @ 50: the journal ratio is unreadable.
    j = _j(_buy("2026-10-01", 7, 100.0), _split_row("2026-11-11", 15.0, 50.0))
    basis = sb.by_ticker(j)["AAA"]
    assert basis["journal_ratio"] is None
    for y in (YAHOO_2, _splits(("2026-11-20", 2.0))):
        got = sb.pending(basis, y)
        want = sd.splits_after(y, basis["recorded_through"])
        assert list(got) == list(want)


def test_a_p_that_matches_no_latest_k_falls_back_to_the_date_rule():
    j = _j(_buy("2026-10-01"), _split_row("2026-11-11", 40.0, 50.0))
    y = _splits(("2026-11-10", 3.0))               # journal holds 2, Yahoo says 3: p = 1.5
    basis = sb.by_ticker(j)["AAA"]
    assert list(sb.pending(basis, y)) == list(sd.splits_after(y, basis["recorded_through"]))


def test_an_unreadable_journal_keeps_the_blind_rule_in_detect_portfolio_splits():
    holdings = pd.DataFrame([{"Ticker": "AAA", "Shares": 40.0, "Avg Cost ($)": 50.0}])
    prices = {"AAA": {"price": 30.0}}
    orig = sd.fetch_splits
    sd.fetch_splits = lambda t, lb=0: YAHOO_2
    try:
        blind = sd.detect_portfolio_splits(holdings, prices, trades_df=None)
        aware = sd.detect_portfolio_splits(holdings, prices, trades_df=APPLIED)
    finally:
        sd.fetch_splits = orig
    assert [f["ticker"] for f in blind] == ["AAA"]   # blind: re-flags the applied split
    assert aware == []


def test_a_start_that_cannot_be_read_falls_back_to_the_date_rule():
    j = _j(("AAA", "BUY", 20.0, 100.0, "not a date"))
    basis = sb.by_ticker(j)["AAA"]
    assert basis["start"] is None
    assert list(sb.pending(basis, YAHOO_2)) == [2.0]


def test_a_yahoo_split_whose_date_cannot_be_read_is_in_scope():
    j = _j(_buy("2026-11-20", 20.0, 100.0))
    bad = pd.Series([2.0], index=pd.Index(["not a date"]))
    assert list(sb.pending(sb.by_ticker(j)["AAA"], bad)) == [2.0]


def test_no_basis_falls_back_to_splits_after_the_given_through_date():
    assert list(sb.pending(None, YAHOO_2)) == [2.0]
    assert sb.pending(None, YAHOO_2, fallback_through=date(2026, 11, 10)).empty
    assert sb.pending(None, None).empty
    assert sb.pending(None, pd.Series(dtype=float)).empty


# ── a held ticker with no journal rows behaves exactly as today ──────────────

@pytest.mark.parametrize("journal", [_j(_buy("2026-10-01", 3, 9.0, t="BBB")), pd.DataFrame()])
def test_held_ticker_without_journal_rows_matches_the_old_rule(journal):
    holdings = pd.DataFrame([{"Ticker": "AAA", "Shares": 20.0, "Avg Cost ($)": 100.0}])
    prices = {"AAA": {"price": 50.0}}
    orig = sd.fetch_splits
    sd.fetch_splits = lambda t, lb=0: YAHOO_2
    try:
        new = sd.detect_portfolio_splits(holdings, prices, trades_df=journal)
    finally:
        sd.fetch_splits = orig
    old = sd.detect_split_adjustment("AAA", 20.0, 100.0, 50.0, splits=YAHOO_2,
                                     recorded_through=None)
    assert new == [old] and old is not None


def test_a_split_row_that_opens_the_position_alone_keeps_the_date_rule():
    # replay: only a SPLIT row (start None). Held with a SPLIT row on 11-11: the date rule
    # says the 11-10 split is accounted for; the fallback must not drop that.
    j = _j(_split_row("2026-11-11", 40.0, 50.0))
    holdings = pd.DataFrame([{"Ticker": "AAA", "Shares": 40.0, "Avg Cost ($)": 50.0}])
    orig = sd.fetch_splits
    sd.fetch_splits = lambda t, lb=0: YAHOO_2
    try:
        out = sd.detect_portfolio_splits(holdings, {"AAA": {"price": 30.0}}, trades_df=j)
    finally:
        sd.fetch_splits = orig
    assert out == []


def test_held_ticker_absent_from_the_open_replay_keeps_its_split_row_date():
    # journal: BUY, SELL all (flat), then holdings say AAA is still held (drift). The
    # SPLIT row's date must still count through `recorded_through` for the fallback.
    j = _j(_buy("2026-10-01", 20.0, 100.0), _split_row("2026-11-11", 40.0, 50.0),
           _sell("2026-11-12", 40.0, 50.0))
    assert "AAA" not in sb.by_ticker(j)
    holdings = pd.DataFrame([{"Ticker": "AAA", "Shares": 40.0, "Avg Cost ($)": 50.0}])
    orig = sd.fetch_splits
    sd.fetch_splits = lambda t, lb=0: YAHOO_2
    try:
        out = sd.detect_portfolio_splits(holdings, {"AAA": {"price": 30.0}}, trades_df=j)
    finally:
        sd.fetch_splits = orig
    assert out == []


# ── property: "reflected" never reaches a flag ───────────────────────────────

_PROPERTY_JOURNALS = {
    "applied": APPLIED,
    "redated": _j(_buy("2026-10-01"), _split_row("2026-11-05", 40.0, 50.0)),
    "rebaselined": _j(_buy("2026-11-15", 40.0, 50.0)),
    "unapplied": _j(_buy("2026-10-01")),
    "ex_date_buy": _j(_buy("2026-11-10")),
    "odd_lot": _j(_buy("2026-10-01", 7), _split_row("2026-11-11", 15.0, 50.0)),
}
_PROPERTY_YAHOO = {
    "on_time": YAHOO_2,
    "moved": _splits(("2026-11-20", 2.0)),
    "early": _splits(("2026-10-20", 2.0)),
    "double": _splits(("2026-10-20", 2.0), ("2026-11-10", 2.0)),
    "three": _splits(("2026-11-10", 3.0)),
    "none": pd.Series(dtype=float),
}


@pytest.mark.parametrize("jn", sorted(_PROPERTY_JOURNALS))
@pytest.mark.parametrize("yn", sorted(_PROPERTY_YAHOO))
@pytest.mark.parametrize("price", [20.0, 30.0, 50.0, 80.0])
def test_wherever_pending_is_empty_the_detector_returns_no_flag(jn, yn, price):
    j, y = _PROPERTY_JOURNALS[jn], _PROPERTY_YAHOO[yn]
    basis = sb.by_ticker(j)["AAA"]
    for shares, cost in ((basis["shares"], 50.0), (basis["shares"], 100.0)):
        adj = _detect(j, y, shares, cost, price)
        if sb.pending(basis, y).empty:
            assert adj is None


def test_basis_known_false_behaves_exactly_as_before():
    old = sd.detect_split_adjustment("AAA", 40.0, 50.0, 30.0, splits=YAHOO_2,
                                     recorded_through=date(2026, 11, 11))
    assert old is None
    flagged = sd.detect_split_adjustment("AAA", 40.0, 50.0, 30.0, splits=YAHOO_2,
                                         recorded_through=None)
    assert flagged is not None
    # a basis passed without basis_known is ignored
    assert sd.detect_split_adjustment(
        "AAA", 40.0, 50.0, 30.0, splits=YAHOO_2, recorded_through=None,
        basis=sb.by_ticker(APPLIED)["AAA"]) is not None


# ── parity: the 08:00 cron engine and Home decide alike ──────────────────────

def _both(monkeypatch, journal, yahoo, rows):
    monkeypatch.setattr(sd, "fetch_splits", lambda t, lb=0: yahoo)
    holdings = pd.DataFrame(
        [{"Ticker": t, "Shares": s, "Avg Cost ($)": c} for t, s, c, _ in rows])
    prices = {t: {"price": p} for t, _, _, p in rows}
    app_set = {f["ticker"] for f in sd.detect_portfolio_splits(holdings, prices, trades_df=journal)}
    errors: list = []
    cron_set = hae._compute_split_flagged(rows, journal, errors)
    # M3a: with no broker snapshot a name whose first buy is dated after a window split reads
    # "couldn't check" (a note, not a failure); every OTHER error must still be absent
    assert [e for e in errors if not e.startswith("Couldn't check ")] == []
    return app_set, cron_set


@pytest.mark.parametrize("name", sorted(_PROPERTY_JOURNALS))
@pytest.mark.parametrize("yn", sorted(_PROPERTY_YAHOO))
def test_the_cron_and_home_flag_the_same_names(monkeypatch, name, yn):
    rows = [("AAA", 40.0, 50.0, 30.0)]
    a, c = _both(monkeypatch, _PROPERTY_JOURNALS[name], _PROPERTY_YAHOO[yn], rows)
    assert a == c


def test_the_cron_and_home_agree_on_an_unreadable_journal(monkeypatch):
    rows = [("AAA", 40.0, 50.0, 30.0)]
    a, c = _both(monkeypatch, None, YAHOO_2, rows)
    assert a == c == {"AAA"}


def test_the_cron_does_not_flag_an_applied_split_but_does_flag_an_unapplied_one(monkeypatch):
    assert _both(monkeypatch, APPLIED, YAHOO_2, [("AAA", 40.0, 50.0, 30.0)]) == (set(), set())
    open_j = _j(_buy("2026-10-01"))
    assert _both(monkeypatch, open_j, YAHOO_2, [("AAA", 20.0, 100.0, 50.0)]) == ({"AAA"}, {"AAA"})


def test_the_cron_keeps_its_per_name_error_text(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("yahoo down")
    monkeypatch.setattr(sd, "detect_split_adjustment", boom)
    errors: list = []
    out = hae._compute_split_flagged([("AAA", 20.0, 100.0, 50.0)], APPLIED, errors)
    assert out == set() and errors == ["split check failed for AAA: yahoo down"]


# ── time-context matrix ──────────────────────────────────────────────────────

def test_an_ex_date_on_the_tuesday_after_labor_day_counts_a_friday_buy():
    j = _j(_buy("2026-09-04"))                                   # Fri before Labor Day
    y = _splits(("2026-09-08", 2.0))                             # Tue after Mon 09-07
    assert list(sb.pending(sb.by_ticker(j)["AAA"], y)) == [2.0]


def test_a_buy_on_the_holiday_monday_before_the_ex_date_counts_it():
    j = _j(_buy("2026-09-07"))
    assert list(sb.pending(sb.by_ticker(j)["AAA"], _splits(("2026-09-08", 2.0)))) == [2.0]


def test_a_pre_split_buy_logged_a_day_late_with_its_true_date_flags():
    # bought Mon 11-09, logged Tue 11-10 (ex-date) with the true date
    j = _j(_buy("2026-11-09", hh="19:00:00"))
    assert _detect(j, YAHOO_2, 20.0, 100.0, 50.0) is not None


def test_a_pre_split_sell_logged_late_before_the_split_row_replays_cleanly():
    # SELL 5 dated before the SPLIT row: replay 20 -> 15, SPLIT 30 @ 50 agrees (r = 2)
    j = _j(_buy("2026-10-01"), _sell("2026-10-15", 5), _split_row("2026-11-11", 30.0, 50.0))
    b = sb.by_ticker(j)["AAA"]
    assert b["journal_ratio"] == pytest.approx(2.0)
    assert sb.pending(b, YAHOO_2).empty


def test_a_pre_split_sell_logged_late_after_the_split_row_falls_back():
    # the SELL really happened pre-split but is dated after the SPLIT row: replay sells
    # 5 of the already-doubled 40, and the SPLIT row (30) no longer matches 20 x 2.
    j = _j(_buy("2026-10-01"), _split_row("2026-11-11", 30.0, 50.0), _sell("2026-11-12", 5, 55.0))
    b = sb.by_ticker(j)["AAA"]
    # replay order BUY, SPLIT, SELL: the SPLIT row is read against 20 sh -> 20 x 2 = 40 != 30
    assert b["journal_ratio"] is None
    assert list(sb.pending(b, YAHOO_2)) == list(sd.splits_after(YAHOO_2, b["recorded_through"]))


def test_the_split_row_stamped_at_the_apply_moment_dates_by_et():
    # Applied Tue 11-10 at 23:30 ET = 04:30 UTC on 11-11: its ET date is 11-10.
    j = _j(_buy("2026-10-01"), _split_row("2026-11-11", 40.0, 50.0, hh="04:30:00"))
    assert sb.by_ticker(j)["AAA"]["recorded_through"] == date(2026, 11, 10)


# ── the Yahoo lookback window (review blocker) ───────────────────────────────

WINDOW_START = TODAY - timedelta(days=sd._LOOKBACK_DAYS)   # 2024-12-14


def test_an_applied_split_older_than_the_window_cannot_cancel_a_new_one():
    # reviewer's probe: BUY 2023-06-01 10 @ 400; SPLIT 2024-06-11 20 @ 200 (journal ratio 2);
    # Yahoo's 730-day window shows only the NEW 2:1 on 2026-12-11. Today's date rule flags it.
    j = _j(_buy("2023-06-01", 10.0, 400.0), _split_row("2024-06-11", 20.0, 200.0))
    y = _splits(("2026-12-11", 2.0))
    assert sb.by_ticker(j)["AAA"]["journal_ratio"] == pytest.approx(2.0)
    old = sd.detect_split_adjustment("AAA", 20.0, 200.0, 100.0, splits=y,
                                     recorded_through=date(2024, 6, 11))
    assert old is not None
    new = _detect(j, y, 20.0, 200.0, 100.0)
    assert new is not None and new["split_ratio"] == pytest.approx(2.0)
    assert new["adj_shares"] == pytest.approx(40.0)


def test_a_position_two_days_inside_the_window_uses_the_ratio_rule():
    # B3 C2: one day inside now falls back too (the <= 1 h DST gap between fetch_splits'
    # UTC cutoff and the ET window date), so the ratio rule starts at +2 days.
    start = WINDOW_START + timedelta(days=2)
    basis = {"start": start, "journal_ratio": 2.0, "shares": 40.0, "recorded_through": date(2025, 3, 1)}
    y = _splits(("2026-12-11", 2.0))
    # inside the window the Yahoo history is complete, so a lone 2:1 against a journal 2:1
    # reads as reflected (the old 2:1 would have been shown)
    assert sb.pending(basis, y, window_start=WINDOW_START).empty


def test_a_position_one_day_past_the_window_start_falls_back():
    basis = {"start": WINDOW_START + timedelta(days=1), "journal_ratio": 2.0, "shares": 40.0,
             "recorded_through": date(2025, 3, 1)}
    y = _splits(("2026-12-11", 2.0))
    assert list(sb.pending(basis, y, window_start=WINDOW_START)) == [2.0]


def test_a_position_starting_on_the_window_start_falls_back():
    basis = {"start": WINDOW_START, "journal_ratio": 2.0, "shares": 40.0, "recorded_through": date(2025, 3, 1)}
    y = _splits(("2026-12-11", 2.0))
    assert list(sb.pending(basis, y, window_start=WINDOW_START)) == [2.0]
    older = dict(basis, start=WINDOW_START - timedelta(days=1))
    assert list(sb.pending(older, y, window_start=WINDOW_START)) == [2.0]


def test_pending_without_a_window_start_is_unchanged():
    basis = {"start": date(2023, 6, 1), "journal_ratio": 2.0, "shares": 20.0,
             "recorded_through": date(2024, 6, 11)}
    assert sb.pending(basis, _splits(("2026-12-11", 2.0))).empty


def test_the_window_applies_to_injected_splits_too_and_the_cron_agrees(monkeypatch):
    j = _j(_buy("2023-06-01", 10.0, 400.0), _split_row("2024-06-11", 20.0, 200.0))
    y = _splits(("2026-12-11", 2.0))
    a, c = _both(monkeypatch, j, y, [("AAA", 20.0, 200.0, 100.0)])
    assert a == c == {"AAA"}


def test_a_young_position_inside_the_window_agrees_between_home_and_cron(monkeypatch):
    j = _j(_buy("2025-06-01", 20.0, 100.0), _split_row("2025-09-02", 40.0, 50.0))
    y = _splits(("2025-09-01", 2.0))
    a, c = _both(monkeypatch, j, y, [("AAA", 40.0, 50.0, 30.0)])
    assert a == c == set()


# ── holdings that disagree with the journal replay ───────────────────────────

def test_holdings_that_disagree_with_the_replay_use_the_date_rule():
    # a SPLIT row redated before the ex-date while the holdings were never adjusted: the
    # replay says 40 sh (split applied), the holdings still say 20 sh @ $100.
    j = _j(_buy("2026-10-01"), _split_row("2026-11-05", 40.0, 50.0))
    assert sb.by_ticker(j)["AAA"]["shares"] == pytest.approx(40.0)
    adj = _detect(j, YAHOO_2, 20.0, 100.0, 50.0)
    assert adj is not None and adj["adj_shares"] == pytest.approx(40.0)
    # the same split with agreeing holdings stays reflected
    assert _detect(j, YAHOO_2, 40.0, 50.0, 30.0) is None


def test_holdings_match_journal_helper_boundaries():
    b = {"shares": 20.0}
    assert sb.holdings_match_journal(20.0 + BROKER_DRIFT_SHARE_TOL, b)
    assert not sb.holdings_match_journal(20.0 + 2 * BROKER_DRIFT_SHARE_TOL, b)
    assert sb.holdings_match_journal(5.0, None)            # no basis: nothing to compare
    assert sb.holdings_match_journal("x", b)


# ── apply_guard ──────────────────────────────────────────────────────────────

FLAG = {"ticker": "AAA", "orig_shares": 20.0, "orig_avg_cost": 100.0, "split_date": EX}
HOLD = {"Ticker": "AAA", "Shares": 20.0, "Avg Cost ($)": 100.0}
BASIS = {"start": date(2026, 10, 1), "journal_ratio": 1.0, "shares": 20.0,
         "recorded_through": None}


def _snap(captured="2026-11-10T21:00:00+00:00", n=20.0, ok=True, ticker="AAA"):
    return {"positions": {ticker: n}, "all_accounts_ok": ok, "captured_at": captured,
            "account_ids": ["x"], "kinds": {}}


def _guard(flag=FLAG, hold=HOLD, basis=BASIS, snap=None, **kw):
    return sb.apply_guard(flag, hold, basis, snap, **kw)


def test_guard_clean_case_allows_apply_with_no_tick():
    assert _guard() == {"refuse": None, "tick": None}


def test_guard_a_unreadable_journal_refuses_and_says_what_to_do():
    g = _guard(journal_unreadable=True)
    assert g["refuse"] and "journal" in g["refuse"].lower() and "Try again" in g["refuse"]
    assert g["tick"] is None


def test_guard_a_wins_over_everything_else():
    g = _guard(hold=None, snap=_snap(), journal_unreadable=True)
    assert "journal" in g["refuse"].lower()


def test_guard_b_unreadable_holdings_have_their_own_text():
    g = _guard(hold=None)
    assert g["refuse"] == sb.REFUSE_UNREAD
    assert "couldn't be read" in g["refuse"] and "Try again" in g["refuse"]
    assert g["refuse"] != sb.REFUSE_STALE and g["tick"] is None


def test_guard_b_a_real_mismatch_keeps_the_stale_card_text():
    g = _guard(hold=dict(HOLD, Shares=25.0), basis=dict(BASIS, shares=25.0))
    assert g["refuse"] == sb.REFUSE_STALE
    assert "Holdings changed" in g["refuse"] and "Reload" in g["refuse"]


def test_guard_b_shares_at_exactly_the_tolerance_pass_and_past_it_refuse():
    ok = dict(HOLD, Shares=20.0 + BROKER_DRIFT_SHARE_TOL)
    assert _guard(hold=ok, basis=dict(BASIS, shares=ok["Shares"]))["refuse"] is None
    bad = dict(HOLD, Shares=20.0 + 2 * BROKER_DRIFT_SHARE_TOL)
    assert "Holdings changed" in _guard(hold=bad, basis=dict(BASIS, shares=bad["Shares"]))["refuse"]


def test_guard_b_cost_at_exactly_the_relative_tolerance_passes_and_past_it_refuses():
    ok = dict(HOLD, **{"Avg Cost ($)": 100.0 * (1 + SPLIT_PREVIEW_RATIO_REL_TOL)})
    assert _guard(hold=ok)["refuse"] is None
    bad = dict(HOLD, **{"Avg Cost ($)": 100.0 * (1 + 2 * SPLIT_PREVIEW_RATIO_REL_TOL)})
    assert "Holdings changed" in _guard(hold=bad)["refuse"]


def test_guard_b_unreadable_holdings_values_refuse():
    assert _guard(hold={"Ticker": "AAA", "Shares": "x", "Avg Cost ($)": 100.0})["refuse"] == sb.REFUSE_UNREAD
    assert _guard(hold={"Ticker": "AAA", "Shares": None, "Avg Cost ($)": 100.0})["refuse"] == sb.REFUSE_UNREAD


def test_guard_c_journal_shares_at_the_tolerance_pass_and_past_it_refuse():
    ok = dict(BASIS, shares=20.0 + BROKER_DRIFT_SHARE_TOL)
    assert _guard(basis=ok)["refuse"] is None
    g = _guard(basis=dict(BASIS, shares=22.0))
    assert g["refuse"] and "20 shares" in g["refuse"] and "22 shares" in g["refuse"]
    assert "drift" in g["refuse"]


def test_guard_c_is_skipped_when_the_ticker_has_no_journal_basis():
    assert _guard(basis=None)["refuse"] is None


def test_guard_d_a_matching_broker_count_after_the_split_needs_a_tick():
    g = _guard(snap=_snap())
    assert g["refuse"] is None
    assert "Robinhood showed 20 shares on Tue Nov 10" in g["tick"]
    assert "don't Apply" in g["tick"]


def test_guard_d_boundary_of_the_broker_share_match():
    assert _guard(snap=_snap(n=20.0 + BROKER_DRIFT_SHARE_TOL))["tick"]
    assert _guard(snap=_snap(n=20.0 + 2 * BROKER_DRIFT_SHARE_TOL))["tick"] is None


def test_guard_d_a_broker_count_already_doubled_gives_no_tick():
    assert _guard(snap=_snap(n=40.0))["tick"] is None


def test_guard_d_a_snapshot_the_evening_before_the_ex_date_is_not_used():
    # 23:30 ET on Mon 11-09 = 04:30 UTC on 11-10
    assert _guard(snap=_snap("2026-11-10T04:30:00+00:00"))["tick"] is None
    # 00:30 ET on Tue 11-10 = 05:30 UTC: on the ex-date, counts
    assert _guard(snap=_snap("2026-11-10T05:30:00+00:00"))["tick"]


def test_guard_d_a_snapshot_captured_on_a_saturday_counts_for_a_friday_split():
    flag = dict(FLAG, split_date=date(2026, 11, 13))             # Friday
    g = _guard(flag=flag, snap=_snap("2026-11-14T15:00:00+00:00"))   # Saturday
    assert g["tick"] and "Sat Nov 14" in g["tick"]


def test_guard_d_dst_end_night_dates_the_snapshot_by_et():
    flag = dict(FLAG, split_date=date(2026, 11, 1))              # the day DST ends
    # 23:30 EST on 11-01 = 04:30 UTC on 11-02: still 11-01 in New York -> counts
    assert _guard(flag=flag, snap=_snap("2026-11-02T04:30:00+00:00"))["tick"]
    # 23:59 EDT on 10-31 = 03:59 UTC on 11-01: still 10-31 -> before the split
    assert _guard(flag=flag, snap=_snap("2026-11-01T03:59:00+00:00"))["tick"] is None


def test_guard_d_none_partial_absent_or_unreadable_snapshots_give_no_tick():
    assert _guard(snap=None)["tick"] is None
    assert _guard(snap=_snap(ok=False))["tick"] is None
    assert _guard(snap=_snap(ticker="BBB"))["tick"] is None
    assert _guard(snap=_snap(captured=None))["tick"] is None
    assert _guard(snap=_snap(captured="garbage"))["tick"] is None
    assert _guard(snap={"positions": None, "all_accounts_ok": True})["tick"] is None
    assert _guard(snap="not a dict")["tick"] is None


def test_guard_a_refusal_never_carries_a_tick():
    g = _guard(snap=_snap(), basis=dict(BASIS, shares=22.0))
    assert g["refuse"] and g["tick"] is None


def test_guard_never_allows_apply_where_the_detector_says_reflected():
    # Where the ratio rule says "reflected" the detector raises no flag, so there is no
    # card to Apply. And a flag built against the journal-agreeing basis passes (c).
    for name, j in _PROPERTY_JOURNALS.items():
        basis = sb.by_ticker(j)["AAA"]
        for yn, y in _PROPERTY_YAHOO.items():
            if sb.pending(basis, y).empty:
                assert _detect(j, y, basis["shares"], 50.0, 30.0) is None, (name, yn)


def test_holdings_row_picks_the_ticker_or_none():
    df = pd.DataFrame([{"Ticker": "AAA", "Shares": 1.0, "Avg Cost ($)": 2.0},
                       {"Ticker": "BBB", "Shares": 3.0, "Avg Cost ($)": 4.0}])
    assert sb.holdings_row(df, " bbb ")["Shares"] == 3.0
    assert sb.holdings_row(df, "ZZZ") is None
    assert sb.holdings_row(None, "AAA") is None
    assert sb.holdings_row(pd.DataFrame(), "AAA") is None


# ── guard rails on the module itself ─────────────────────────────────────────

def test_the_module_defines_no_decision_threshold_of_its_own():
    import ast
    tree = ast.parse((_ROOT / "stock_analyzer" / "split_basis.py").read_text(encoding="utf-8"))
    nums = [n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, (int, float))
            and not isinstance(n.value, bool)]
    # 0 / 1 are identities; 9 is the rounding places of the boundary compare; 1e-6 is
    # db.py's flat test. The share-agreement floor lives in constants.py (owner 2026-12-14).
    assert set(nums) <= {0, 1, 9, 1e-6}, nums


def test_split_basis_is_a_gate_file():
    sys.path.insert(0, str(_ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/split_basis.py" in p._GATE_FILES

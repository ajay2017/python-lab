"""BuyWindowSplit 1c (one morning email), C1: `compute_watchlist_entries` returns
`still_ready` -- the email-eligible names that were ALSO Ready yesterday -- for the
"Still Ready since yesterday" line. Display only: it never sends, sizes or
captures. None (never []) whenever a suppressing check could not be read, because
"none are still Ready" cannot be known then.

Reuses the I/O-mocked harness of test_watchlist_entries_headless.py.
"""
from tests.test_watchlist_entries_headless import (
    _run_watchlist_entries, _wl_card, _prior_enter_now_df, _today_signals_df,
    _sold_today_df,
)


def _tickers(rows):
    return [r["ticker"] for r in rows]


def test_ticker_in_eligible_and_in_prior_is_still_ready_not_an_entry():
    r = _run_watchlist_entries(
        watchlist=["AAPL"], cards={"AAPL": _wl_card("AAPL", score=71.0)},
        prior_df=_prior_enter_now_df(["AAPL"]))
    assert r["entries"] == []
    assert r["still_ready"] == [{"ticker": "AAPL", "score": 71.0}]


def test_ticker_not_in_prior_is_an_entry_not_still_ready():
    r = _run_watchlist_entries(
        watchlist=["NVDA"], cards={"NVDA": _wl_card("NVDA")},
        prior_df=_prior_enter_now_df(["AAPL"]))
    assert _tickers(r["entries"]) == ["NVDA"]
    assert r["still_ready"] == []          # checked, none still Ready: [] not None


def test_a_mixed_day_splits_the_two_lists_with_no_overlap():
    r = _run_watchlist_entries(
        watchlist=["AAPL", "NVDA"],
        cards={"AAPL": _wl_card("AAPL"), "NVDA": _wl_card("NVDA")},
        prior_df=_prior_enter_now_df(["AAPL"]))
    assert _tickers(r["entries"]) == ["NVDA"]
    assert _tickers(r["still_ready"]) == ["AAPL"]


def test_still_ready_is_sorted_by_score_descending_then_ticker_missing_score_last():
    cards = {
        "BBB": _wl_card("BBB", score=70.0), "AAA": _wl_card("AAA", score=70.0),
        "CCC": _wl_card("CCC", score=80.0), "DDD": dict(_wl_card("DDD"), score=None),
    }
    r = _run_watchlist_entries(
        watchlist=list(cards), cards=cards, prior_df=_prior_enter_now_df(list(cards)))
    assert _tickers(r["still_ready"]) == ["CCC", "AAA", "BBB", "DDD"]


def test_prior_lookup_none_means_still_ready_is_none():
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=None)
    assert r["entries"] == []
    assert r["still_ready"] is None


def test_protective_lookup_failed_means_still_ready_is_none():
    r = _run_watchlist_entries(
        watchlist=["NVDA"], exit_signals_df=None, prior_df=_prior_enter_now_df(["NVDA"]))
    assert r["entries"] == []
    assert r["still_ready"] is None


def test_protective_lookup_raising_means_still_ready_is_none():
    r = _run_watchlist_entries(
        watchlist=["NVDA"], exit_signals_side_effect=RuntimeError("db down"),
        prior_df=_prior_enter_now_df(["NVDA"]))
    assert r["still_ready"] is None


def test_sold_today_unreadable_means_still_ready_is_none():
    r = _run_watchlist_entries(
        watchlist=["NVDA"], trades_df=None, prior_df=_prior_enter_now_df(["NVDA"]))
    assert r["entries"] == []
    assert r["still_ready"] is None


def test_empty_watchlist_is_an_empty_still_ready_list():
    r = _run_watchlist_entries(watchlist=())
    assert r["still_ready"] == []


def test_watchlist_and_holdings_outages_are_none_not_empty():
    assert _run_watchlist_entries(
        watchlist_side_effect=RuntimeError("boom"))["still_ready"] is None
    assert _run_watchlist_entries(
        holdings_side_effect=RuntimeError("boom"))["still_ready"] is None


def test_held_name_never_appears_in_still_ready():
    r = _run_watchlist_entries(
        watchlist=["AAPL"], held_rows=[{"Ticker": "AAPL", "Shares": 10, "Avg Cost ($)": 50.0}],
        cards={"AAPL": _wl_card("AAPL")}, prior_df=_prior_enter_now_df(["AAPL"]))
    assert r["still_ready"] == []


def test_scanner_go_name_never_appears_in_still_ready():
    r = _run_watchlist_entries(
        watchlist=["AAPL"], scanner_go_tickers={"AAPL"},
        prior_df=_prior_enter_now_df(["AAPL"]))
    assert r["still_ready"] == []


def test_protective_name_never_appears_in_still_ready():
    r = _run_watchlist_entries(
        watchlist=["AAPL"], exit_signals_df=_today_signals_df(["AAPL"], "EXIT"),
        prior_df=_prior_enter_now_df(["AAPL"]))
    assert r["still_ready"] == []


def test_sold_today_name_never_appears_in_still_ready():
    r = _run_watchlist_entries(
        watchlist=["AAPL"], trades_df=_sold_today_df(["AAPL"]),
        prior_df=_prior_enter_now_df(["AAPL"]))
    assert r["still_ready"] == []


def test_a_name_that_is_no_longer_enter_now_is_not_still_ready():
    r = _run_watchlist_entries(
        watchlist=["AAPL"], cards={"AAPL": _wl_card("AAPL", action="NEAR_ENTRY")},
        prior_df=_prior_enter_now_df(["AAPL"]))
    assert r["still_ready"] == []


def test_still_ready_does_not_change_the_capture_or_the_entries():
    """Measurement invariance: same capture rows with or without a prior set."""
    a = _run_watchlist_entries(watchlist=["AAPL", "NVDA"],
                               cards={"AAPL": _wl_card("AAPL"), "NVDA": _wl_card("NVDA")})
    b = _run_watchlist_entries(watchlist=["AAPL", "NVDA"],
                               cards={"AAPL": _wl_card("AAPL"), "NVDA": _wl_card("NVDA")},
                               prior_df=_prior_enter_now_df(["AAPL"]))
    assert a["_save_mock"].call_args[0][0] == b["_save_mock"].call_args[0][0]


def test_a_non_numeric_score_never_raises_and_still_ready_becomes_none_with_an_error():
    r = _run_watchlist_entries(
        watchlist=["AAPL", "NVDA"],
        cards={"AAPL": dict(_wl_card("AAPL"), score="n/a"), "NVDA": _wl_card("NVDA")},
        prior_df=_prior_enter_now_df(["AAPL", "NVDA"]))
    assert r["still_ready"] is None                    # could not be built: None, never []
    assert any(e.startswith("still-ready list failed (") for e in r["errors"])
    assert r["reason"] is None and r["entries"] == []  # nothing else is disturbed


def test_a_still_ready_build_failure_leaves_the_capture_and_entries_alone():
    ok = _run_watchlist_entries(
        watchlist=["AAPL", "NVDA"],
        cards={"AAPL": _wl_card("AAPL"), "NVDA": _wl_card("NVDA")},
        prior_df=_prior_enter_now_df(["AAPL"]))
    bad = _run_watchlist_entries(
        watchlist=["AAPL", "NVDA"],
        cards={"AAPL": dict(_wl_card("AAPL"), score="n/a"), "NVDA": _wl_card("NVDA")},
        prior_df=_prior_enter_now_df(["AAPL"]))
    assert _tickers(bad["entries"]) == _tickers(ok["entries"]) == ["NVDA"]

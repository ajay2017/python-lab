"""R7 C11 MacroGap leg 1: a sector-resolution CRASH on 📈 Analysis (the `except` around
`sector_fit.sector_gate_context`) is not "no sector label from the data provider". The
flag `sector_error` flows from the page's `error: True` context through
`analysis_entry_decision` -> `watchlist_ticker_ctx` -> `entry_check` -> `macro_sector_gate`
and the hold says "the sector couldn't be resolved"."""
import datetime

import pytest

from stock_analyzer import entry_eligibility as ee
from stock_analyzer import macro_sector_gate as msg

pytestmark = pytest.mark.fast

TODAY = datetime.date(2026, 11, 3)
NFP = "Non-Farm Payrolls (2026-11-06) — 3d away"
MAP = {"sectors": {"Financials"}, "reasons": {"Financials": NFP}}
FLAT = {"tone": "flat", "sp500_pct": -0.1, "available": True, "source": "live", "as_of": None}

NO_LABEL = "no sector label from the data provider"
UNRESOLVED = "the sector couldn't be resolved"


def test_default_wording_is_unchanged():
    d = msg.decide(None, MAP)
    assert d["state"] == "unknown" and NO_LABEL in d["reason"]
    assert msg.unknown_reason(None, NFP) == (
        f"sector unknown — {NO_LABEL}, so the macro-event check couldn't run while {NFP}")


def test_a_resolution_error_gets_its_own_wording():
    d = msg.decide(None, MAP, sector_error=True)
    assert d["state"] == "unknown"
    assert d["reason"] == (
        f"sector unknown — {UNRESOLVED}, so the macro-event check couldn't run while {NFP}")
    assert NO_LABEL not in d["reason"]


def test_the_error_flag_never_unblocks_or_changes_other_states():
    # a market-wide event still blocks
    allmap = {"sectors": {"__ALL__"}, "reasons": {"__ALL__": "FOMC"}}
    assert msg.decide(None, allmap, sector_error=True)["state"] == "blocked"
    # a resolved sector in the block set still blocks
    assert msg.decide("Financials", MAP, sector_error=True)["state"] == "blocked"
    # an unreadable calendar is still "unchecked"
    assert msg.decide(None, None, sector_error=True)["state"] == "unchecked"
    # nothing imminent and a plain None sector: nothing to hold
    assert msg.decide(None, {"sectors": set(), "reasons": {}}, sector_error=True)["state"] == "clear"


def test_an_etf_keeps_its_own_wording_even_with_the_flag():
    d = msg.decide(None, MAP, is_etf=True, sector_error=True)
    assert d["state"] == "unknown" and "an ETF has no single sector" in d["reason"]


def test_a_known_label_wins_over_the_flag():
    # the flag is only for "no sector could be produced"; a provider label that is
    # simply not on the map keeps its quoted wording
    d = msg.decide("Zoological Gardens", MAP, sector_error=True)
    assert d["state"] == "unknown" and "“Zoological Gardens”" in d["reason"]


def _entry(**kw):
    return ee.entry_check(
        bundle={}, tone_state=FLAT, sector=None, macro_map=MAP, news=None,
        earnings_days=None, **kw)


def test_entry_check_carries_the_flag_into_the_hold():
    held = _entry(sector_error=True)
    h = next(x for x in held["holds"] if x["check"] == "macro_unknown_sector")
    assert UNRESOLVED in h["reason"] and NO_LABEL not in h["reason"]
    plain = _entry()
    h2 = next(x for x in plain["holds"] if x["check"] == "macro_unknown_sector")
    assert NO_LABEL in h2["reason"]


def test_ticker_ctx_passes_the_flag_through_only_when_set():
    run = ee.watchlist_run_ctx(FLAT, [], TODAY, datetime.datetime(2026, 11, 3, 11, 0))
    base = ee.watchlist_ticker_ctx(run, sector=None, classified=False, news_items=[])
    assert base["sector_error"] is False
    err = ee.watchlist_ticker_ctx(run, sector=None, classified=False, news_items=[],
                                  sector_error=True)
    assert err["sector_error"] is True


def test_analysis_decision_end_to_end():
    run = {"tone_state": FLAT, "macro_map": MAP, "trades_read": True}
    common = dict(bundle={}, basis="equity", label="Strong Buy", held=False, run_ctx=run,
                  sector=None, classified=False, news_items=[], earnings=None, today=TODAY)
    d_err = ee.analysis_entry_decision(**common, sector_error=True)
    assert d_err["offer_size"] is False
    assert d_err["hold"]["check"] == "macro_unknown_sector"
    assert UNRESOLVED in d_err["reason_if_no_size"]
    d_plain = ee.analysis_entry_decision(**common)
    assert NO_LABEL in d_plain["reason_if_no_size"]

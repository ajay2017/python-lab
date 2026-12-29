"""R7 C11 AnalysisGateTileJournal: 📈 Analysis's Gate checks gain a "Journal" tile when the
trade journal couldn't be read (`trades_unread` hold) and a "Sold today" tile when the name
was sold today (`sold_today` hold), so the chips no longer read as if every check ran."""
import datetime

import pytest

from stock_analyzer import entry_eligibility as ee
from stock_analyzer import journal_read

pytestmark = pytest.mark.fast

TODAY = datetime.date(2026, 10, 16)
FLAT = {"tone": "flat", "sp500_pct": -0.1, "available": True, "source": "live", "as_of": None}
CLEAR_MAP = {"sectors": set(), "reasons": {}}
GOOD_NEWS = [{"title": "Fine quarter", "compound": 0.3}]
BASE_LABELS = ["Market tone", "Macro", "News", "Data fresh"]


def _decide(trades_read=None):
    run = {"tone_state": FLAT, "macro_map": CLEAR_MAP, "trades_read": trades_read}
    return ee.analysis_entry_decision(
        bundle={}, basis="equity", label="Strong Buy", held=False, run_ctx=run,
        sector="Technology", classified=True, news_items=GOOD_NEWS, earnings=None,
        today=TODAY)


def _tiles(decision, trend_state=None):
    return {t["label"]: t for t in ee.analysis_gate_tiles(decision, trend_state=trend_state)}


def test_a_readable_journal_adds_no_tile():
    for tr in (True, None):
        assert list(_tiles(_decide(trades_read=tr))) == BASE_LABELS


def test_an_unreadable_journal_adds_a_held_journal_tile():
    d = _decide(trades_read=False)
    assert d["hold"]["check"] == "trades_unread"
    tiles = _tiles(d)
    assert list(tiles) == BASE_LABELS + ["Journal"]
    assert tiles["Journal"] == {"label": "Journal", "state": False,
                                "detail": "couldn't be read"}
    # the other four chips are unchanged by the extra tile
    assert tiles["Data fresh"]["state"] is True


def test_a_name_sold_today_adds_a_held_sold_today_tile():
    d = journal_read.analysis_sold_today(_decide(trades_read=True), "abc")
    tiles = _tiles(d)
    assert list(tiles) == BASE_LABELS + ["Sold today"]
    t = tiles["Sold today"]
    assert t["state"] is False
    assert t["detail"] == d["hold"]["reason"] and "ABC" in t["detail"]


def test_the_trend_tile_keeps_its_place_and_the_journal_tiles_follow():
    trend = {"state": "clear", "label_text": "Rising"}
    labels = list(_tiles(_decide(trades_read=False), trend_state=trend))
    assert labels[:4] == BASE_LABELS and labels[4] == "Market trend"
    assert labels[-1] == "Journal" and len(labels) == 6


def test_a_crashed_check_shows_no_journal_or_sold_today_tile():
    d = ee.analysis_entry_decision(
        bundle={}, basis="equity", label="Strong Buy", held=False, run_ctx=None,
        sector="Technology", classified=True, news_items=GOOD_NEWS, earnings=None,
        today=TODAY)
    assert d["crashed"] is True
    # B3 C2 (review N5): a crashed check also reads "not checked" on the Stretch tile, last
    assert list(_tiles(d)) == BASE_LABELS + ["Stretch", "Own chart"]   # D1 C2: the own-chart tile is last
    assert "Journal" not in _tiles(d) and "Sold today" not in _tiles(d)


def test_a_decision_without_the_hold_never_gets_them_even_if_it_has_other_holds():
    d = _decide(trades_read=True)
    d = dict(d, holds=[{"check": "news", "reason": "x"}])
    assert "Journal" not in _tiles(d) and "Sold today" not in _tiles(d)


def test_malformed_holds_are_ignored_not_raised():
    d = dict(_decide(trades_read=True), holds=[None, "x", {"check": None}, {"reason": "r"}])
    assert list(_tiles(d)) == BASE_LABELS

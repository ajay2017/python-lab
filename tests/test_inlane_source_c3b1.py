"""BuyWindowSplit Part 2 C3b-1 (docs/plans/buy-window-part2-spec.md "C3b FINAL DESIGN", owner OQ2
2026-12-25): `entry_rr_hold.in_lane` puts a name in 🏠 Grow Today's lane through an allocation only
when the allocation came from Grow Today's own emails (`scan:morning` / `intraday`). An emailed
📋 Watchlist name (`scan:watchlist`) no longer escapes G-40 (entry stretch), the R:R leg or the
price-dispute hold, on any surface.

End to end, through the cron's card builder (`watchlist_card.build_card(..., grow_lane=in_lane(...))`;
the Watchlist page builds the same chain from the same `watchlist_ticker_ctx(grow_lane=...)`) and
through `buy_decision.decide`
(📈 Analysis / 🏠 Research). The unit boundaries of `in_lane` / `watchlist_emailed` are in
tests/test_entry_rr_hold.py; the `fundamentals_gap_text` branch is in tests/test_unverified_read.py.

No network, no DB, no live clock, no streamlit; app.py is never imported.
"""
import pytest

from stock_analyzer import buy_decision as bd
from stock_analyzer import entry_rr_hold as erh
from tests.test_buy_decision import (
    EPOCH, GOOD_NEWS, NOW as BD_NOW, TICKER as BD_TICKER, TODAY as BD_TODAY, _book,
    _bundle as _bd_bundle, _run, _sctx,
)
from tests.test_price_dispute_hold import DISPUTED_PREV
from tests.test_watchlist_card import TODAY, _bundle as _wc_bundle, _case, _new as _wc_new

pytestmark = pytest.mark.fast

WL_NAME = "ZQXV"                                   # the ticker the Watchlist card fixtures use
_REL = "2026-12-24T15:12:00+00:00"


def _budget(day, tickers=("OTHR",)):
    """Home's budget cache: Grow Today's list is known for `day` and the name is not in it."""
    return {"day": day.isoformat(), "grow_tickers": list(tickers), "per_ticker": {}}


def _allocs(ticker, source, released=False):
    row = {"shares": 3, "dollars": 300.0, "source": source}
    if released:
        row["released_at"] = _REL
    return {ticker: row}


def _wl_lane(source, *, released=False):
    """The lane read the Watchlist page / cron pass into `build_card`."""
    return erh.in_lane(WL_NAME, _budget(TODAY), _allocs(WL_NAME, source, released), TODAY)


# a name 4 ATRs above its 20-day average (calm frame: SMA20 100, ATR14 2): G-40 holds it
def _stretched_card(lane, **extra):
    data = _wc_bundle(current_price=108.0, entry_lo=104.0, entry_hi=110.0, stop=100.0,
                      targets={"base": 140.0})
    return _wc_new(_case(data=data, grow_lane=lane), **extra)


def _clear_card(lane, **extra):
    return _wc_new(_case(grow_lane=lane), **extra)


# ═══════════════════ G-40 on the Watchlist card path ═══════════════════
def test_the_stretched_name_is_held_when_the_watchlist_emailed_it():
    assert _wl_lane("scan:watchlist") is False
    card = _stretched_card(_wl_lane("scan:watchlist"))
    assert card["action"] == "ENTRY_HELD" and card["hold_kind"] == "stretch"


@pytest.mark.parametrize("source", ["scan:morning", "intraday"])
def test_the_stretched_name_is_still_exempt_when_grow_todays_own_email_sized_it(source):
    assert _wl_lane(source) is True
    card = _stretched_card(_wl_lane(source))
    assert card["action"] == "ENTER_NOW"


def test_the_stretched_name_is_held_when_the_source_cannot_be_read():
    lane = erh.in_lane(WL_NAME, _budget(TODAY), {WL_NAME: {"shares": 3}}, TODAY)
    assert lane is None
    assert _stretched_card(lane)["hold_kind"] == "stretch"


def test_a_released_allocation_of_any_source_never_exempts():
    for source in ("scan:morning", "intraday", "scan:watchlist"):
        lane = _wl_lane(source, released=True)
        assert lane is False
        assert _stretched_card(lane)["hold_kind"] == "stretch"


def test_an_unstretched_emailed_watchlist_name_is_unchanged():
    # the change only removes an exemption: a name that clears every check still enters
    assert _clear_card(_wl_lane("scan:watchlist"))["action"] == "ENTER_NOW"


# ═══════════════════ the price-dispute hold on the Watchlist card path ═══════════════════
def test_a_disputed_emailed_watchlist_name_is_held():
    lane = _wl_lane("scan:watchlist")
    card = _clear_card(lane, price_check=DISPUTED_PREV)
    assert card["action"] == "ENTRY_HELD" and card["hold_kind"] == "price_dispute"


def test_a_disputed_emailed_grow_pick_is_not_held_by_the_dispute_known_gap():
    # KNOWN GAP (XcheckGrowTodaySize, lane B, a C3b / C5 input): the price-dispute check exempts
    # Grow Today's lane (`grow_lane` True), and a name Grow Today's own email sized IS in that
    # lane, so its size stands while the two price sources disagree. This pins today's behaviour;
    # it is not a decision that a disputed Grow pick should be sized.
    lane = _wl_lane("scan:morning")
    assert lane is True
    card = _clear_card(lane, price_check=DISPUTED_PREV)
    assert card["action"] == "ENTER_NOW"
    assert card.get("hold_kind") != "price_dispute"


# ═══════════════════ the R:R leg and the dispute through buy_decision.decide ═══════════════════
def _bd_decide(book, *, bundle=None, **kw):
    return bd.decide(ticker=BD_TICKER, bundle=_bd_bundle() if bundle is None else bundle,
                     sctx=_sctx(), news_items=GOOD_NEWS, book=book, run=_run(),
                     today=BD_TODAY, now_et=BD_NOW, epoch=EPOCH, **kw)


def _bd_book(source, **over):
    return _book(budget=_budget(BD_TODAY), allocs=_allocs(BD_TICKER, source), **over)


def _poor_rr_bundle():
    return _bd_bundle(current_price=100.0, stop=90.0,
                      targets={"base": 112.0, "base_source": "analyst"})        # 1.2:1


def test_decide_applies_the_rr_leg_to_an_emailed_watchlist_name():
    d = _bd_decide(_bd_book("scan:watchlist"), bundle=_poor_rr_bundle())
    assert d["grow_lane"] is False and d["watchlist_emailed"] is True
    assert d["offer_size"] is False and d["hold"]["check"] == erh.CHECK_RR


def test_decide_keeps_the_rr_exemption_for_grow_todays_own_email():
    for source in ("scan:morning", "intraday"):
        d = _bd_decide(_bd_book(source), bundle=_poor_rr_bundle())
        assert d["grow_lane"] is True and d["watchlist_emailed"] is False
        assert d["offer_size"] is True


def test_decide_holds_a_disputed_emailed_watchlist_name_and_a_disputed_grow_pick():
    wl = _bd_decide(_bd_book("scan:watchlist"), price_check=DISPUTED_PREV)
    assert wl["offer_size"] is False and wl["hold"]["check"] == "price_dispute"
    # XcheckGrowTodaySize C3a closes the gap: a DISPUTED read on this surface is Grow Today's own
    # hold of the name, so its emailed pick is out of the lane and the check applies. An agreeing
    # (or unread) price keeps the exemption.
    grow = _bd_decide(_bd_book("scan:morning"), price_check=DISPUTED_PREV)
    assert grow["grow_lane"] is False and grow["offer_size"] is False
    assert grow["hold"]["check"] == "price_dispute"
    calm = _bd_decide(_bd_book("scan:morning"), price_check=None)
    assert calm["grow_lane"] is True
    assert not [h for h in calm["holds"] if h.get("check") == "price_dispute"]


def test_the_names_in_grow_todays_list_are_unaffected_by_a_watchlist_row():
    # in Grow's list AND emailed by the Watchlist: Grow's list still decides
    book = _book(budget=_budget(BD_TODAY, tickers=(BD_TICKER,)),
                 allocs=_allocs(BD_TICKER, "scan:watchlist"))
    d = _bd_decide(book, bundle=_poor_rr_bundle())
    assert d["grow_lane"] is True and d["watchlist_emailed"] is True
    assert d["offer_size"] is True

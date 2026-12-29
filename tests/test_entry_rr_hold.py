"""Batch 1e C1 (docs/plans/rr-leg-and-room.md; AnalysisEntryNoRrBar): the entry R:R leg in the
shared per-ticker buy decision.

* `entry_rr_hold.hold` / `apply` / `in_lane` / `tile` at their boundaries (the float-noise
  triple, 1.99 / 1.995, an unreadable R:R is a hold, never a pass, ETFs included).
* THROUGH `buy_decision.decide`: the leg runs after the portfolio-fit holds and before the
  correlated-group cap; Grow Today's lane decides its own names; a held name gets no leg.
* Time context: a lane cache from another ET day (weekend / Monday after a Friday build) is
  unknown, so the leg applies; an allocation emailed 09:45 and released 10:12 is not in lane.
* Pins: `DEFAULT_CHECKS` unchanged (Watchlist parity), no text with a dollar sign or a bold
  marker, the caption block in app.py is gone, the call sits between the two fit steps.

app.py is never imported by a test, so its wiring is pinned structurally.
"""
import ast
import datetime
import pathlib

import pytest

from stock_analyzer import analysis_fit_hold as afh
from stock_analyzer import buy_decision as bd
from stock_analyzer import entry_eligibility as ee
from stock_analyzer import entry_rr
from stock_analyzer import entry_rr_hold as erh
from stock_analyzer import group_cap, group_cap_surfaces
from stock_analyzer import trend_hold as th
from stock_analyzer.constants import RR_ENTRY_MIN, SECTOR_CEILING
from tests._ast_cache import shared_tree
from tests.test_buy_decision import (
    TICKER, TODAY, _book, _bundle, _decide, _etf_bundle, _run, _sctx,
)
from tests.test_trend_hold_a1 import HOLD_S

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = _ROOT / "app.py"
_BD_SRC = (_ROOT / "stock_analyzer" / "buy_decision.py").read_text(encoding="utf-8")


def _rr_bundle(rr=None, price=100.0, stop=90.0, target=None, base_source="analyst", **over):
    """A Buy bundle with an exact entry R:R: risk 10 at price 100, so target = 100 + 10 * rr."""
    if target is None and rr is not None and price is not None and stop is not None:
        target = price + (price - stop) * rr
    b = _bundle(current_price=price, stop=stop,
                targets={"base": target, "base_source": base_source})
    b.update(over)
    return b


def _hold_of(d, check):
    return next((h for h in d["holds"] if h["check"] == check), None)


# ═══════════════════ the boundary: float noise, 1.99, 1.995 ═══════════════════
def test_a_true_two_to_one_after_float_noise_is_sized():
    b = _bundle(current_price=384.25, stop=381.21,
                targets={"base": 390.33, "base_source": "analyst"})
    assert entry_rr.measure(384.25, 381.21, 390.33)["rr"] == 2.0     # canonical, not 1.99999...
    d = _decide(bundle=b)
    assert d["offer_size"] is True and d["hold"] is None
    assert erh.hold(b) is None


@pytest.mark.parametrize("rr, shown", [(1.99, "1.99"), (1.995, "1.99")])
def test_just_below_the_bar_is_held_and_never_reads_the_bar(rr, shown):
    d = _decide(bundle=_rr_bundle(rr))
    assert d["offer_size"] is False and d["entry_checked"] is True
    assert d["hold"]["check"] == erh.CHECK_RR
    assert f"{shown}:1" in d["hold"]["reason"] and "2.0:1" not in d["hold"]["reason"]
    assert d["reason_if_no_size"] == d["hold"]["reason"]
    assert d["hold"]["gate_value"] == pytest.approx(rr)


def test_at_the_bar_and_above_is_sized():
    for rr in (RR_ENTRY_MIN, 2.5, 6.0):
        assert _decide(bundle=_rr_bundle(rr))["offer_size"] is True, rr


def test_below_reason_and_clears_when_are_bare_conditions():
    h = erh.hold(_rr_bundle(1.2))
    assert h["reason"] == "the entry R:R is 1.2:1, below the 2:1 entry bar"
    # analyst target: a pullback price is offered; bare condition, no "$", no "when", no period
    assert h["clears_when"].startswith("the price is near ")
    assert h["clears_when"].endswith("where the entry R:R reaches 2:1")
    assert not h["clears_when"].endswith(".") and not h["clears_when"].lower().startswith("when")


def test_clears_when_without_a_pullback_price_names_the_bar_only():
    h = erh.hold(_rr_bundle(1.2, base_source="resistance"))     # the target moves with the price
    assert h["clears_when"] == "the entry R:R reaches 2:1"


# ═══════════════════ unreadable R:R is a hold, never a pass ═══════════════════
@pytest.mark.parametrize("b, why", [
    (_rr_bundle(target=None), "a price, target or stop was missing"),
    (_rr_bundle(2.5, stop=None), "a price, target or stop was missing"),
    (_rr_bundle(2.5, price=None), "a price, target or stop was missing"),
    (_rr_bundle(target=110.0, stop=100.0), "the stop isn't below today's price"),     # stop == price
    (_rr_bundle(target=110.0, stop=105.0), "the stop isn't below today's price"),     # stop > price
])
def test_an_unreadable_entry_rr_is_an_unread_hold(b, why):
    d = _decide(bundle=b)
    assert d["offer_size"] is False and d["hold"]["check"] == erh.CHECK_RR_UNREAD
    assert d["hold"]["reason"] == f"the entry R:R couldn't be measured ({why})"
    assert d["hold"]["clears_when"] == "a price, a stop below it and a target can be read"
    assert d["hold"]["gate_value"] is None


def test_a_bundle_with_no_targets_is_unread_never_a_pass():
    b = _bundle(current_price=100.0, stop=90.0, targets=None)
    assert _decide(bundle=b)["hold"]["check"] == erh.CHECK_RR_UNREAD


def test_a_target_at_or_below_the_price_is_a_no_upside_hold():
    for target in (100.0, 95.0):
        d = _decide(bundle=_rr_bundle(target=target))
        assert d["offer_size"] is False and d["hold"]["check"] == erh.CHECK_RR, target
        assert d["hold"]["reason"] == ("there is no upside to the base target at today's price, "
                                       "so the entry fails the 2:1 R:R bar")
        assert d["hold"]["clears_when"] == "the entry R:R reaches 2:1"
        assert d["hold"]["gate_value"] is None


# ═══════════════════ ETFs: both sides of the bar ═══════════════════
def _etf(rr):
    b = _etf_bundle()
    b.update(current_price=100.0, stop=90.0,
             targets={"base": 100.0 + 10.0 * rr, "base_source": "analyst"})
    return b


def test_an_etf_buy_meets_the_same_leg_both_sides():
    assert _decide(bundle=_etf(2.5))["offer_size"] is True
    d = _decide(bundle=_etf(1.4))
    assert d["offer_size"] is False and d["hold"]["check"] == erh.CHECK_RR
    assert "1.4:1" in d["hold"]["reason"]


# ═══════════════════ the lane (Grow Today decides its own names) ═══════════════════
def _budget(day=TODAY, tickers=(TICKER,)):
    return {"day": day.isoformat(), "grow_tickers": list(tickers), "per_ticker": {}}


# C3b-1 (OQ2): an unreleased allocation puts a name in Grow Today's lane only when its `source`
# is one of Grow Today's own emails, so the fixtures carry one (a sourceless row reads None).
_ALLOC = {"shares": 3, "created_at": "2026-12-21T14:45:00+00:00", "source": "scan:morning"}
_RELEASED = {"shares": 3, "created_at": "2026-12-21T14:45:00+00:00", "source": "scan:morning",
             "released_at": "2026-12-21T15:12:00+00:00"}


def _bad():
    return _rr_bundle(1.2)


def test_a_name_in_todays_grow_list_gets_no_leg():
    d = _decide(bundle=_bad(), book=_book(budget=_budget(), allocs=None))
    assert d["offer_size"] is True and d["hold"] is None
    assert not d["holds"]


def test_an_emailed_allocation_for_the_name_is_in_lane():
    # re-pinned (C3b-1, OQ2): the exemption holds for Grow Today's own emails only
    d = _decide(bundle=_bad(), book=_book(budget=None, allocs={TICKER: dict(_ALLOC)}))
    assert d["offer_size"] is True
    d = _decide(bundle=_bad(),
                book=_book(budget=None, allocs={TICKER: {**_ALLOC, "source": "intraday"}}))
    assert d["offer_size"] is True


def test_an_emailed_watchlist_allocation_is_not_in_lane_so_the_leg_applies():
    # OQ2: a scan:watchlist row no longer exempts the name from the R:R leg
    wl = {TICKER: {**_ALLOC, "source": "scan:watchlist"}}
    d = _decide(bundle=_bad(), book=_book(budget=_budget(tickers=("OTHR",)), allocs=wl))
    assert d["offer_size"] is False and d["hold"]["check"] == erh.CHECK_RR
    assert d["rr_in_lane"] is False and d["grow_lane"] is False
    assert d["watchlist_emailed"] is True
    # Grow's own email beside it is still exempt
    d = _decide(bundle=_bad(), book=_book(budget=_budget(tickers=("OTHR",)),
                                          allocs={TICKER: dict(_ALLOC)}))
    assert d["offer_size"] is True and d["watchlist_emailed"] is False


# ═══════════ C3b-1: in_lane by allocation source, watchlist_emailed ═══════════
def _row(source="scan:morning", released_at=None, **extra):
    r = {"shares": 3, "source": source, **extra}
    if released_at is not None:
        r["released_at"] = released_at
    return r


_REL_AT = "2026-12-21T15:12:00+00:00"
_OTHER = _budget(tickers=("OTHR",))          # the Grow list is known and the name is not in it


def test_the_grow_source_set_is_the_two_grow_emails():
    assert erh.GROW_ALLOC_SOURCES == frozenset({"scan:morning", "intraday"})
    assert erh.WATCHLIST_ALLOC_SOURCE == "scan:watchlist"
    # every source the allocation writer accepts is classified (grow, or the watchlist's)
    from stock_analyzer import db
    assert set(db._BUDGET_ALLOC_SOURCES) == (
        set(erh.GROW_ALLOC_SOURCES) | {erh.WATCHLIST_ALLOC_SOURCE})
    # C3b-1 review N2: the writer's kind -> source map lands each kind on the right side, and the
    # lane module spells the Watchlist label the same way (the label is copied in three places)
    from stock_analyzer import headless_alert_engine as hae
    from stock_analyzer import watchlist_lane
    assert hae._BUDGET_SOURCE["pick"] in erh.GROW_ALLOC_SOURCES
    assert hae._BUDGET_SOURCE["intraday"] in erh.GROW_ALLOC_SOURCES
    assert hae._BUDGET_SOURCE["entry"] == erh.WATCHLIST_ALLOC_SOURCE
    assert watchlist_lane.WATCHLIST_SOURCE == erh.WATCHLIST_ALLOC_SOURCE


@pytest.mark.parametrize("source, want", [
    ("scan:morning", True), ("intraday", True),
    ("scan:watchlist", False),                    # the Grow list is known: read, in neither
    ("  scan:morning  ", True), ("\tintraday\n", True), ("  scan:watchlist ", False),
])
def test_in_lane_by_unreleased_source(source, want):
    assert erh.in_lane(TICKER, _OTHER, {TICKER: _row(source)}, TODAY) is want


@pytest.mark.parametrize("source", [None, "", "   ", "weird", "Scan:Morning", "INTRADAY", 5, ["x"]])
def test_in_lane_unknown_source_fails_closed_unless_grow_has_the_name(source):
    row = {"shares": 3, "released_at": None, "source": source}
    assert erh.in_lane(TICKER, _OTHER, {TICKER: dict(row)}, TODAY) is None
    assert erh.in_lane(TICKER, None, {TICKER: dict(row)}, TODAY) is None
    # a sourceless row with no `source` key at all reads the same
    assert erh.in_lane(TICKER, _OTHER, {TICKER: {"shares": 3}}, TODAY) is None
    # the Grow list already put it in lane: True
    assert erh.in_lane(TICKER, _budget(), {TICKER: dict(row)}, TODAY) is True


def test_in_lane_a_watchlist_row_reads_like_no_row():
    wl = {TICKER: _row("scan:watchlist")}
    assert erh.in_lane(TICKER, _OTHER, wl, TODAY) is erh.in_lane(TICKER, _OTHER, {}, TODAY) is False
    # allocations read but the Grow list not read for today: unknown, as with no row
    assert erh.in_lane(TICKER, None, wl, TODAY) is erh.in_lane(TICKER, None, {}, TODAY) is None
    # in today's Grow list AND emailed by the Watchlist: Grow's list still decides
    assert erh.in_lane(TICKER, _budget(), wl, TODAY) is True


@pytest.mark.parametrize("source", ["scan:morning", "intraday", "scan:watchlist", None, "weird"])
def test_in_lane_a_released_row_of_any_source_is_not_in_lane(source):
    rel = {TICKER: _row(source, released_at=_REL_AT)}
    assert erh.in_lane(TICKER, _OTHER, rel, TODAY) is False
    assert erh.in_lane(TICKER, None, rel, TODAY) is None
    assert erh.in_lane(TICKER, _budget(), rel, TODAY) is True      # only the Grow list


def test_in_lane_an_unknown_row_beside_a_grow_row_is_in_lane_and_a_bad_row_is_none():
    # duplicate keys differing in case: a Grow-sourced row wins over an unreadable-source one
    both = {TICKER: _row("weird"), TICKER.lower(): _row("scan:morning")}
    assert erh.in_lane(TICKER, _OTHER, both, TODAY) is True
    assert erh.in_lane(TICKER, _OTHER, {TICKER: "garbage"}, TODAY) is None


@pytest.mark.parametrize("allocs, want", [
    ({TICKER: _row("scan:watchlist")}, True),
    ({TICKER.lower(): _row(" scan:watchlist ")}, True),
    ({" newt ": _row("scan:watchlist")}, True),
    ({TICKER: _row("scan:morning")}, False),
    ({TICKER: _row("intraday")}, False),
    ({TICKER: _row(None)}, False),
    ({TICKER: _row("scan:watchlist", released_at=_REL_AT)}, False),    # released
    ({"OTHR": _row("scan:watchlist")}, False),                          # another name
    ({}, False),
    ({TICKER: _row("Scan:Watchlist")}, False),                          # exact label only
])
def test_watchlist_emailed_readable_allocs(allocs, want):
    assert erh.watchlist_emailed(TICKER, allocs) is want


@pytest.mark.parametrize("allocs", [None, "junk", 5, [], [("NEWT", {})], object()])
def test_watchlist_emailed_unreadable_allocs_is_none(allocs):
    assert erh.watchlist_emailed(TICKER, allocs) is None


def test_watchlist_emailed_a_non_dict_row_is_none_and_it_never_raises():
    assert erh.watchlist_emailed(TICKER, {TICKER: "garbage"}) is None
    assert erh.watchlist_emailed(TICKER, {TICKER: None}) is None
    assert erh.watchlist_emailed(object(), {TICKER: _row("scan:watchlist")}) is False
    assert erh.watchlist_emailed(TICKER, {TICKER: {"source": "scan:watchlist",
                                                    "released_at": ""}}) is True   # falsy = open


def test_decide_carries_watchlist_emailed_and_none_on_a_crash(monkeypatch):
    wl = {TICKER: _row("scan:watchlist")}
    assert _decide(bundle=_bad(), book=_book(allocs=wl))["watchlist_emailed"] is True
    assert _decide(bundle=_bad(), book=_book(allocs={}))["watchlist_emailed"] is False
    assert _decide(bundle=_bad(), book=_book(allocs=None))["watchlist_emailed"] is None
    assert _decide(bundle=_bad(), book=_book())["watchlist_emailed"] is None   # no allocs key
    # a held name carries it too (the page reads it only when the verdict is withheld)
    assert _decide(bundle=_bad(), book=_book(held_set={TICKER}, allocs=wl))[
        "watchlist_emailed"] is True
    # a crash: fail-closed dict, watchlist_emailed None
    monkeypatch.setattr(bd.entry_rr_hold, "in_lane",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    crashed = _decide(bundle=_bad(), book=_book(allocs=wl))
    assert crashed["decide_crashed"] is True and crashed["watchlist_emailed"] is None
    assert crashed["grow_lane"] is None


def test_a_released_allocation_is_not_in_lane_so_the_leg_applies():
    # emailed 09:45, "Not buying today" released at 10:12
    d = _decide(bundle=_bad(), book=_book(budget=None, allocs={TICKER: dict(_RELEASED)}))
    assert d["offer_size"] is False and d["hold"]["check"] == erh.CHECK_RR
    assert erh.in_lane(TICKER, _budget(tickers=("OTHR",)), {TICKER: dict(_RELEASED)},
                       TODAY) is False


@pytest.mark.parametrize("budget", [
    _budget(day=datetime.date(2026, 12, 18)),          # built Friday, read Monday
    _budget(day=datetime.date(2026, 12, 20)),          # yesterday (a Sunday)
    None, "offline", {"day": TODAY.isoformat()},       # offline / no list
    {"day": TODAY.isoformat(), "grow_tickers": [TICKER], "per_ticker": None},
])
def test_a_lane_that_cannot_be_read_for_today_applies_the_leg(budget):
    d = _decide(bundle=_bad(), book=_book(budget=budget, allocs=None))
    assert d["offer_size"] is False and d["hold"]["check"] == erh.CHECK_RR


def test_weekend_visit_with_fridays_cache_is_unknown_and_applies():
    sat = datetime.date(2026, 12, 19)
    assert erh.in_lane(TICKER, _budget(day=datetime.date(2026, 12, 18)), None, sat) is None
    assert erh.in_lane(TICKER, _budget(day=datetime.date(2026, 12, 18)), {}, sat) is None
    assert erh.in_lane(TICKER, _budget(day=datetime.date(2026, 12, 18)), None, TODAY) is None


def test_book_without_budget_or_allocs_keys_applies_the_leg():
    b = _book()
    assert "budget" not in b and "allocs" not in b
    assert _decide(bundle=_bad(), book=b)["hold"]["check"] == erh.CHECK_RR


def test_allocs_unknown_and_grow_known_but_name_absent_applies_the_leg():
    assert erh.in_lane(TICKER, _budget(tickers=("OTHR",)), None, TODAY) is None
    d = _decide(bundle=_bad(), book=_book(budget=_budget(tickers=("OTHR",)), allocs=None))
    assert d["hold"]["check"] == erh.CHECK_RR


def test_both_known_and_in_neither_is_out_of_lane():
    assert erh.in_lane(TICKER, _budget(tickers=("OTHR",)), {"OTHR": dict(_ALLOC)}, TODAY) is False
    d = _decide(bundle=_bad(),
                book=_book(budget=_budget(tickers=("OTHR",)), allocs={"OTHR": dict(_ALLOC)}))
    assert d["hold"]["check"] == erh.CHECK_RR


def test_in_lane_is_case_insensitive_and_never_raises():
    assert erh.in_lane(" newt ", _budget(tickers=("newt",)), None, TODAY) is True
    assert erh.in_lane(TICKER, None, {"newt": dict(_ALLOC)}, TODAY) is True
    for bad in (object(), 7, [1], "x"):
        assert erh.in_lane(TICKER, bad, bad, TODAY) is None
    assert erh.in_lane(TICKER, None, {TICKER: "garbage"}, TODAY) is None


def test_a_lane_name_with_an_unreadable_r_r_is_still_in_lane():
    b = _rr_bundle(target=None)
    assert _decide(bundle=b, book=_book(budget=_budget()))["offer_size"] is True


# ═══════════════════ held names, trend, group order ═══════════════════
def test_a_held_buy_below_the_bar_gets_no_rr_hold_and_a_grey_tile():
    book = _book(held_set={TICKER})
    d = _decide(bundle=_bad(), book=book)
    assert not any(h.get("check") in (erh.CHECK_RR, erh.CHECK_RR_UNREAD, erh.CHECK_RR_FAILED)
                   for h in (d.get("holds") or []))
    t = erh.tile(d, entry_rr.from_bundle(_bad()), held=d["held"])
    assert t["text"] == "1.2:1" and t["help"].startswith("A fact:")
    assert "tone" not in t


def test_the_trend_stays_the_binding_hold_and_the_rr_hold_joins_also():
    d = _decide(bundle=_bad(), run=_run(trend=HOLD_S))
    assert d["hold"]["check"] == th.CHECK_TREND
    assert [h["check"] for h in d["holds"]] == [th.CHECK_TREND, erh.CHECK_RR]
    assert d["offer_size"] is False
    banner = ee.analysis_hold_banner(d, trend_state=HOLD_S)
    assert "Also: the entry R:R is 1.2:1, below the 2:1 entry bar" in banner["body"]


def test_the_rr_reason_is_listed_after_a_fit_hold_when_both_hold():
    d = _decide(bundle=_bad(), sctx=_sctx(weight=SECTOR_CEILING))
    assert d["hold"]["check"] == "fit_sector"
    assert [h["check"] for h in d["holds"]] == ["fit_sector", erh.CHECK_RR]


def test_rr_held_name_never_reaches_the_group_correlation_step(monkeypatch):
    calls = []
    monkeypatch.setattr(group_cap_surfaces, "decide_for",
                        lambda *a, **k: calls.append(a) or {"decision": group_cap.CLEAR})
    d = _decide(bundle=_bad(), book=_book(group_read={"x": 1}))
    assert d["hold"]["check"] == erh.CHECK_RR and calls == []


def test_a_name_in_lane_still_runs_the_group_step(monkeypatch):
    calls = []
    monkeypatch.setattr(group_cap_surfaces, "decide_for",
                        lambda *a, **k: calls.append(a) or {"decision": group_cap.CLEAR})
    d = _decide(bundle=_bad(), book=_book(group_read={"x": 1}, budget=_budget()))
    assert d["offer_size"] is True and len(calls) == 1


def test_the_group_step_still_runs_for_a_clear_rr(monkeypatch):
    calls = []
    monkeypatch.setattr(group_cap_surfaces, "decide_for",
                        lambda *a, **k: calls.append(a) or {"decision": group_cap.CLEAR})
    d = _decide(bundle=_rr_bundle(2.5), book=_book(group_read={"x": 1}))
    assert d["offer_size"] is True and len(calls) == 1


def test_entry_zone_is_dashed_when_the_rr_holds_the_size():
    d = _decide(bundle=_bad())
    assert bd.show_entry_zone(d["basis"], d["label"], d["held"], d["offer_size"]) is False
    ok = _decide(bundle=_rr_bundle(2.5))
    assert bd.show_entry_zone(ok["basis"], ok["label"], ok["held"], ok["offer_size"]) is True


# ═══════════════════ apply(): fail closed, no mutation ═══════════════════
def _checked(**over):
    d = {"offer_size": True, "hold": None, "holds": [], "unchecked": [], "passed": [],
         "reason_if_no_size": None, "entry_checked": True}
    d.update(over)
    return d


def test_apply_withholds_when_the_measure_raises(monkeypatch):
    monkeypatch.setattr(entry_rr, "from_bundle",
                        lambda b: (_ for _ in ()).throw(RuntimeError("boom")))
    out = erh.apply(_checked(), ticker=TICKER, bundle=_bundle(), lane=None)
    assert out["offer_size"] is False and out["hold"]["check"] == erh.CHECK_RR_FAILED
    assert out["hold"]["reason"] == "the entry R:R check couldn't run"
    assert out["hold"]["clears_when"] == "the page reloads"


def test_apply_through_decide_withholds_when_the_measure_raises(monkeypatch):
    monkeypatch.setattr(entry_rr, "from_bundle",
                        lambda b: (_ for _ in ()).throw(RuntimeError("boom")))
    d = _decide(bundle=_bundle())
    assert d["offer_size"] is False and d["hold"]["check"] == erh.CHECK_RR_FAILED


def test_apply_is_a_noop_unless_the_entry_was_checked():
    for dec in (_checked(entry_checked=False), {"offer_size": False, "entry_checked": None},
                {"offer_size": True}):
        out = erh.apply(dec, ticker=TICKER, bundle=_bad(), lane=None)
        assert out == dec and out is not dec
    assert erh.apply(None, ticker=TICKER, bundle=_bad(), lane=None) is None


def test_apply_with_lane_true_returns_a_copy_changed_only_by_the_lane_stamp():
    dec = _checked()
    out = erh.apply(dec, ticker=TICKER, bundle=_bad(), lane=True)
    assert out is not dec and out.pop("rr_in_lane") is True and out == dec


@pytest.mark.parametrize("lane", [True, False, None])
def test_apply_stamps_the_lane_it_used(lane):
    out = erh.apply(_checked(), ticker=TICKER, bundle=_rr_bundle(2.5), lane=lane)
    assert "rr_in_lane" in out and out["rr_in_lane"] is lane
    # not stamped when the entry wasn't checked
    assert "rr_in_lane" not in erh.apply(_checked(entry_checked=False), ticker=TICKER,
                                      bundle=_bad(), lane=lane)


@pytest.mark.parametrize("budget, allocs, want", [
    (_budget(), None, True),                                   # in today's Grow Today list
    (None, {TICKER: dict(_ALLOC)}, True),                      # a live emailed allocation
    (_budget(tickers=("OTHR",)), {"OTHR": dict(_ALLOC)}, False),
    (None, None, None),                                        # nothing readable
])
def test_decide_stamps_the_lane_on_the_decision(budget, allocs, want):
    d = _decide(bundle=_bad(), book=_book(budget=budget, allocs=allocs))
    assert d["rr_in_lane"] is want
    assert "rr_in_lane" not in _decide(bundle=_bad(), book=_book(held_set={TICKER}))


def test_apply_never_mutates_its_input():
    dec = _checked(holds=[{"check": "tone"}], offer_size=False, hold={"check": "tone"})
    snap = {k: (list(v) if isinstance(v, list) else v) for k, v in dec.items()}
    out = erh.apply(dec, ticker=TICKER, bundle=_bad(), lane=None)
    assert dec == snap and out["holds"] is not dec["holds"]
    assert [h["check"] for h in out["holds"]] == ["tone", "rr"]


# ═══════════════════ tile ═══════════════════
def test_tile_states():
    bad_m = entry_rr.from_bundle(_bad())
    ok_m = entry_rr.from_bundle(_rr_bundle(2.5))
    held_d = _decide(bundle=_bad())
    assert erh.tile(held_d, bad_m, held=False) == {
        "text": "1.2:1", "help": "Held: the entry R:R is below the 2:1 entry bar."}
    assert erh.tile(_decide(bundle=_rr_bundle(2.5)), ok_m, held=False) == {
        "text": "2.5:1", "help": "Clears the 2:1 entry bar."}
    lane_d = _decide(bundle=_bad(), book=_book(budget=_budget()))
    lane_t = erh.tile(lane_d, bad_m, held=False)
    assert lane_t["help"] == "A fact: Grow Today decides this name's buy."
    held_t = erh.tile(held_d, bad_m, held=True)
    assert held_t["help"] == "A fact: a held name's add is Grow Today's call."
    unread = _decide(bundle=_rr_bundle(target=None))
    t = erh.tile(unread, entry_rr.from_bundle(_rr_bundle(target=None)), held=False)
    assert t["text"] == "N/A" and "couldn't be measured" in t["help"]


def test_tile_never_raises_and_a_decision_the_leg_never_ran_on_has_no_help():
    for bad in (None, 7, "x", object()):
        assert set(erh.tile(bad, bad, held=False)) == {"text", "help"}
    t = erh.tile({"holds": []}, {"rr": 1.2, "state": "ok"}, held=False)
    assert t == {"text": "1.2:1", "help": ""}


def test_the_tile_ratio_matches_the_hold_reason():
    d = _decide(bundle=_rr_bundle(1.995))
    t = erh.tile(d, entry_rr.from_bundle(_rr_bundle(1.995)), held=False)
    assert t["text"] == "1.99:1" and "1.99:1" in d["hold"]["reason"]


# ═══════════════════ pins ═══════════════════
def test_default_checks_are_unchanged_for_watchlist_parity():
    # XcheckBuyHold C1: `check_price_dispute` is appended last (the shared price-dispute hold);
    # every earlier check keeps its place, so Watchlist / Analysis parity is unchanged.
    # EtfBuyBarSplit C2b: the two fund checks join (fund_bar after stale, fund_up_day after
    # tone); both return None for a non-fund, so every stock's run is unchanged.
    # D1 C2: `check_deterioration` (the own-chart hold, G-42) joins after check_stretch, before the
    # price-dispute abstention; every earlier check keeps its place.
    assert tuple(f.__name__ for f in ee.DEFAULT_CHECKS) == (
        "check_stale", "check_fund_bar", "check_tone", "check_fund_up_day", "check_macro",
        "check_news", "check_earnings", "check_journal", "check_trend", "check_stretch",
        "check_deterioration", "check_price_dispute")


def test_analysis_shares_labels_name_the_three_checks():
    for check, label in ((erh.CHECK_RR, "— (on hold: entry R:R below the 2:1 bar)"),
                         (erh.CHECK_RR_UNREAD, "— (on hold: entry R:R couldn't be measured)"),
                         (erh.CHECK_RR_FAILED, "— (on hold: entry R:R check couldn't run)")):
        assert ee.analysis_shares_label({"hold": {"check": check}}) == label


def test_no_text_has_a_dollar_sign_or_a_bold_marker():
    texts = []
    for b in (_rr_bundle(1.2), _rr_bundle(1.995), _rr_bundle(target=None),
              _rr_bundle(target=90.0), _rr_bundle(target=110.0, stop=100.0),
              _rr_bundle(1.2, base_source="resistance")):
        h = erh.hold(b)
        texts += [h["reason"], h["clears_when"]]
        texts.append(erh.tile(_decide(bundle=b), entry_rr.from_bundle(b), held=False)["help"])
    texts += [erh._failed()["reason"], erh._failed()["clears_when"]]
    texts += [v for k, v in vars(erh).items() if k.startswith("_TILE_HELP")]
    assert texts and all("$" not in t and "**" not in t for t in texts)


def test_the_module_is_pure_and_a_gate_file():
    import sys
    src = (_ROOT / "stock_analyzer" / "entry_rr_hold.py").read_text(encoding="utf-8")
    mods = set()
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.Import):
            mods |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module:
            mods.add(n.module.split(".")[0])
    assert "streamlit" not in mods
    sys.path.insert(0, str(_ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/entry_rr_hold.py" in p._GATE_FILES


def test_decide_calls_the_rr_leg_between_the_fit_hold_and_the_group_cap():
    a = _BD_SRC.index("analysis_fit_hold.apply(")
    r = _BD_SRC.index("entry_rr_hold.apply(")
    g = _BD_SRC.index("analysis_fit_hold.apply_group(")
    assert a < r < g
    assert _BD_SRC.count("entry_rr_hold.apply(") == 1
    leg = _BD_SRC[r:g]
    # B3: the lane is read ONCE, before the entry check, and shared by the stretch check
    # and this leg, so the two can never disagree on whether it is Grow Today's name.
    assert "lane=_lane" in leg
    # XcheckGrowTodaySize C3a: a second read (`_lane_plain`, the lane with no price_held) only tells a
    # name the surface's own DISPUTED read took out of the lane; the first is the shared `_lane`
    assert _BD_SRC.count("entry_rr_hold.in_lane(") == 2
    assert _BD_SRC.count("_lane = entry_rr_hold.in_lane(") == 1
    i = _BD_SRC.index("entry_rr_hold.in_lane(")
    assert i < _BD_SRC.index("analysis_entry_decision(") < a
    lane_line = _BD_SRC[i:i + 260]
    assert "_lane_budget" in lane_line and 'book.get("allocs")' in lane_line
    assert "today" in lane_line
    # A6 C9a-2: the budget handed to in_lane is wrapped by lane_budget (memo + epoch gate)
    j = _BD_SRC.index("entry_rr_hold.lane_budget(")
    assert j < i
    wrap = _BD_SRC[j:i]
    assert 'book.get("budget")' in wrap and 'book.get("memo")' in wrap


def test_app_has_no_weak_entry_caption_and_reads_the_tile():
    src = _APP.read_text(encoding="utf-8")
    assert "your judgment call" not in src and "weak entry here" not in src
    assert "entry_rr_hold.tile(" in src


def test_buy_book_inputs_returns_budget_and_allocs():
    src = _APP.read_text(encoding="utf-8")
    i = src.index("def _buy_book_inputs() -> dict:")
    j = src.index("def _buy_check_run_ctx(need_ctx, pdf) -> dict:")
    body = src[i:j]
    assert '"budget": _get_or_offline(st.session_state, "_new_position_budget_cache")' in body
    assert '"allocs": _budget_strict_allocations()' in body
    assert body.count("_budget_strict_allocations()") == 1


def test_grow_today_card_note_has_no_disclaimer_tail():
    src = (_ROOT / "stock_analyzer" / "grow_rr_note.py").read_text(encoding="utf-8")
    assert "doesn't enforce" not in src and "TAIL" not in src
    assert "Watchlist and" not in src


def test_app_calls_decide_once_per_page_and_the_leg_is_not_called_from_app():
    tree = shared_tree(_APP)
    leg_calls = [n for n in ast.walk(tree)
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                 and n.func.attr == "apply" and isinstance(n.func.value, ast.Name)
                 and n.func.value.id == "entry_rr_hold"]
    assert leg_calls == []          # the decision is made in buy_decision.decide only


# ═══════════════════ the banner's "same check" sentence (Opus review B1) ═══════════════════
def _banner(d, **kw):
    return ee.analysis_hold_banner(d, **kw)


def test_an_etf_held_by_the_rr_leg_states_no_same_check_sentence():
    d = _decide(bundle=_etf(1.4))
    assert d["hold"]["check"] == erh.CHECK_RR and d["hold"]["same_check"] is None
    body = _banner(d)["body"]
    assert "Watchlist" not in body and "Grow Today applies" not in body
    assert "applies the same check" not in body
    assert body.startswith("The verdict stands on its own numbers; no size is offered today.")
    assert " Clears when: the price is near " in body and body.endswith("reaches 2:1.")


def test_every_etf_rr_hold_kind_carries_the_no_same_check_key(monkeypatch):
    for b in (_etf(1.4), _etf_no_target(), _etf_no_upside()):
        h = erh.apply(_checked(), ticker=TICKER, bundle=b, lane=None)["hold"]
        assert h["check"] in (erh.CHECK_RR, erh.CHECK_RR_UNREAD) and h["same_check"] is None
    monkeypatch.setattr(entry_rr, "from_bundle",
                        lambda b: (_ for _ in ()).throw(RuntimeError("boom")))
    h = erh.apply(_checked(), ticker=TICKER, bundle=_etf(1.4), lane=None)["hold"]
    assert h["check"] == erh.CHECK_RR_FAILED and h["same_check"] is None


def _etf_no_target():
    b = _etf(2.5)
    b["targets"] = None
    return b


def _etf_no_upside():
    b = _etf(2.5)
    b["targets"] = {"base": 95.0, "base_source": "analyst"}
    return b


def test_a_stock_rr_hold_keeps_the_watchlist_sentence():
    d = _decide(bundle=_bad())
    assert "same_check" not in d["hold"]
    assert ("The verdict stands on its own numbers; no size is offered today. "
            "📋 Watchlist applies the same check.") in _banner(d)["body"]


def test_the_banner_reads_a_present_same_check_key_as_given():
    base = {"offer_size": False, "entry_checked": True,
            "hold": {"check": "x", "reason": "r", "same_check": "Custom."}}
    assert "no size is offered today. Custom." in _banner(base)["body"]
    for blank in (None, ""):
        h = dict(base["hold"], same_check=blank)
        body = _banner(dict(base, hold=h))["body"]
        assert body == "The verdict stands on its own numbers; no size is offered today."
    nokey = {"offer_size": False, "entry_checked": True, "hold": {"check": "x", "reason": "r"}}
    assert "📋 Watchlist applies the same check." in _banner(nokey)["body"]


def test_fit_hold_banners_are_unchanged():
    stock = _decide(sctx=_sctx(weight=SECTOR_CEILING))
    assert stock["hold"]["check"] == "fit_sector"
    assert _banner(stock)["body"].startswith(
        "The verdict stands on its own numbers; no size is offered today. "
        "📋 Watchlist applies the same check.")
    from stock_analyzer.constants import PORTFOLIO_BETA_CEILING, TICKER_BETA_CRITICAL
    from tests.test_buy_decision import READY
    etf = _etf(2.5)
    etf["risk_metrics"] = {"beta": TICKER_BETA_CRITICAL + 0.01}
    d = _decide(bundle=etf, book=_book(beta_fit={
        "portfolio_beta": PORTFOLIO_BETA_CEILING + 0.01, "fit_state": READY}))
    assert d["hold"]["check"] == "fit_beta"
    assert _banner(d)["body"].startswith(
        "The verdict stands on its own numbers; no size is offered today. "
        "🏠 Grow Today applies the same check to fund picks.")


# ═══════════════════ app.py wiring pins (Opus review N1 / N2 / N6 / N9) ═══════════════════
def test_app_reads_the_lane_stamp_and_never_re_derives_it():
    src = _APP.read_text(encoding="utf-8")
    # B3: app.py derives the lane only where no decide() runs: the 📋 Watchlist card loop
    # and the redeploy check. The 📈 Analysis path still reads decide()'s stamp.
    # + (C3b-4) Home's Watchlist lane builder, which derives the lane for each lane card it builds
    # + (XcheckGrowTodaySize C3b) the Watchlist loop re-derives the lane once after its own price
    # read (a lane name whose own read is DISPUTED leaves the lane)
    # C4c-0: the page's, Home lane builder's and re-check reads moved into `watchlist_card.build_checked`
    # (one builder for the page and Home's lane), so app.py derives the lane only in the redeploy check
    assert src.count("entry_rr_hold.in_lane(") == 1
    rb = src.index("def _redeploy_buy_check(")
    rb_end = src.index("\ndef ", rb + 1)
    assert src.count("entry_rr_hold.in_lane(", rb, rb_end) == 1
    # XcheckBuyHold C2: the card's lane is derived from `in_lane` (in `build_checked`, bound to `lane`
    # and, after its own price read, `lane2`), and the ticker context that follows is handed that stamp.
    card_src = (_ROOT / "stock_analyzer" / "watchlist_card.py").read_text(encoding="utf-8")
    assert card_src.count("entry_rr_hold.in_lane(") == 2
    assert "lane = entry_rr_hold.in_lane(" in card_src and "lane2 = entry_rr_hold.in_lane(" in card_src
    assert "grow_lane=lane, price_check=None" in card_src and "grow_lane=lane2, price_check=pc" in card_src
    nxt = card_src.index("watchlist_ticker_ctx(", card_src.index("def build_card("))
    assert "grow_lane=grow_lane" in card_src[nxt:nxt + 400]
    assert '_da_entry.get("rr_in_lane") is True' in src


def test_the_gate_row_shows_the_rr_as_a_fact_for_a_held_or_lane_name():
    src = _APP.read_text(encoding="utf-8")
    i = src.index("_gate_rr_ok     = _entry_rr.gate_state(_rr_m)")
    blk = src[i:i + 1600]
    assert "a fact; a held name's add is Grow Today's call" in blk
    assert "a fact; Grow Today decides this name's buy" in blk
    assert "_gate_rr_ok = None" in blk


def test_user_guide_gate_checks_paragraph_no_longer_says_awareness_only():
    src = _APP.read_text(encoding="utf-8")
    assert "they don't block you from entering" not in src
    assert "the decision banner above the Trade Plan states whether the app gives a size" in src
    assert "F-43b" not in src[src.index("# ── Trade Plan / Exit Plan"):][:400]


# ═══════════════ grow_listed (EtfBuyBarSplit C2a, owner Q3): the list only, no allocation leg ═══════════════
def _glist(day=TODAY, tickers=("VOO",), **extra):
    return {"day": day.isoformat(), "grow_tickers": list(tickers), "per_ticker": {}, **extra}


def test_grow_listed_true_for_a_name_on_a_known_list():
    assert erh.grow_listed("VOO", _glist(), TODAY) is True
    assert erh.grow_listed(" voo ", _glist(), TODAY) is True


def test_grow_listed_false_for_a_name_not_on_a_known_list():
    assert erh.grow_listed("IVV", _glist(), TODAY) is False
    assert erh.grow_listed("IVV", _glist(tickers=()), TODAY) is False


def test_grow_listed_a_price_held_name_is_not_listed_either_source():
    assert erh.grow_listed("VOO", _glist(price_held=["VOO"]), TODAY) is False
    assert erh.grow_listed("VOO", _glist(), TODAY, price_held={"voo"}) is False
    # the caller's own dispute beats an unreadable list too (a hold either way, like in_lane)
    assert erh.grow_listed("VOO", None, TODAY, price_held=frozenset({"VOO"})) is False
    assert erh.grow_listed("VOO", _glist(), TODAY, price_held=frozenset()) is True


@pytest.mark.parametrize("budget", [
    None, "x", [], {},
    {"day": TODAY.isoformat()},                                              # no list
    {"day": TODAY.isoformat(), "grow_tickers": None, "per_ticker": {}},
    {"day": TODAY.isoformat(), "grow_tickers": ["VOO"]},                     # no per_ticker
    {"day": (TODAY - datetime.timedelta(days=3)).isoformat(),                # Friday's cache
     "grow_tickers": ["VOO"], "per_ticker": {}},
])
def test_grow_listed_none_when_the_list_is_unknown_for_today(budget):
    assert erh.grow_listed("VOO", budget, TODAY) is None


def test_grow_listed_an_unreleased_grow_allocation_alone_never_counts():
    # `in_lane` would say True here (an emailed Grow allocation); the fund up-day leg must not.
    allocs = {"VOO": dict(_ALLOC)}
    assert erh.in_lane("VOO", None, allocs, TODAY) is True
    assert erh.grow_listed("VOO", None, TODAY) is None
    # a known list WITHOUT the name stays False even with the allocation on file
    assert erh.grow_listed("VOO", _glist(tickers=("SPY",)), TODAY) is False


def test_grow_listed_another_epoch_memo_through_lane_budget_is_none():
    raw = _glist()
    memo_now = {"date": TODAY.isoformat(), "epoch": 4}
    assert erh.grow_listed("VOO", erh.lane_budget(raw, memo_now, TODAY, 4), TODAY) is True
    assert erh.grow_listed("VOO", erh.lane_budget(raw, memo_now, TODAY, 5), TODAY) is None
    memo_old_day = {"date": (TODAY - datetime.timedelta(days=1)).isoformat(), "epoch": 4}
    assert erh.grow_listed("VOO", erh.lane_budget(raw, memo_old_day, TODAY, 4), TODAY) is None


@pytest.mark.parametrize("tk", [None, "", "  ", 5, object()])
def test_grow_listed_never_raises_on_a_bad_ticker(tk):
    assert erh.grow_listed(tk, _glist(), TODAY) in (None, False)


def test_grow_listed_never_raises_on_a_bad_price_held():
    assert erh.grow_listed("VOO", _glist(), TODAY, price_held=5) is None


def test_entry_eligibility_still_does_not_import_entry_rr_hold():
    src = (_ROOT / "stock_analyzer" / "entry_eligibility.py").read_text(encoding="utf-8")
    assert "import entry_rr_hold" not in src and "from stock_analyzer.entry_rr_hold" not in src

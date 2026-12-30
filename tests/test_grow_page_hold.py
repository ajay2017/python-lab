"""grow_page_hold (group 4 chunk C3, dark): 🏠 Grow Today's same-day hold, stated on a buy page.

Spec: c:/tmp/lane_c/group4/spec_v2.md section 4 (4.1-4.7). Not wired into any page yet; these tests pin
the module's classes, freshness rule, family collapse and wording. Tests MAY import the producers
(entry_eligibility, analysis_fit_hold, stale_withhold, ...) to pin string equalities; the module itself
may not (an import cycle: entry_eligibility imports it in C4).
"""
import ast
import copy
import logging
import math
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from stock_analyzer import grow_page_hold as gph
from stock_analyzer import grow_veto_kind, watchlist_lane
from stock_analyzer.constants import (
    COMPOSITE_BUY, EARNINGS_IMMINENT_DAYS, NEWS_SENTIMENT_NEGATIVE,
)

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 30)
BUILT = "2026-12-30T10:02:00-05:00"          # the memo's ET build stamp (app.py built_at_iso)
READ_AT = "2026-12-30T15:41:00+00:00"        # the page bundle's fetched_at (UTC) = 10:41 AM ET
T = "🏠 Grow Today's 10:02 AM read"
BAR = NEWS_SENTIMENT_NEGATIVE


# ── fixtures ───────────────────────────────────────────────────────────────────
def _grow(**lists):
    g = {k: [] for k in watchlist_lane.VETO_KEYS + watchlist_lane.PACING_KEYS}
    g.update(lists)
    return g


def _news_note(n=8, compound=0.10):
    """The page's REAL news pass note (S4): entry_check's own `passed` entry, not a typed fixture."""
    from stock_analyzer import entry_eligibility as ee
    r = ee.entry_check(news={"compound": compound, "n": n}, ticker="ABC", checks=[ee.check_news])
    assert r["passed"] and r["passed"][0]["check"] == "news" and not r["holds"]
    return r["passed"][0]


def _news_unchecked():
    from stock_analyzer import entry_eligibility as ee
    r = ee.entry_check(news=None, ticker="ABC", checks=[ee.check_news])
    assert r["unchecked"] and r["unchecked"][0]["check"] == "news"
    return r["unchecked"][0]


def _decide(grow, tk="ABC", **kw):
    args = dict(memo_date="2026-12-30", today=TODAY, memo_epoch=3, epoch=3, book_current=True,
                built_at_iso=BUILT)
    args.update(kw)
    return gph.decide(grow, tk, **args)


def _firm(key, item, tk="ABC", **kw):
    """decide() on a one-item Grow dict; the item gets the ticker."""
    return _decide(_grow(**{key: [{"ticker": tk, **item}]}), tk, **kw)


def _news_item(g=-0.18):
    return {"gate_id": "G-30", "gate_value": g, "label": "❌ Skip — Negative News",
            "reason": "negative news", "one_liner": "negative news"}


def _page(*, holds=(), unchecked=(), passed=(), crashed=False, hold="auto", entry_checked=True,
          label="Buy"):
    holds = list(holds)
    if crashed:
        h = None
    elif hold == "auto":
        h = holds[0] if holds else None
    else:
        h = hold
    return {"offer_size": not holds and not crashed, "hold": h, "holds": holds,
            "unchecked": list(unchecked), "passed": list(passed),
            "reason_if_no_size": (h or {}).get("reason") if h else None,
            "entry_checked": entry_checked, "crashed": crashed, "label": label}


def _ph(check, reason="the page's own reason", **kw):
    return {"check": check, "gate_id": None, "reason": reason, "clears_when": "later",
            "gate_value": None, **kw}


FACTS = {"composite": 68, "earn_days": None, "read_at": READ_AT}


def _gd(key, item, tk="ABC", **kw):
    d = _firm(key, item, tk, **kw)
    assert d["state"] == "firm", d
    return d


def _apply(key, item, decision=None, facts=FACTS, **kw):
    return gph.apply(decision if decision is not None else _page(), _gd(key, item, **kw),
                     page_facts=facts)


# ── classes ────────────────────────────────────────────────────────────────────
def test_every_veto_key_is_in_exactly_one_class():
    classes = (gph.MARKET_READ, gph.BOOK_READ, gph.ABSTENTION_LISTS, gph.PAGE_SKIP)
    for k in watchlist_lane.VETO_KEYS:
        assert sum(k in c for c in classes) == 1, k
    assert gph.MARKET_READ | gph.BOOK_READ | gph.ABSTENTION_LISTS | gph.PAGE_SKIP == set(
        watchlist_lane.VETO_KEYS)
    assert sum(len(c) for c in classes) == len(watchlist_lane.VETO_KEYS)


def test_class_membership_is_the_spec_table():
    assert gph.MARKET_READ == {"macro_blocked_picks", "earnings_waiting", "news_skipped",
                               "deterioration_held_picks", "composite_skipped",
                               "trend_held_picks"}
    assert gph.BOOK_READ == {"sector_blocked_picks", "beta_blocked_picks", "group_held_picks",
                             "group_held_adds", "group_held_other"}
    assert gph.ABSTENTION_LISTS == {"sector_unknown_picks", "beta_unknown_picks",
                                    "fit_unpriced_picks", "earnings_unknown_picks",
                                    "deterioration_unread_picks"}
    assert gph.PAGE_SKIP == {"price_held_picks", "etf_screened_out", "flat_day_held"}


def test_composite_and_trend_are_market_lists_s3():
    assert {"composite_skipped", "trend_held_picks"} <= gph.MARKET_READ
    assert not {"composite_skipped", "trend_held_picks"} & gph.BOOK_READ


def test_market_and_book_agree_with_stale_withhold_for_shared_keys():
    from stock_analyzer import stale_withhold as sw
    for k in gph.MARKET_READ:
        if k in sw._GROW_MARKET_BUCKETS or k in sw._GROW_BOOK_BUCKETS:
            assert k in sw._GROW_MARKET_BUCKETS, k
    for k in gph.BOOK_READ:
        assert k in sw._GROW_BOOK_BUCKETS, k
    # an abstention list is never read here whichever side stale_withhold files it on
    for k in gph.ABSTENTION_LISTS:
        assert k in sw._GROW_MARKET_BUCKETS | sw._GROW_BOOK_BUCKETS, k


def test_flat_day_and_price_held_are_page_skip():
    assert {"flat_day_held", "price_held_picks"} <= gph.PAGE_SKIP


def test_abstention_lists_are_no_decision_and_read_lists_are_not_today():
    for k in gph.ABSTENTION_LISTS:
        assert grow_veto_kind.VETO_WORDS[k][0] == grow_veto_kind.NO_DECISION, k
    for k in gph.MARKET_READ | gph.BOOK_READ:
        assert grow_veto_kind.VETO_WORDS[k][0] == grow_veto_kind.NOT_TODAY, k


def test_check_strings_equal_their_producers():
    from stock_analyzer import redeploy_buy_check, journal_read
    assert gph.CHECK_GROW_HELD == redeploy_buy_check.CHECK_GROW_HELD == "grow_held"
    assert gph._SOLD_TODAY == journal_read.CHECK_SOLD_TODAY == "sold_today"


# ── family check strings, built from the real producers ───────────────────────
def _fit_check(kind, **gate):
    from stock_analyzer import analysis_fit_hold as afh
    h = afh.hold({"severity": "hard", "kind": kind, "gate_value": gate.pop("gate_value", 2.0),
                  "reason": "x", **gate},
                 sector="Tech", portfolio_beta=1.6, ticker_beta=2.0, unpriced=None)
    return h["check"]


def test_family_check_strings_match_real_producer_output():
    from stock_analyzer import (analysis_fit_hold as afh, buy_check_state, entry_eligibility as ee,
                                group_cap, own_chart_hold, sector_unpriced, trend_hold)
    # page FIRM checks, from the checks' own output
    news_hold = ee.check_news({"news": {"compound": BAR - 0.1, "n": 3}, "ticker": "ABC"})
    assert news_hold["kind"] == "hold" and news_hold["check"] in gph.PAGE_FIRM_CHECKS["news"]
    earn_hold = ee.check_earnings({"earnings_days": 3})
    assert earn_hold["check"] in gph.PAGE_FIRM_CHECKS["earnings"]
    macro_hold = ee.check_macro({"sector": "Technology", "macro_map": {"sectors": {"__ALL__"}}})
    assert macro_hold["check"] in gph.PAGE_FIRM_CHECKS["macro"]
    assert own_chart_hold.CHECK_HOLD in gph.PAGE_FIRM_CHECKS["chart"]
    assert trend_hold.CHECK_TREND in gph.PAGE_FIRM_CHECKS["trend"]
    assert group_cap.CHECK_GROUP in gph.PAGE_FIRM_CHECKS["group"]
    assert _fit_check("sector") in gph.PAGE_FIRM_CHECKS["sector"]
    assert _fit_check("beta") in gph.PAGE_FIRM_CHECKS["beta"]
    # page ABSTENTIONS, from the real output / constants
    unread_macro = ee.check_macro({"sector": "Technology", "macro_map": None})
    unknown_macro = ee.check_macro({"sector": "Zzz Not A Sector",
                                    "macro_map": {"sectors": {"Technology"}}})
    assert unread_macro["check"] in gph.PAGE_ABSTAIN_CHECKS["macro"]
    assert unknown_macro["check"] == "macro_unknown_sector"
    assert unknown_macro["check"] in gph.PAGE_ABSTAIN_CHECKS["macro"]
    assert buy_check_state.CHECK_EARNINGS_UNKNOWN in gph.PAGE_ABSTAIN_CHECKS["earnings"]
    assert own_chart_hold.CHECK_UNREAD in gph.PAGE_ABSTAIN_CHECKS["chart"]
    assert trend_hold.CHECK_UNREAD in gph.PAGE_ABSTAIN_CHECKS["trend"]
    assert {group_cap.CHECK_GROUP_UNMEASURED, group_cap.CHECK_GROUP_UNREAD} == \
        gph.PAGE_ABSTAIN_CHECKS["group"]
    fit_kinds = {k: _fit_check(k) for k in
                 ("sector_unknown", "fit_unknown", sector_unpriced.CHECK, "beta_unknown")}
    failed = afh.CHECK_FIT_FAILED
    assert gph.PAGE_ABSTAIN_CHECKS["sector"] == {
        fit_kinds["sector_unknown"], fit_kinds["fit_unknown"], fit_kinds[sector_unpriced.CHECK],
        failed}
    assert gph.PAGE_ABSTAIN_CHECKS["beta"] == {
        fit_kinds["beta_unknown"], fit_kinds["fit_unknown"], failed}
    # the failed check really is what `hold` returns on an error
    boom = afh.hold({"severity": "hard", "kind": "sector", "gate_value": "not a number"},
                    sector="Tech", portfolio_beta=1.0, ticker_beta=1.0, unpriced=None)
    assert boom["check"] == failed


def test_fit_kinds_come_from_portfolio_fit_hold():
    """The gate kinds the family table names are the kinds `portfolio_fit_hold` really returns."""
    from stock_analyzer import buy_check_state, watchlist_advisor as wa
    from stock_analyzer.constants import (PORTFOLIO_BETA_CEILING, SECTOR_CEILING,
                                          TICKER_BETA_CRITICAL)
    big = {"sector_weight_pct": SECTOR_CEILING + 1, "sector_of_ticker": "Tech"}
    assert wa.portfolio_fit_hold(1.0, big, "ABC")["kind"] == "sector"
    assert wa.portfolio_fit_hold(1.0, {"sector_classified": False}, "ABC")["kind"] == "sector_unknown"
    hi = {"portfolio_beta": PORTFOLIO_BETA_CEILING + 1}
    assert wa.portfolio_fit_hold(TICKER_BETA_CRITICAL + 1, hi, "ABC")["kind"] == "beta"
    unk = {"fit_state": {"state": buy_check_state.FIT_UNKNOWN}}
    assert wa.portfolio_fit_hold(1.0, unk, "ABC")["kind"] == "fit_unknown"
    # every check string analysis_fit_hold.hold can name is either firm or abstention in a family
    named = set()
    for fam in ("sector", "beta"):
        named |= gph.PAGE_FIRM_CHECKS[fam] | gph.PAGE_ABSTAIN_CHECKS[fam]
    for k in ("sector", "sector_unknown", "beta", "fit_unknown", "fit_unpriced", "beta_unknown"):
        assert _fit_check(k) in named, k


def test_report_row_keys_cover_the_same_families_and_real_rows():
    from stock_analyzer import research_report
    fams = {"composite", "news", "verdict", "earnings", "macro", "chart", "trend", "sector",
            "beta", "group"}
    assert set(gph.REPORT_ROW_KEYS) == fams
    assert gph.REPORT_ROW_KEYS["composite"] == () and gph.REPORT_ROW_KEYS["verdict"] == ()
    assert gph.REPORT_ROW_KEYS["chart"] == ("deterioration",)
    assert gph.REPORT_ROW_KEYS["sector"] == gph.REPORT_ROW_KEYS["beta"] == ("fit",)
    for keys in gph.REPORT_ROW_KEYS.values():
        assert set(keys) <= set(research_report._ROW_LABELS)


# ── decide: freshness, first-firm rule ────────────────────────────────────────
def test_not_a_dict_or_other_day_is_not_read():
    item = {"ticker": "ABC", **_news_item()}
    assert _decide(["x"])["state"] == "not_read"
    assert _decide(None)["state"] == "not_read"
    g = _grow(news_skipped=[item])
    assert _decide(g, memo_date="2026-12-29")["state"] == "not_read"
    assert _decide(g, memo_date=None)["state"] == "not_read"
    assert _decide(g, memo_date=20261230)["state"] == "not_read"
    assert _decide(g, memo_date="2026-12-30T09:00:00")["state"] == "firm"    # a stamp: date part rules


def test_utc_day_boundary_memo_dated_et_yesterday_is_not_read():
    g = _grow(news_skipped=[{"ticker": "ABC", **_news_item()}])
    # 00:30 ET on 12-31 (05:30 UTC): today (ET) is the 31st; the memo says the 30th
    assert _decide(g, today=date(2026, 12, 31))["state"] == "not_read"


def test_weekend_and_holiday_visits_read_nothing_from_a_prior_session_memo():
    g = _grow(news_skipped=[{"ticker": "ABC", **_news_item()}])
    assert _decide(g, memo_date="2026-12-31", today=date(2027, 1, 2))["state"] == "not_read"
    assert _decide(g, memo_date="2026-12-31", today=date(2027, 1, 1))["state"] == "not_read"
    # a memo dated the same day is read (pure input; live, the lists are empty on a closed day)
    assert _decide(g, memo_date="2027-01-01", today=date(2027, 1, 1))["state"] == "firm"
    # DST Monday: a same-day memo is read
    assert _decide(g, memo_date="2027-03-15", today=date(2027, 3, 15))["state"] == "firm"


def test_none_when_no_item_for_the_ticker():
    g = _grow(news_skipped=[{"ticker": "OTHER", **_news_item()}])
    assert _decide(g) == {"state": "none"}
    assert _decide(_grow()) == {"state": "none"}


def test_firm_result_shape_and_ticker_match_is_case_and_space_insensitive():
    d = _firm("news_skipped", _news_item(), tk="abc ")
    assert d["state"] == "firm"
    d = _decide(_grow(news_skipped=[{"ticker": " abc", **_news_item()}]), " ABC ")
    assert d["state"] == "firm"
    assert set(d) == {"state", "bucket", "family", "phrase", "item", "built_at_iso"}
    assert d["bucket"] == "news_skipped" and d["family"] == "news"
    assert d["phrase"] == "its news reads negative" and d["built_at_iso"] == BUILT
    assert d["item"]["ticker"] == " abc"


def test_first_firm_item_in_veto_keys_order_wins():
    g = _grow(macro_blocked_picks=[{"ticker": "ABC", "reason": "macro event"}],
              news_skipped=[{"ticker": "ABC", **_news_item()}])
    assert _decide(g)["bucket"] == "macro_blocked_picks"


def test_an_abstention_item_in_an_earlier_list_does_not_hide_a_later_firm_item_n5():
    # an abstention LIST (never read) ahead of the firm item
    g = _grow(sector_unknown_picks=[{"ticker": "ABC", "reason": "x"}],
              news_skipped=[{"ticker": "ABC", **_news_item()}])
    assert _decide(g)["bucket"] == "news_skipped"
    # a READ list holding a per-item abstention (macro_unread) ahead of the firm item
    g = _grow(macro_blocked_picks=[{"ticker": "ABC", "check": "macro_unread", "reason": "x"}],
              news_skipped=[{"ticker": "ABC", **_news_item()}])
    assert _decide(g)["bucket"] == "news_skipped"


def test_a_firm_item_behind_a_page_skip_list_is_read():
    g = _grow(price_held_picks=[{"ticker": "ABC", "reason": "x"}],
              etf_screened_out=[{"ticker": "ABC", "kind": "same_index"}],
              flat_day_held=[{"ticker": "ABC", "reason": "x"}],
              composite_skipped=[{"ticker": "ABC", "composite_score": 63}])
    d = _decide(g)
    assert d["state"] == "firm" and d["bucket"] == "composite_skipped"


def test_page_skip_and_abstention_lists_alone_read_none():
    for k in sorted(gph.PAGE_SKIP | gph.ABSTENTION_LISTS):
        assert _decide(_grow(**{k: [{"ticker": "ABC", "reason": "x"}]})) == {"state": "none"}, k


def test_a_group_item_whose_own_check_is_an_abstention_is_not_read():
    for chk in ("group_unmeasured", "group_unread"):
        g = _grow(group_held_picks=[{"ticker": "ABC", "check": chk, "reason": "x"}])
        assert _decide(g) == {"state": "none"}, chk
    g = _grow(group_held_picks=[{"ticker": "ABC", "check": "group", "reason": "x"}])
    assert _decide(g)["family"] == "group"


def test_a_trend_item_whose_check_is_trend_unread_is_not_read():
    g = _grow(trend_held_picks=[{"ticker": "ABC", "check": "trend_unread", "reason": "x"}])
    assert _decide(g) == {"state": "none"}
    g = _grow(trend_held_picks=[{"ticker": "ABC", "check": "trend", "reason": "x"}])
    assert _decide(g)["family"] == "trend"


def test_book_lists_need_the_memo_epoch_and_a_current_book():
    g = _grow(sector_blocked_picks=[{"ticker": "ABC", "reason": "Tech 40%"}])
    assert _decide(g)["state"] == "firm"
    assert _decide(g, book_current=False)["state"] == "not_read"
    assert _decide(g, book_current=None)["state"] == "not_read"
    assert _decide(g, book_current="yes")["state"] == "not_read"
    assert _decide(g, epoch=4)["state"] == "not_read"
    assert _decide(g, memo_epoch=None)["state"] == "not_read"
    assert _decide(g, memo_epoch=True, epoch=True)["state"] == "not_read"   # a bool is no epoch


def test_market_lists_stand_at_another_epoch_and_with_an_unread_book():
    for key, item in (("news_skipped", _news_item()),
                      ("earnings_waiting", {"earn_days": 2}),
                      ("macro_blocked_picks", {"reason": "macro event"}),
                      ("deterioration_held_picks", {"reason": "chart"}),
                      ("composite_skipped", {"composite_score": 60}),
                      ("trend_held_picks", {"check": "trend", "reason": "trend"})):
        d = _firm(key, item, epoch=9, book_current=False)
        assert d["state"] == "firm", key


def test_a_stale_book_item_does_not_block_a_later_market_firm_item():
    g = _grow(sector_blocked_picks=[{"ticker": "ABC", "reason": "x"}],
              news_skipped=[{"ticker": "ABC", **_news_item()}])
    d = _decide(g, book_current=False)
    assert d["state"] == "firm" and d["bucket"] == "news_skipped"
    # ... but a sole stale book item is not read
    assert _decide(_grow(sector_blocked_picks=[{"ticker": "ABC", "reason": "x"}]),
                   book_current=False)["state"] == "not_read"


def test_decide_is_a_new_read_and_never_mutates_grow():
    g = _grow(news_skipped=[{"ticker": "ABC", **_news_item()}],
              sector_blocked_picks=[{"ticker": "ABC"}])
    before = copy.deepcopy(g)
    d = _decide(g)
    d["item"]["gate_value"] = 99
    assert g == before


def test_decide_never_raises_on_garbage():
    class Boom(dict):
        def get(self, *a, **k):
            raise RuntimeError("boom")
    for grow in (["x"], "x", 5, None, {"news_skipped": "not a list"},
                 {"news_skipped": [None, 3, "x", {"no": "ticker"}]},
                 {"news_skipped": [{"ticker": None}]}, {"news_skipped": [{"ticker": ["a"]}]}):
        assert _decide(grow)["state"] in ("not_read", "none")
    assert _decide(_grow(), None)["state"] in ("not_read", "none")
    assert _decide(_grow(), ["a"])["state"] in ("not_read", "none")
    assert _decide(_grow(), today=None)["state"] == "not_read"
    assert _decide(_grow(), built_at_iso=object())["state"] in ("none", "not_read")
    assert _decide(Boom())["state"] == "not_read"


def test_decide_crash_is_logged(caplog):
    class Boom(dict):
        def get(self, *a, **k):
            raise RuntimeError("boom")
    with caplog.at_level(logging.ERROR, logger="stock_analyzer.grow_page_hold"):
        assert _decide(Boom()) == {"state": "not_read", "why": "the check crashed"}
    assert any(r.exc_info for r in caplog.records)


# ── apply: shape and the collapse rules ───────────────────────────────────────
def test_entry_checked_false_comes_back_unchanged_as_a_copy():
    dec = _page(entry_checked=False)
    out = gph.apply(dec, _gd("news_skipped", _news_item()), page_facts=FACTS)
    assert out == dec and out is not dec and "grow_page" not in out


def test_grow_state_none_and_not_read_set_grow_page_only():
    for gd, state in (({"state": "none"}, "none"), ({"state": "not_read", "why": "x"}, "not_read"),
                      ({"state": "weird"}, "not_read"), (None, "not_read"), ([], "not_read")):
        dec = _page()
        out = gph.apply(dec, gd, page_facts=FACTS)
        assert out["grow_page"]["state"] == state
        assert set(out["grow_page"]) == {"state", "bucket", "family", "reason", "read_text",
                                         "day_hold"}
        assert {k: v for k, v in out.items() if k != "grow_page"} == dec


def test_firm_grow_with_a_clear_page_binds_and_prepends():
    out = _apply("news_skipped", _news_item())
    h = out["hold"]
    assert out["offer_size"] is False and out["holds"] == [h]
    assert h["check"] == gph.CHECK_GROW_HELD == "grow_held"
    assert out["reason_if_no_size"] == h["reason"]
    assert set(h) == {"check", "gate_id", "reason", "clears_when", "gate_value", "gate_threshold",
                      "same_check", "bucket"}
    assert h["gate_id"] is None and h["gate_value"] is None and h["gate_threshold"] is None
    assert "same_check" in h and h["same_check"] is None and h["bucket"] == "news_skipped"
    gp = out["grow_page"]
    assert gp == {"state": "held", "bucket": "news_skipped", "family": "news",
                  "reason": h["reason"], "read_text": T, "day_hold": False}


def test_grow_hold_goes_in_front_of_the_pages_own_holds_which_stay():
    stretch = _ph("stretch")
    out = _apply("news_skipped", _news_item(), decision=_page(holds=[stretch]))
    assert out["hold"]["check"] == "grow_held"
    assert out["holds"][0] is out["hold"] and out["holds"][1:] == [stretch]


def test_same_kind_page_firm_hold_shows_alone_one_reason_one_number():
    cases = [
        ("news_skipped", _news_item(), "news"),
        ("earnings_waiting", {"earn_days": 3}, "earnings"),
        ("macro_blocked_picks", {"reason": "macro event"}, "macro"),
        ("deterioration_held_picks", {"reason": "chart"}, "deterioration"),
        ("trend_held_picks", {"check": "trend", "reason": "trend"}, "trend"),
        ("sector_blocked_picks", {"reason": "Tech 40%"}, _fit_check("sector")),
        ("beta_blocked_picks", {"reason": "beta"}, _fit_check("beta")),
        ("group_held_picks", {"check": "group", "reason": "group"}, "group"),
        ("group_held_adds", {"check": "group", "reason": "group"}, "group"),
        ("group_held_other", {"check": "group", "reason": "group"}, "group"),
    ]
    for key, item, page_check in cases:
        dec = _page(holds=[_ph(page_check)])
        out = _apply(key, item, decision=dec)
        assert out["grow_page"]["state"] == "same_as_page", key
        assert {k: v for k, v in out.items() if k != "grow_page"} == dec, key
        assert out["grow_page"]["bucket"] == key and out["grow_page"]["read_text"] == T


def test_same_as_page_matches_a_page_hold_anywhere_in_holds():
    dec = _page(holds=[_ph("stretch"), _ph("news")])
    assert _apply("news_skipped", _news_item(), decision=dec)["grow_page"]["state"] == "same_as_page"


def test_composite_and_verdict_families_never_collapse():
    for page_check in ("news", "earnings", "stretch", "tone"):
        dec = _page(holds=[_ph(page_check)])
        out = _apply("composite_skipped", {"composite_score": 60}, decision=dec)
        assert out["grow_page"]["state"] == "held" and out["hold"]["check"] == "grow_held"
        out = _apply("news_skipped", {"label": "❌ Skip — Signals Disagree"}, decision=dec)
        assert out["grow_page"]["state"] == "held", page_check


def test_a_different_family_page_hold_does_not_collapse_grow():
    dec = _page(holds=[_ph("earnings")])
    out = _apply("news_skipped", _news_item(), decision=dec)
    assert out["grow_page"]["state"] == "held" and out["hold"]["check"] == "grow_held"


def test_sold_today_binds_first_and_grow_lands_right_behind_it():
    sold = _ph("sold_today", "you sold ABC today")
    dec = _page(holds=[sold])
    out = _apply("news_skipped", _news_item(), decision=dec)
    assert out["hold"] is dec["hold"] or out["hold"] == sold
    assert [h["check"] for h in out["holds"]] == ["sold_today", "grow_held"]
    assert out["offer_size"] is False and out["reason_if_no_size"] == "you sold ABC today"
    assert out["grow_page"]["state"] == "held"


def test_sold_today_at_index_one_still_binds_and_grow_goes_behind_it_s3():
    sold = _ph("sold_today", "you sold ABC today")
    other = _ph("stretch")
    dec = _page(holds=[other, sold], hold=sold)
    out = _apply("news_skipped", _news_item(), decision=dec)
    assert [h["check"] for h in out["holds"]] == ["stretch", "sold_today", "grow_held"]
    assert out["hold"] == sold
    assert out["offer_size"] is False and out["reason_if_no_size"] == "you sold ABC today"
    # two sold_today holds: Grow goes behind the LAST one
    out = _apply("news_skipped", _news_item(),
                 decision=_page(holds=[sold, other, dict(sold)], hold=sold))
    assert [h["check"] for h in out["holds"]] == ["sold_today", "stretch", "sold_today",
                                                  "grow_held"]


def test_a_crashed_page_check_plus_a_firm_grow_hold_grow_binds_s5():
    dec = _page(crashed=True)
    assert dec["hold"] is None and dec["entry_checked"] is True
    out = _apply("news_skipped", _news_item(), decision=dec)
    assert out["crashed"] is True
    assert out["hold"]["check"] == "grow_held" and out["holds"] == [out["hold"]]
    assert out["offer_size"] is False and out["reason_if_no_size"] == out["hold"]["reason"]
    assert "; this page's own checks couldn't run" in out["hold"]["reason"]
    assert out["grow_page"]["state"] == "held"


def test_a_same_family_page_abstention_lets_grow_bind_with_a_couldnt_clause():
    # news: the page's "unchecked" note
    dec = _page(unchecked=[_news_unchecked()])
    out = _apply("news_skipped", _news_item(), decision=dec)
    assert out["grow_page"]["state"] == "held"
    assert "; this page couldn't check its headlines" in out["hold"]["reason"]
    # earnings
    dec = _page(holds=[_ph("earnings_unknown")])
    out = _apply("earnings_waiting", {"earn_days": 2}, decision=dec)
    assert out["hold"]["check"] == "grow_held"
    assert "; this page couldn't confirm its next earnings date" in out["hold"]["reason"]
    # every other family: "couldn't run that check"
    for key, item, ab in (("macro_blocked_picks", {"reason": "m"}, "macro_unread"),
                          ("macro_blocked_picks", {"reason": "m"}, "macro_unknown_sector"),
                          ("deterioration_held_picks", {"reason": "c"}, "deterioration_unread"),
                          ("trend_held_picks", {"check": "trend"}, "trend_unread"),
                          ("sector_blocked_picks", {"reason": "s"}, _fit_check("fit_unknown")),
                          ("beta_blocked_picks", {"reason": "b"}, _fit_check("beta_unknown")),
                          ("group_held_picks", {"check": "group"}, "group_unmeasured"),
                          ("group_held_picks", {"check": "group"}, "group_unread")):
        out = _apply(key, item, decision=_page(holds=[_ph(ab)]))
        assert out["hold"]["check"] == "grow_held", (key, ab)
        assert out["hold"]["reason"].endswith(
            "; this page couldn't run that check. Grow's read stands for today"), (key, ab)


def test_an_abstention_of_another_family_adds_no_clause():
    out = _apply("macro_blocked_picks", {"reason": "m"},
                 decision=_page(holds=[_ph("trend_unread")]))
    assert "couldn't" not in out["hold"]["reason"]


# ── apply: never mutates, never raises ────────────────────────────────────────
def test_apply_never_mutates_its_inputs_and_returns_a_new_dict():
    dec = _page(holds=[_ph("sold_today")], unchecked=[{"check": "news", "why": "w"}],
                passed=[{"check": "earnings", "detail": "d"}])
    gd = _gd("news_skipped", _news_item())
    facts = dict(FACTS)
    before = (copy.deepcopy(dec), copy.deepcopy(gd), copy.deepcopy(facts))
    out = gph.apply(dec, gd, page_facts=facts)
    assert (dec, gd, facts) == before
    assert out is not dec and out["holds"] is not dec["holds"]
    out["holds"].append("x")
    out["unchecked"].append("x")
    out["passed"].append("x")
    assert (dec, gd, facts) == before


def test_apply_never_raises_on_garbage():
    gd = _gd("news_skipped", _news_item())
    for decision in (None, [], "x", 5, {}, {"entry_checked": True},
                     {"entry_checked": True, "holds": "nope", "unchecked": 3, "passed": None}):
        for grow_dec in (gd, None, [], {"state": "firm"},
                         {"state": "firm", "family": "news", "bucket": "news_skipped",
                          "item": None, "phrase": None, "built_at_iso": None},
                         {"state": "firm", "family": "zzz", "bucket": 5, "item": [], "phrase": 3}):
            for facts in (FACTS, None, "x", [], {"composite": "n/a", "earn_days": object()}):
                gph.apply(decision, grow_dec, page_facts=facts)
    # garbage items inside holds
    gph.apply(_page(holds=[None, 3, "x", {"check": None}]), gd, page_facts=FACTS)


def test_apply_crash_is_logged_and_leaves_the_decision_unchanged(monkeypatch, caplog):
    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(gph, "_build_hold", boom)
    dec = _page()
    with caplog.at_level(logging.ERROR, logger="stock_analyzer.grow_page_hold"):
        out = gph.apply(dec, _gd("news_skipped", _news_item()), page_facts=FACTS)
    assert out["grow_page"]["state"] == "not_read"
    assert {k: v for k, v in out.items() if k != "grow_page"} == dec
    assert any(r.exc_info for r in caplog.records)


# ── wording (spec 4.6) ────────────────────────────────────────────────────────
def test_composite_reason_is_the_owner_template_with_both_scores_and_times():
    out = _apply("composite_skipped", {"composite_score": 63})
    assert out["hold"]["reason"] == (
        "🏠 Grow Today's 10:02 AM read scored it 63, under the buy line; this page's 10:41 AM "
        "read scores 68. Grow's read stands for today")
    assert out["hold"]["clears_when"] == (
        "🏠 Grow Today's next build scores it at or above the buy line")


def test_composite_scores_never_round_across_the_buy_line():
    out = _apply("composite_skipped", {"composite_score": COMPOSITE_BUY - 0.05},
                 facts={**FACTS, "composite": COMPOSITE_BUY - 0.05})
    a = f"{math.floor((COMPOSITE_BUY - 0.05) * 10) / 10:.1f}"
    assert f"scored it {a}, under the buy line" in out["hold"]["reason"]
    assert f"read scores {a}." in out["hold"]["reason"]
    assert f"scored it {COMPOSITE_BUY}," not in out["hold"]["reason"]


def test_composite_read_times_fall_back_without_a_readable_stamp():
    base = {"composite_score": 63}
    out = _apply("composite_skipped", base, facts={**FACTS, "read_at": None})
    assert "this page's read scores 68. Grow's read stands for today" in out["hold"]["reason"]
    out = _apply("composite_skipped", base, facts={**FACTS, "read_at": "garbage"})
    assert "this page's read scores 68." in out["hold"]["reason"]
    out = _apply("composite_skipped", base, facts={"composite": 68})
    assert "this page's read scores 68." in out["hold"]["reason"]
    out = _apply("composite_skipped", base, built_at_iso="garbage")
    assert out["hold"]["reason"].startswith("🏠 Grow Today's read today scored it 63,")
    assert out["grow_page"]["read_text"] == "🏠 Grow Today's read today"
    out = _apply("composite_skipped", base, built_at_iso=None)
    assert out["grow_page"]["read_text"] == "🏠 Grow Today's read today"


def test_read_at_is_utc_and_shown_in_et():
    out = _apply("composite_skipped", {"composite_score": 63},
                 facts={**FACTS, "read_at": "2026-12-30T15:41:00+00:00"})
    assert "this page's 10:41 AM read" in out["hold"]["reason"]
    out = _apply("composite_skipped", {"composite_score": 63},
                 facts={**FACTS, "read_at": "2026-07-01T14:05:00+00:00"})       # EDT
    assert "this page's 10:05 AM read" in out["hold"]["reason"]


def test_composite_without_a_readable_page_score_drops_that_clause():
    for facts in ({**FACTS, "composite": None}, {**FACTS, "composite": "n/a"},
                  {**FACTS, "composite": float("nan")}, {**FACTS, "composite": True}, None):
        out = _apply("composite_skipped", {"composite_score": 63}, facts=facts)
        assert out["hold"]["reason"] == (
            "🏠 Grow Today's 10:02 AM read scored it 63, under the buy line. "
            "Grow's read stands for today"), facts


def test_composite_with_an_unreadable_grow_score_uses_the_generic_template():
    out = _apply("composite_skipped", {"composite_score": None})
    assert out["hold"]["reason"] == (
        f"{T} holds it (its composite score is below the buy line). Grow's read stands for today")


def test_news_reason_names_both_reads_and_which_stands():
    out = _apply("news_skipped", _news_item(-0.18),
                 decision=_page(passed=[_news_note(8, 0.10)]))
    assert out["hold"]["reason"] == (
        f"{T} holds it (its news reads negative, avg -0.18); this page's 10:41 AM read "
        "averages +0.10 across 8 headlines. Grow's read stands for today")
    assert out["hold"]["clears_when"] == "its news and signals no longer conflict"
    # a singular headline
    out = _apply("news_skipped", _news_item(-0.18),
                 decision=_page(passed=[_news_note(1, 0.10)]))
    assert "averages +0.10 across 1 headline. Grow's" in out["hold"]["reason"]


def test_news_without_a_grow_average_or_a_page_read():
    item = _news_item()
    item.pop("gate_value")
    out = _apply("news_skipped", item)
    assert out["hold"]["reason"] == (
        f"{T} holds it (its news reads negative). Grow's read stands for today")
    item = _news_item()
    item["gate_value"] = float("nan")
    assert "(its news reads negative)." in _apply("news_skipped", item)["hold"]["reason"]


def test_news_page_note_without_n_or_compound_adds_no_page_average():
    out = _apply("news_skipped", _news_item(-0.18),
                 decision=_page(passed=[{"check": "news", "detail": "d"}]))
    assert out["hold"]["reason"] == (
        f"{T} holds it (its news reads negative, avg -0.18). Grow's read stands for today")


def test_earnings_reason_with_the_pages_own_read():
    out = _apply("earnings_waiting", {"earn_days": 3}, facts={**FACTS, "earn_days": 21})
    assert out["hold"]["reason"] == (
        f"{T} holds it (earnings in 3 days: it waits for the post-print setup); this page's "
        "10:41 AM read has them in 21 days. Grow's read stands for today")
    assert out["hold"]["clears_when"] == "the earnings report is out"
    out = _apply("earnings_waiting", {"earn_days": 0}, facts={**FACTS, "earn_days": -2})
    assert (f"{T} holds it (earnings today: it waits for the post-print setup); this page's "
            "10:41 AM read has the report already out. Grow's read stands for today"
            ) == out["hold"]["reason"]
    out = _apply("earnings_waiting", {"earn_days": 1}, facts={**FACTS, "earn_days": None})
    assert out["hold"]["reason"] == (
        f"{T} holds it (earnings in 1 day: it waits for the post-print setup). "
        "Grow's read stands for today")
    # a page date inside the window is the page's own hold (same_as_page); at the bar it adds nothing
    out = _apply("earnings_waiting", {"earn_days": 3},
                 facts={**FACTS, "earn_days": EARNINGS_IMMINENT_DAYS})
    assert "this page's" not in out["hold"]["reason"]
    out = _apply("earnings_waiting", {"earn_days": 3},
                 facts={**FACTS, "earn_days": EARNINGS_IMMINENT_DAYS + 1})
    assert f"has them in {EARNINGS_IMMINENT_DAYS + 1} days" in out["hold"]["reason"]


def test_earnings_without_a_grow_date_uses_the_lists_own_phrase():
    out = _apply("earnings_waiting", {"earn_days": None})
    assert out["hold"]["reason"] == (
        f"{T} holds it (earnings are imminent, so it waits for the post-print setup). "
        "Grow's read stands for today")


def test_verdict_reason_for_a_non_g30_news_skip():
    out = _apply("news_skipped", {"label": "❌ Skip — Signals Disagree", "one_liner": "x"})
    assert out["grow_page"]["family"] == "verdict"
    assert out["hold"]["reason"] == (
        f"{T} holds it (❌ Skip — Signals Disagree); this page's 10:41 AM read rates it Buy 68. "
        "Grow's read stands for today")
    assert out["hold"]["clears_when"] == "its news and signals no longer conflict"
    # a page label of its own, and no page score
    out = _apply("news_skipped", {"label": "❌ Skip — Signals Disagree"},
                 decision=_page(label="Strong Buy"), facts={**FACTS, "composite": None})
    assert "rates it Strong Buy. Grow's" in out["hold"]["reason"]
    # the label may arrive in page_facts when the decision doesn't carry it yet
    dec = _page()
    dec.pop("label")
    out = _apply("news_skipped", {"label": "❌ Skip — Signals Disagree"}, decision=dec,
                 facts={**FACTS, "label": "Buy"})
    assert "rates it Buy 68." in out["hold"]["reason"]
    # neither: the generic template
    out = _apply("news_skipped", {"label": "❌ Skip — Signals Disagree"}, decision=dec,
                 facts={**FACTS, "composite": None})
    assert out["hold"]["reason"] == (
        f"{T} holds it (❌ Skip — Signals Disagree). Grow's read stands for today")


def test_every_other_family_uses_the_generic_template():
    cases = [
        ("macro_blocked_picks", {"reason": "macro event · CPI"}, "a macro-event check holds it",
         "the release is out"),
        ("deterioration_held_picks", {"reason": "x"}, "its own chart reads EXIT",
         "its own chart no longer reads EXIT"),
        ("trend_held_picks", {"check": "trend"}, "the S&P 500 trend holds new entries",
         "🏠 Grow Today no longer holds it"),
        ("sector_blocked_picks", {"reason": "x"}, "its sector is over the cap",
         "the sector is back under its hard cap"),
        ("beta_blocked_picks", {"reason": "x"}, "the portfolio-beta check holds it",
         "🏠 Grow Today no longer holds it"),
        ("group_held_picks", {"check": "group"}, "the correlated-group cap holds it",
         "🏠 Grow Today no longer holds it"),
    ]
    for key, item, phrase, clears in cases:
        out = _apply("%s" % key, item)
        assert out["hold"]["reason"] == f"{T} holds it ({phrase}). Grow's read stands for today", key
        assert out["hold"]["clears_when"] == clears, key


def test_the_items_own_clears_when_loses_a_leading_when():
    out = _apply("macro_blocked_picks", {"reason": "x", "clears_when": "when the CPI is out."})
    assert out["hold"]["clears_when"] == "the CPI is out"
    out = _apply("macro_blocked_picks", {"reason": "x", "clears_when": "When the CPI is out"})
    assert out["hold"]["clears_when"] == "the CPI is out"
    out = _apply("macro_blocked_picks", {"reason": "x", "clears_when": "the CPI is out"})
    assert out["hold"]["clears_when"] == "the CPI is out"
    out = _apply("macro_blocked_picks", {"reason": "x", "clears_when": "when"})
    assert out["hold"]["clears_when"] == "the release is out"             # nothing left: the default
    for bad in (None, "", "   ", 5, ["x"]):
        out = _apply("macro_blocked_picks", {"reason": "x", "clears_when": bad})
        assert out["hold"]["clears_when"] == "the release is out"


def test_no_reason_says_stands_on_its_own_numbers_and_no_clears_when_starts_with_when():
    items = {
        "macro_blocked_picks": {"reason": "m", "clears_when": "when it is out"},
        "sector_blocked_picks": {"reason": "s", "clears_when": "when back under"},
        "beta_blocked_picks": {"reason": "b"},
        "earnings_waiting": {"earn_days": 4},
        "news_skipped": _news_item(),
        "deterioration_held_picks": {"reason": "d", "clears_when": "when EXIT lifts"},
        "group_held_picks": {"check": "group", "clears_when": "when the group is under"},
        "group_held_adds": {"check": "group"},
        "group_held_other": {"check": "group"},
        "composite_skipped": {"composite_score": 60},
        "trend_held_picks": {"check": "trend", "clears_when": "when the trend lifts"},
    }
    assert set(items) == gph.MARKET_READ | gph.BOOK_READ
    for key, item in items.items():
        for dec in (_page(), _page(crashed=True), _page(holds=[_ph("stretch")]),
                    _page(unchecked=[{"check": "news", "why": "w"}])):
            for facts in (FACTS, None):
                out = _apply(key, item, decision=dec, facts=facts)
                h = out["hold"]
                if h["check"] != "grow_held":
                    continue
                assert "stands on its own numbers" not in h["reason"], key
                assert not h["clears_when"].lower().startswith("when "), key
                assert not h["reason"].endswith("."), key
                assert "$" not in h["reason"] and "**" not in h["reason"], key
    # also the bare news-skip with no clears_when: the default has no "when "
    assert not gph._CLEARS_DEFAULT["news_skipped"].startswith("when ")


@pytest.mark.parametrize("x,expected", [
    (-0.1496, "-0.149"), (-0.1504, "-0.151"), (-0.15, "-0.150"), (-0.18, "-0.18"),
    (0.10, "+0.10"), (-0.1451, "-0.145"), (-0.1549, "-0.155"), (-0.149, "-0.149"),
    (-0.151, "-0.151"), (-0.1449, "-0.14"), (0.0, "+0.00"), (-0.22, "-0.22"),
])
def test_avg_text_truncates_toward_the_values_own_side_of_the_bar(x, expected):
    assert BAR == -0.15                       # the table above is written for this bar; a change fails here
    assert gph._avg_text(x) == expected


def test_avg_text_printed_value_is_never_on_the_other_side_of_the_bar():
    deltas = [k * 1e-6 for k in range(-1500, 1501, 3)] + [
        s * 10.0 ** -e for e in range(7, 14) for s in (-1, 1)] + [0.0, 0.0005, -0.0005, 0.001,
                                                                    -0.001, 0.00049, -0.00049]
    for d in deltas:
        x = BAR + d
        printed = float(gph._avg_text(x))
        assert (printed <= BAR) == (x <= BAR), (x, gph._avg_text(x))


def test_avg_text_two_decimals_away_from_the_bar():
    for x in (-0.3, -0.19, -0.16, -0.14, -0.0, 0.05, 0.5, 0.999, -0.999):
        assert gph._avg_text(x) == f"{x:+.2f}", x


def test_the_bar_is_imported_not_typed():
    src = (ROOT / "stock_analyzer" / "grow_page_hold.py").read_text(encoding="utf-8")
    assert "NEWS_SENTIMENT_NEGATIVE" in src and "EARNINGS_IMMINENT_DAYS" in src
    assert "-0.15" not in src and "0.15" not in src


def test_a_crashed_page_check_leaves_the_composite_template_with_its_page_score():
    out = _apply("composite_skipped", {"composite_score": 63}, decision=_page(crashed=True))
    assert out["hold"]["reason"].endswith("this page's 10:41 AM read scores 68. "
                                          "Grow's read stands for today")
    assert "own checks couldn't run" not in out["hold"]["reason"]


def test_crash_clause_on_a_news_family_hold_replaces_the_page_read():
    out = _apply("news_skipped", _news_item(), decision=_page(crashed=True))
    assert out["hold"]["reason"] == (
        f"{T} holds it (its news reads negative, avg -0.18); this page's own checks couldn't run. "
        "Grow's read stands for today")


# ── import discipline ─────────────────────────────────────────────────────────
def test_module_imports_only_the_allowed_modules():
    tree = ast.parse((ROOT / "stock_analyzer" / "grow_page_hold.py").read_text(encoding="utf-8"))
    stock = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            if node.module.startswith("stock_analyzer"):
                tail = node.module.split(".")[1:]
                stock |= {tail[0]} if tail else {a.name for a in node.names}
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name.startswith("stock_analyzer."):
                    stock.add(a.name.split(".")[1])
    assert stock <= {"grow_veto_kind", "watchlist_lane", "tone_freshness", "score_text",
                     "constants"}, stock
    forbidden = {"analysis_fit_hold", "redeploy_buy_check", "stale_withhold", "buy_decision",
                 "entry_eligibility", "journal_read"}
    assert not stock & forbidden


def test_importing_the_module_does_not_load_entry_eligibility_no_cycle():
    code = ("import sys; import stock_analyzer.grow_page_hold; "
            "bad = [m for m in ('stock_analyzer.entry_eligibility', 'stock_analyzer.buy_decision', "
            "'stock_analyzer.analysis_fit_hold', 'stock_analyzer.redeploy_buy_check', "
            "'stock_analyzer.stale_withhold') if m in sys.modules]; "
            "assert not bad, bad; print('ok')")
    r = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), capture_output=True,
                       text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 0, r.stderr
    assert "ok" in r.stdout


# ── review SHOULDs (Opus, 2026-12-30) ─────────────────────────────────────────
def test_s1_an_unreadable_grow_list_is_not_read_never_none():
    """`none` reads as "Grow doesn't hold it"; a list Grow couldn't build says nothing (S1)."""
    item = {"ticker": "ABC", **_news_item()}
    assert watchlist_lane.grow_vetoes(_grow(news_skipped=[item])) is not None
    why = "🏠 Grow Today's lists aren't readable"
    bad = []
    g = _grow(news_skipped=[item]); g["macro_blocked_picks"] = None; bad.append(g)
    g = _grow(news_skipped=[item]); g["sector_blocked_picks"] = "nope"; bad.append(g)
    g = _grow(news_skipped=[item]); del g["overflow_picks"]; bad.append(g)               # an always key
    g = _grow(news_skipped=[item]); del g["price_held_picks"]; bad.append(g)
    bad.append(_grow(price_held_picks=[{"reason": "no ticker"}]))                        # an item with no ticker
    bad.append(_grow(composite_skipped=[None]))
    bad.append(_grow(group_held_picks="x"))
    for g in bad:
        assert watchlist_lane.grow_vetoes(g) is None
        assert _decide(g) == {"state": "not_read", "why": why}, g
    # an absent group key (the group pass didn't run) is readable
    g = _grow(news_skipped=[item])
    for k in watchlist_lane._GROUP_VETO_KEYS:
        del g[k]
    assert watchlist_lane.grow_vetoes(g) is not None
    assert _decide(g)["state"] == "firm"


def test_s2_not_read_carries_its_cause_into_grow_page(monkeypatch, caplog):
    out = gph.apply(_page(), {"state": "not_read", "why": "🏠 Home's list isn't from today"},
                    page_facts=FACTS)
    assert out["grow_page"]["state"] == "not_read"
    assert out["grow_page"]["reason"] == "🏠 Home's list isn't from today"
    assert gph.apply(_page(), {"state": "not_read"}, page_facts=FACTS)["grow_page"]["reason"] is None
    assert gph.apply(_page(), None, page_facts=FACTS)["grow_page"]["reason"] is None
    # end to end through decide
    d = _decide(_grow(), memo_date="2026-12-29")
    assert gph.apply(_page(), d, page_facts=FACTS)["grow_page"]["reason"] == d["why"]

    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(gph, "_build_hold", boom)
    with caplog.at_level(logging.ERROR, logger="stock_analyzer.grow_page_hold"):
        out = gph.apply(_page(), _gd("news_skipped", _news_item()), page_facts=FACTS)
    assert out["grow_page"]["state"] == "not_read"
    assert out["grow_page"]["reason"] == "the check crashed"


def test_s3_a_held_day_is_none_with_day_hold_and_apply_carries_it():
    day = {"check": "tone_not_today", "reason": "before the open", "clears_when": "09:30"}
    g = _grow(entry_hold=day)
    d = _decide(g)
    assert d == {"state": "none", "day_hold": True}
    out = gph.apply(_page(), d, page_facts=FACTS)
    assert out["grow_page"]["state"] == "none" and out["grow_page"]["day_hold"] is True
    # no entry_hold (or a non-dict): plain none, no day_hold
    for g in (_grow(), _grow(entry_hold=None), _grow(entry_hold="x")):
        d = _decide(g)
        assert d == {"state": "none"}
        assert gph.apply(_page(), d, page_facts=FACTS)["grow_page"]["day_hold"] is False
    # the trend hold sets entry_hold AND fills trend_held_picks: the firm item is still read
    g = _grow(entry_hold=day, trend_held_picks=[{"ticker": "ABC", "check": "trend", "reason": "t"}])
    assert _decide(g)["state"] == "firm"
    # a held day with a book item the page can't read stays none + day_hold only when nothing firm
    g = _grow(entry_hold=day)
    g["macro_blocked_picks"] = None                    # unreadable list on a held day: still the day hold
    assert _decide(g) == {"state": "none", "day_hold": True}


def test_s3_the_entry_hold_key_is_the_builders_real_key():
    src = (ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    assert re.search(r'"entry_hold":\s*_entry_hold,', src) and "def _entry_hold_return" in src
    assert "entry_hold" in (ROOT / "stock_analyzer" / "watchlist_lane.py").read_text(encoding="utf-8")


def test_s4_the_news_gate_id_is_a_real_ledgered_gate():
    from stock_analyzer import gate_held_buys, gate_registry
    assert gph._NEWS_GATE == "G-30"
    assert gph._NEWS_GATE in gate_registry.GATE_IDS
    assert gph._NEWS_GATE in gate_held_buys.HELD_CALL_GATES["new_pick"]


def test_s4_item_keys_read_here_are_the_ones_grow_builds():
    """No pure builder exists (the items are built inline in `_grow_today`), so pin the key names
    against the producer's source blocks."""
    src = (ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")

    def block(marker, span=900):
        i = src.index(marker)
        return src[i:i + span]
    assert '"earn_days"' in block("earnings_waiting.append({")
    assert '"composite_score"' in block("composite_skipped.append({")
    g30 = block('_rv_item.update({')
    assert '"gate_id"' in g30 and '"G-30"' in g30 and '"gate_value"' in g30


def test_s5_tripwire_lists_stale_withhold_files_on_neither_side():
    """A new Grow list that stale_withhold files on neither side counts there as BOOK. These three are
    the known gap (register row RedeployGrowHoldClassSplit): grow_page_hold reads composite and trend
    as MARKET, and etf_screened_out is PAGE_SKIP. A fourth key, or a closed gap, fails here."""
    from stock_analyzer import stale_withhold as sw
    assert set(watchlist_lane.VETO_KEYS) - (sw._GROW_MARKET_BUCKETS | sw._GROW_BOOK_BUCKETS) == {
        "composite_skipped", "trend_held_picks", "etf_screened_out"}


def test_nit_page_earnings_days_use_the_plural_helper():
    assert gph._plural(1, "day") == "1 day" and gph._plural(21, "day") == "21 days"
    src = (ROOT / "stock_analyzer" / "grow_page_hold.py").read_text(encoding="utf-8")
    assert "has them in {_plural(d, 'day')}" in src


def test_nit_apply_is_idempotent():
    once = _apply("news_skipped", _news_item(), decision=_page(holds=[_ph("stretch")]))
    again = gph.apply(once, _gd("news_skipped", _news_item()), page_facts=FACTS)
    assert again == once and again is not once
    assert [h["check"] for h in again["holds"]].count("grow_held") == 1
    # also behind a sold_today hold
    sold = _page(holds=[_ph("sold_today", "sold")])
    once = _apply("news_skipped", _news_item(), decision=sold)
    assert gph.apply(once, _gd("news_skipped", _news_item()), page_facts=FACTS) == once


def test_bear_tone_is_a_held_day_like_entry_hold():
    """`watchlist_lane.email_gate` reads entry_hold, then `tone == "bear"`, then the lists: a bear day
    is a held day (its lists are emptied), so "none" there carries day_hold and the S1 readability
    check is skipped."""
    d = _decide(_grow(tone="bear"))
    assert d == {"state": "none", "day_hold": True}
    assert gph.apply(_page(), d, page_facts=FACTS)["grow_page"]["day_hold"] is True
    # an unreadable list on a bear day is still the day hold, never "lists aren't readable"
    g = _grow(tone="bear")
    g["macro_blocked_picks"] = None
    assert _decide(g) == {"state": "none", "day_hold": True}
    del g["overflow_picks"]
    assert _decide(g) == {"state": "none", "day_hold": True}
    # a firm item on a bear day is still read
    g = _grow(tone="bear", news_skipped=[{"ticker": "ABC", **_news_item()}])
    assert _decide(g)["state"] == "firm"
    # any other tone: no day hold (and the S1 check applies)
    for tone in ("flat", "bull", None, "BEAR", ["bear"]):
        assert _decide(_grow(tone=tone)) == {"state": "none"}, tone
    bad = _grow(tone="flat")
    bad["macro_blocked_picks"] = None
    assert _decide(bad)["state"] == "not_read"
    # the same day-hold order as email_gate
    for g, state in ((_grow(tone="bear"), "held"), (_grow(entry_hold={"reason": "x"}), "held"),
                     (_grow(tone="flat"), "ok")):
        assert watchlist_lane.email_gate(g)["state"] == state


def test_the_bear_tone_label_matches_the_producers():
    src = (ROOT / "stock_analyzer" / "watchlist_lane.py").read_text(encoding="utf-8")
    assert f'grow.get("tone") == "{gph._TONE_BEAR}"' in src
    src = (ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    assert re.search(r'"tone":\s*"' + re.escape(gph._TONE_BEAR) + r'",', src)

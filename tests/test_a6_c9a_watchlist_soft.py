"""A6 C9a-1 (lead, failing first; spec c:/tmp/a6_handoff/a6_c9_spec.md "C9a REVISED SPEC", owner U1
2026-12-24): 📋 Watchlist's three size hedges are DELETED with no replacement text and no size multiplier,
and the one soft caution that stays (the Grow Today sector-overlap caution) is withheld after a trade.

U1 (stock_analyzer/watchlist_advisor.py `_portfolio_risk_gate`): the "consider a half-size entry" line
(SECTOR_ELEVATED <= sector < SECTOR_CEILING), the "use conservative sizing" line (portfolio beta over
PORTFOLIO_BETA_ELEVATED and ticker beta over TICKER_BETA_HIGH) and the "Active HIGH risk alert ... consider
sizing down" block are gone. ENTER_NOW and its size are the decision; the hard gates are unchanged.

watchlist_offline.decide(*, brief_offline, grow_sectors): the Risk Advisor legs are gone; one banner when the
Brief is offline or Grow Today's sectors are unread.

coord_freshness: `_risk_high_alerts_cache` leaves the `wl` surface (it stays registered: the sidebar badge).

stale_withhold Part 10: `watchlist_soft` hands the advisor the Grow Today sector set only when it still
stands; after a trade (a CHANGED book, an UNREAD one, or a STALE `_grow_today_sectors_cache`) the caution's
input is withheld and the card says so (`watchlist_soft_line`). The sector-overlap caution is a SOFT line
only: withholding it never changes the card's action.

No network, no DB, no live clock."""
import ast
import importlib.util
import inspect
import json
import pathlib
import re

import pytest

from stock_analyzer import coord_freshness as cf
from stock_analyzer import stale_withhold as sw
from stock_analyzer import watchlist_advisor as wa
from stock_analyzer import watchlist_offline as wo
from stock_analyzer.constants import (
    PORTFOLIO_BETA_CEILING,
    PORTFOLIO_BETA_ELEVATED,
    SECTOR_CEILING,
    SECTOR_ELEVATED,
    TICKER_BETA_CRITICAL,
    TICKER_BETA_HIGH,
)
from stock_analyzer.watchlist_advisor import _portfolio_risk_gate, build_watchlist_recommendation
from tests._ast_cache import shared_tree
from tests.test_a6_c5_signals import _changed, _cur, _view
from tests.test_stale_withhold_c1b import _act, _book
from tests.test_watchlist_entry_page import BEAR, _ctx, _data

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = _ROOT / "app.py"
_ADVISOR = _ROOT / "stock_analyzer" / "watchlist_advisor.py"
_BASELINE = _ROOT / "scripts" / "antipattern_baseline.json"

# the gate script lives in scripts/, not the package: loaded by path (tests/test_risk_card_decision.py idiom)
_spec = importlib.util.spec_from_file_location("check_antipatterns", _ROOT / "scripts" / "check_antipatterns.py")
_ca = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_ca)

_REFRESH = "🔄 Refresh from Home."
_NOUN = "sector-overlap caution"
_L_CHANGED = ("No sector-overlap caution decision: your holdings or sectors changed after "
              "🏠 Home's last check. 🔄 Refresh from Home.")
_L_UNREAD = ("No sector-overlap caution decision: 🏠 Home hasn't checked today's holdings yet. "
             "🔄 Refresh from Home.")
_L_NONE = "No sector-overlap caution decision today: the check couldn't run."
_OVERLAP_TECH = ("Daily Briefing → Grow Today is also recommending a **Technology** pick today. "
                 "Opening both stacks sector exposure — pick the higher-conviction setup, "
                 "or wait a day so each sector trade gets evaluated on its own merits.")
_HEDGE_PHRASES = ("half-size", "conservative sizing", "sizing down", "active high risk alert", "consider")
_BAD_CHARS = re.compile(r"\$|\*\*|\d|<|>")


# ── fixtures ─────────────────────────────────────────────────────────────────

def _ctx_gate(sector_wt=5.0, **over):
    c = {"sector_weight_pct": sector_wt, "sector_of_ticker": "Technology"}
    c.update(over)
    return c


def _read_current():
    return _cur(_view(_act("deterioration_exit", "AAA")))


def _read_unread():
    return {"view": None, "why": "stale", "book": _book(sw.UNREAD, None, None), "partial": None}


def _read_offline():
    return {"view": None, "why": "offline", "book": _book(sw.OFFLINE, None, None), "partial": None}


def _soft(read, grow=("Technology",), fresh=cf.FRESH, tickers=None):
    return sw.watchlist_soft(read, grow_sectors=list(grow) if isinstance(grow, tuple) else grow,
                             grow_freshness=fresh, grow_sector_tickers=tickers)


def _withheld(reason, line, refresh):
    return {"grow_sectors": set(), "grow_sector_tickers": None, "withheld": True,
            "reason": reason, "line": line, "refresh": refresh}


def _all_strings(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for v in o.values():
            yield from _all_strings(v)
    elif isinstance(o, (list, tuple, set, frozenset)):
        for v in o:
            yield from _all_strings(v)


def _card(pctx, tone=None, ticker="XYZ"):
    """A real Watchlist card: ENTER_NOW (flat / no entry check) or ENTRY_HELD (bear tone)."""
    if tone is None:
        return build_watchlist_recommendation(ticker, _data(), portfolio_ctx=pctx)
    return build_watchlist_recommendation(ticker, _data(), portfolio_ctx=pctx,
                                          entry_ctx=_ctx(tone_state=tone))


_BETA_PAIR_ENTER = dict(portfolio_beta=PORTFOLIO_BETA_ELEVATED + 0.05)     # below the hard pair
_BETA_PAIR_DATA = {"risk_metrics": {"beta": TICKER_BETA_HIGH + 0.1}}       # below the hard pair


# ═══ 1. sector band: no soft line, hard gate unchanged ═══════════════════════

@pytest.mark.parametrize("wt", [SECTOR_ELEVATED, SECTOR_ELEVATED + 2.0, SECTOR_CEILING - 0.01])
def test_sector_band_below_the_ceiling_returns_no_gate(wt):
    assert _portfolio_risk_gate(1.0, _ctx_gate(wt), "XYZ") is None


@pytest.mark.parametrize("wt", [0.0, SECTOR_ELEVATED - 0.01, 5.0])
def test_sector_below_the_elevated_line_returns_no_gate_control(wt):
    assert _portfolio_risk_gate(1.0, _ctx_gate(wt), "XYZ") is None


@pytest.mark.parametrize("wt", [SECTOR_CEILING, SECTOR_CEILING + 0.01, SECTOR_CEILING + 5.0])
def test_sector_at_or_over_the_ceiling_is_still_a_hard_sector_gate(wt):
    g = _portfolio_risk_gate(1.0, _ctx_gate(wt), "XYZ")
    assert g["severity"] == "hard" and g["kind"] == "sector"
    assert g["gate_value"] == wt and g["gate_threshold"] == SECTOR_CEILING


# ═══ 2. beta pair: no soft line, hard gate unchanged ═════════════════════════

@pytest.mark.parametrize("port,tick", [
    (PORTFOLIO_BETA_ELEVATED + 0.05, TICKER_BETA_HIGH + 0.1),         # the old soft pair
    (PORTFOLIO_BETA_ELEVATED + 0.01, TICKER_BETA_HIGH + 0.01),        # just over both soft lines
    (PORTFOLIO_BETA_CEILING, TICKER_BETA_CRITICAL + 0.5),             # port beta AT the ceiling is not over it
    (PORTFOLIO_BETA_CEILING + 0.01, TICKER_BETA_CRITICAL),            # ticker beta AT critical is not over it
    (PORTFOLIO_BETA_ELEVATED + 0.05, TICKER_BETA_CRITICAL + 0.1),     # ticker over critical, port under ceiling
])
def test_beta_pair_below_the_hard_pair_returns_no_gate(port, tick):
    assert _portfolio_risk_gate(tick, _ctx_gate(5.0, portfolio_beta=port), "XYZ") is None


def test_beta_pair_above_the_hard_pair_is_still_a_hard_beta_gate():
    g = _portfolio_risk_gate(TICKER_BETA_CRITICAL + 0.01,
                             _ctx_gate(5.0, portfolio_beta=PORTFOLIO_BETA_CEILING + 0.01), "XYZ")
    assert g["severity"] == "hard" and g["kind"] == "beta"
    assert g["gate_value"] == pytest.approx(TICKER_BETA_CRITICAL + 0.01)
    assert g["gate_threshold"] == TICKER_BETA_CRITICAL


# ═══ 3. active HIGH risk alerts are no longer read ═══════════════════════════

@pytest.mark.parametrize("alerts", [["Beta too high"], ["Beta too high", "Sharpe low", "Drawdown"], [""]])
def test_active_high_risk_alerts_are_ignored(alerts):
    assert _portfolio_risk_gate(1.0, _ctx_gate(5.0, active_high_risk_alerts=alerts), "XYZ") is None


def test_overlap_with_alerts_carries_the_overlap_text_only():
    base = _ctx_gate(5.0, grow_today_sectors={"Technology"})
    plain = _portfolio_risk_gate(1.0, base, "XYZ")
    assert plain == {"severity": "soft", "kind": "mixed", "reason": _OVERLAP_TECH}
    with_alerts = _portfolio_risk_gate(
        1.0, {**base, "active_high_risk_alerts": ["Beta too high", "Sharpe low"]}, "XYZ")
    assert with_alerts == plain
    assert "Active HIGH" not in with_alerts["reason"] and "Beta too high" not in with_alerts["reason"]


# ═══ 4. no size multiplier ═══════════════════════════════════════════════════

@pytest.mark.parametrize("name,pctx,data_over", [
    ("sector_elevated", _ctx_gate(SECTOR_ELEVATED), {}),
    ("sector_27", _ctx_gate(27.0), {}),
    ("sector_just_under_ceiling", _ctx_gate(SECTOR_CEILING - 0.01), {}),
    ("beta_pair", _ctx_gate(5.0, **_BETA_PAIR_ENTER), _BETA_PAIR_DATA),
    ("alerts", _ctx_gate(5.0, active_high_risk_alerts=["Beta too high"]), {}),
    ("everything", _ctx_gate(27.0, active_high_risk_alerts=["x"], **_BETA_PAIR_ENTER), _BETA_PAIR_DATA),
])
def test_a_card_in_the_old_hedge_zones_is_the_same_card_as_a_clean_one(name, pctx, data_over):
    clean = build_watchlist_recommendation("XYZ", _data(**data_over), portfolio_ctx=_ctx_gate(5.0))
    card = build_watchlist_recommendation("XYZ", _data(**data_over), portfolio_ctx=pctx)
    assert clean["action"] == "ENTER_NOW"
    assert card["action"] == "ENTER_NOW"
    assert card["portfolio_caution"] is None
    assert card == clean          # same text, same sizing keys, same everything


# ═══ 5. no hedge text anywhere on the card ═══════════════════════════════════

_HEDGE_CASES = [
    _ctx_gate(SECTOR_ELEVATED),
    _ctx_gate(SECTOR_CEILING - 0.01),
    _ctx_gate(5.0, **_BETA_PAIR_ENTER),
    _ctx_gate(5.0, active_high_risk_alerts=["Beta too high", "Sharpe low"]),
    _ctx_gate(30.0, active_high_risk_alerts=["Beta too high"], **_BETA_PAIR_ENTER),
]


@pytest.mark.parametrize("tone", [None, BEAR], ids=["enter_now", "entry_held_bear"])
@pytest.mark.parametrize("pctx", _HEDGE_CASES)
def test_no_card_string_carries_a_size_hedge(pctx, tone):
    data = _data(**_BETA_PAIR_DATA)
    card = (build_watchlist_recommendation("XYZ", data, portfolio_ctx=pctx) if tone is None else
            build_watchlist_recommendation("XYZ", data, portfolio_ctx=pctx,
                                           entry_ctx=_ctx(tone_state=tone)))
    assert card["action"] == ("ENTER_NOW" if tone is None else "ENTRY_HELD")
    assert card["portfolio_caution"] is None
    for s in _all_strings(card):
        low = s.lower()
        for phrase in _HEDGE_PHRASES:
            assert phrase not in low, (phrase, s)


# ═══ 6. firing controls: the two soft lines that stay ════════════════════════

def test_overlap_soft_line_still_fires_on_a_card():
    card = _card(_ctx_gate(5.0, grow_today_sectors={"Technology"}))
    assert card["action"] == "ENTER_NOW"
    assert card["portfolio_caution"] == _OVERLAP_TECH


def test_overlap_soft_line_still_fires_on_a_held_card():
    card = _card(_ctx_gate(5.0, grow_today_sectors={"Technology"}), tone=BEAR)
    assert card["action"] == "ENTRY_HELD"
    assert card["portfolio_caution"] == _OVERLAP_TECH


def test_overlap_skips_when_the_grow_pick_is_this_ticker_control():
    g = _portfolio_risk_gate(1.0, _ctx_gate(5.0, grow_today_sectors={"Technology"},
                                            grow_today_sector_tickers={"Technology": {"XYZ"}}), "XYZ")
    assert g is None


def test_provider_label_soft_lines_still_fire():
    g = _portfolio_risk_gate(1.0, _ctx_gate(5.0, sector_label_source="provider"), "XYZ")
    assert g == {"severity": "soft", "kind": "mixed", "reason": (
        "Sector taken from the provider label (Technology); the curated sector ceiling may "
        "undercount. Add this ticker to the curated sector map for an exact check.")}
    g = _portfolio_risk_gate(1.0, _ctx_gate(5.0, sector_label_source="translated",
                                            sector_provider_label="Information Technology"), "XYZ")
    assert g == {"severity": "soft", "kind": "mixed", "reason": (
        "Sector taken from the provider label (Information Technology → Technology); add it to the "
        "curated sector map to confirm.")}


def test_overlap_and_provider_lines_join_with_a_space_and_nothing_else():
    g = _portfolio_risk_gate(1.0, _ctx_gate(27.0, grow_today_sectors={"Technology"},
                                            sector_label_source="provider",
                                            active_high_risk_alerts=["x"]), "XYZ")
    assert g["reason"] == (
        _OVERLAP_TECH + " Sector taken from the provider label (Technology); the curated sector "
        "ceiling may undercount. Add this ticker to the curated sector map for an exact check.")


# ═══ 7. source pins ══════════════════════════════════════════════════════════

def test_advisor_source_has_no_alert_key_and_no_hedge_constants_or_text():
    src = _ADVISOR.read_text(encoding="utf-8")
    assert "active_high_risk_alerts" not in src
    for name in ("SECTOR_ELEVATED", "PORTFOLIO_BETA_ELEVATED", "TICKER_BETA_HIGH"):
        assert name not in src, name
    for lit in ("consider a half-size entry", "use conservative sizing", "consider sizing down"):
        assert lit not in src, lit


def test_advisor_still_imports_the_hard_gate_constants_control():
    src = _ADVISOR.read_text(encoding="utf-8")
    for name in ("SECTOR_CEILING", "PORTFOLIO_BETA_CEILING", "TICKER_BETA_CRITICAL"):
        assert name in src, name


# ═══ 8. watchlist_offline ════════════════════════════════════════════════════

_LINE_BRIEF = ("Today's Brief couldn't be built — open 🏠 Home to rebuild it. Until it is, the "
               "sector-overlap caution on Ready to Enter can't run.")
_LINE_SECTORS = ("Grow Today's sectors couldn't be read, so the sector-overlap caution on "
                 "Ready to Enter can't run — open 🏠 Home to rebuild today's Brief.")
_TITLE_CAUTIONS = "⚠ A Ready to Enter caution can't run"
_FOOTER = "The Watchlist still shows stock-level signals; only this cross-check is off."


def test_offline_literals():
    assert wo.TITLE_BRIEF == "⚠ Today's Brief offline"
    assert wo.TITLE_CAUTIONS == _TITLE_CAUTIONS
    assert wo.LINE_BRIEF == _LINE_BRIEF
    assert wo.LINE_SECTORS == _LINE_SECTORS
    assert wo.LINE_FOOTER == _FOOTER


def test_offline_risk_advisor_lines_are_deleted():
    assert not hasattr(wo, "LINE_RISK_UNMEASURED")
    assert not hasattr(wo, "LINE_RISK_ADVISOR")


def test_offline_decide_signature_is_two_keyword_only_args():
    params = inspect.signature(wo.decide).parameters
    assert list(params) == ["brief_offline", "grow_sectors"]
    assert all(p.kind is inspect.Parameter.KEYWORD_ONLY for p in params.values())


def test_offline_kept_helpers_still_there_control():
    assert wo._UNMEASURED_NOTE_OPENS == "Portfolio risk can't be measured"
    assert callable(wo.todays_risk_coverage) and callable(wo._unmeasured)


@pytest.mark.parametrize("grow", [[], ["Technology"], set(), {"Technology"}, ("Energy",), "junk", 7, {}])
def test_offline_no_banner_when_the_brief_is_up_and_sectors_were_read(grow):
    assert wo.decide(brief_offline=False, grow_sectors=grow) is None


@pytest.mark.parametrize("brief", [False, None, 0, ""])
def test_offline_unread_sectors_alone_state_the_sectors_line(brief):
    assert wo.decide(brief_offline=brief, grow_sectors=None) == {
        "title": _TITLE_CAUTIONS, "lines": [_LINE_SECTORS, _FOOTER]}


@pytest.mark.parametrize("grow", [None, [], ["Technology"]])
def test_offline_a_failed_brief_names_the_brief_not_the_sectors(grow):
    assert wo.decide(brief_offline=True, grow_sectors=grow) == {
        "title": "⚠ Today's Brief offline", "lines": [_LINE_BRIEF, _FOOTER]}


class _BoomBool:
    def __bool__(self):
        raise RuntimeError("x")


def test_offline_a_junk_input_reads_as_the_sectors_banner_never_raises():
    assert wo.decide(brief_offline=_BoomBool(), grow_sectors=[]) == {
        "title": _TITLE_CAUTIONS, "lines": [_LINE_SECTORS, _FOOTER]}


# ═══ 9. watchlist_soft: constants and the standing leg ═══════════════════════

def test_soft_wordings_are_pinned():
    assert sw._WL_SOFT_NOUN == _NOUN
    assert sw._WL_SOFT_NONE == _L_NONE
    assert sw.text("changed", noun=sw._WL_SOFT_NOUN) == _L_CHANGED
    assert sw.text("unread", noun=sw._WL_SOFT_NOUN) == _L_UNREAD


@pytest.mark.parametrize("raw", [["Technology", "Energy"], ("Technology", "Energy"),
                                 {"Technology", "Energy"}, frozenset({"Technology", "Energy"})])
def test_a_current_book_with_a_fresh_cache_stands_and_equals_the_old_set_of_raw(raw):
    s = sw.watchlist_soft(_read_current(), grow_sectors=raw, grow_freshness=cf.FRESH,
                          grow_sector_tickers=None)
    assert s == {"grow_sectors": set(raw), "grow_sector_tickers": None, "withheld": False,
                 "reason": None, "line": None, "refresh": False}
    assert isinstance(s["grow_sectors"], set)


def test_a_clean_empty_list_stands_as_an_empty_set_not_a_withhold():
    s = _soft(_read_current(), grow=[])
    assert s == {"grow_sectors": set(), "grow_sector_tickers": None, "withheld": False,
                 "reason": None, "line": None, "refresh": False}


def test_a_standing_leg_passes_the_ticker_map_through_and_does_not_mutate_the_input():
    raw = ["Technology"]
    tk = {"Technology": {"XYZ"}}
    s = sw.watchlist_soft(_read_current(), grow_sectors=raw, grow_freshness=cf.FRESH,
                          grow_sector_tickers=tk)
    assert s["grow_sector_tickers"] == {"Technology": {"XYZ"}}
    assert s["grow_sectors"] == {"Technology"}
    assert raw == ["Technology"] and tk == {"Technology": {"XYZ"}}


def test_the_ticker_map_defaults_to_none():
    s = sw.watchlist_soft(_read_current(), grow_sectors=["Technology"], grow_freshness=cf.FRESH)
    assert s["grow_sector_tickers"] is None and s["withheld"] is False


def test_the_standing_set_feeds_the_advisor_exactly_as_the_old_set_of_raw_did():
    raw = ["Technology"]
    soft = sw.watchlist_soft(_read_current(), grow_sectors=raw, grow_freshness=cf.FRESH,
                             grow_sector_tickers={"Energy": {"AAA"}})
    old = _card(_ctx_gate(5.0, grow_today_sectors=set(raw),
                          grow_today_sector_tickers={"Energy": {"AAA"}}))
    new = _card(_ctx_gate(5.0, grow_today_sectors=soft["grow_sectors"],
                          grow_today_sector_tickers=soft["grow_sector_tickers"]))
    assert new == old
    assert new["portfolio_caution"] == _OVERLAP_TECH


# ═══ 10. watchlist_soft: withheld legs ═══════════════════════════════════════

def test_a_changed_book_withholds_as_changed_with_the_refresh_button():
    s = sw.watchlist_soft(_changed(), grow_sectors=["Technology"], grow_freshness=cf.FRESH,
                          grow_sector_tickers={"Technology": {"AAA"}})
    assert s == _withheld("changed", _L_CHANGED, True)


def test_an_unread_book_withholds_as_unread_with_the_refresh_button():
    s = sw.watchlist_soft(_read_unread(), grow_sectors=["Technology"], grow_freshness=cf.FRESH,
                          grow_sector_tickers={"Technology": {"AAA"}})
    assert s == _withheld("unread", _L_UNREAD, True)


def test_a_current_book_with_a_stale_grow_cache_withholds_as_changed():
    s = sw.watchlist_soft(_read_current(), grow_sectors=["Technology"], grow_freshness=cf.STALE,
                          grow_sector_tickers={"Technology": {"AAA"}})
    assert s == _withheld("changed", _L_CHANGED, True)


def test_a_current_book_with_a_stale_cache_and_unread_sectors_is_changed_not_none():
    assert _soft(_read_current(), grow=None, fresh=cf.STALE) == _withheld("changed", _L_CHANGED, True)


def test_the_book_leg_outranks_the_cache_legs_in_the_stated_order():
    # CHANGED beats an unread cache and a stale one; UNREAD beats a stale one
    assert _soft(_changed(), grow=None, fresh=cf.FRESH) == _withheld("changed", _L_CHANGED, True)
    assert _soft(_changed(), grow=None, fresh=cf.STALE) == _withheld("changed", _L_CHANGED, True)
    assert _soft(_read_unread(), grow=None, fresh=cf.FRESH) == _withheld("unread", _L_UNREAD, True)
    assert _soft(_read_unread(), grow=["Technology"], fresh=cf.STALE) == _withheld("unread", _L_UNREAD, True)


def test_a_withheld_leg_drops_the_ticker_map_even_when_one_is_passed():
    for read, fresh in ((_changed(), cf.FRESH), (_read_unread(), cf.FRESH), (_read_current(), cf.STALE)):
        s = _soft(read, grow=["Technology"], fresh=fresh, tickers={"Technology": {"AAA"}})
        assert s["grow_sector_tickers"] is None and s["grow_sectors"] == set()
        assert s["withheld"] is True


# ═══ 11. watchlist_soft: unreadable sectors ("none") ═════════════════════════

class _BadList(list):
    def __iter__(self):
        raise RuntimeError("x")


@pytest.mark.parametrize("raw", [
    None, "Technology", "", ["Technology", 3], ["Technology", None], [1], (1,), [["Technology"]], [{}],
    {"Technology": 1}, {}, 7, 1.5, True, object(),
])
def test_unreadable_sectors_on_a_current_fresh_book_say_the_check_couldnt_run(raw):
    s = sw.watchlist_soft(_read_current(), grow_sectors=raw, grow_freshness=cf.FRESH,
                          grow_sector_tickers={"Technology": {"AAA"}})
    assert s == _withheld("none", _L_NONE, False)


def test_a_bare_string_is_never_split_into_letters():
    s = _soft(_read_current(), grow="Technology")
    assert s["reason"] == "none" and s["grow_sectors"] == set()


@pytest.mark.parametrize("fresh", [cf.FRESH, cf.ABSENT])
def test_an_offline_book_follows_the_cache_alone_and_stands(fresh):
    s = _soft(_read_offline(), grow=["Technology"], fresh=fresh, tickers={"Technology": {"AAA"}})
    assert s == {"grow_sectors": {"Technology"}, "grow_sector_tickers": {"Technology": {"AAA"}},
                 "withheld": False, "reason": None, "line": None, "refresh": False}


def test_an_offline_book_with_unread_sectors_says_none_without_a_refresh_button():
    assert _soft(_read_offline(), grow=None, fresh=cf.FRESH) == _withheld("none", _L_NONE, False)
    assert _soft(_read_offline(), grow=None, fresh=cf.ABSENT) == _withheld("none", _L_NONE, False)


def test_an_offline_book_with_a_stale_cache_is_still_changed():
    assert _soft(_read_offline(), grow=["Technology"], fresh=cf.STALE) == _withheld(
        "changed", _L_CHANGED, True)


@pytest.mark.parametrize("read", [None, "x", {}, 7, {"book": "x"}, {"book": {"state": "weird"}}])
@pytest.mark.parametrize("fresh", [cf.FRESH, cf.ABSENT])
def test_an_unknown_book_follows_the_cache_alone(read, fresh):
    s = _soft(read, grow=["Technology"], fresh=fresh)
    assert s == {"grow_sectors": {"Technology"}, "grow_sector_tickers": None,
                 "withheld": False, "reason": None, "line": None, "refresh": False}
    assert _soft(read, grow=None, fresh=fresh) == _withheld("none", _L_NONE, False)


@pytest.mark.parametrize("read", [None, "x", {}, {"book": {"state": "weird"}}])
def test_an_unknown_book_with_a_stale_cache_is_changed(read):
    assert _soft(read, grow=["Technology"], fresh=cf.STALE) == _withheld("changed", _L_CHANGED, True)


# ═══ 12. watchlist_soft never raises ═════════════════════════════════════════

class _Boom(dict):
    def get(self, *a, **k):
        raise RuntimeError("x")

    def __getitem__(self, k):
        raise RuntimeError("x")


# object() is an unknown book (not a dict), which stands on a FRESH cache (OQ1; test_an_unknown_book_follows_the_cache_alone); only a read whose access raises falls back.
@pytest.mark.parametrize("read", [_Boom(), _Boom(book={"state": sw.CURRENT})])
def test_a_read_that_raises_is_withheld_as_none(read):
    s = sw.watchlist_soft(read, grow_sectors=["Technology"], grow_freshness=cf.FRESH,
                          grow_sector_tickers={"Technology": {"AAA"}})
    assert s == _withheld("none", _L_NONE, False)


def test_sectors_that_raise_on_iteration_are_withheld_as_none():
    s = sw.watchlist_soft(_read_current(), grow_sectors=_BadList(["Technology"]),
                          grow_freshness=cf.FRESH, grow_sector_tickers={"Technology": {"AAA"}})
    assert s == _withheld("none", _L_NONE, False)


def test_unhashable_elements_do_not_raise_a_type_error():
    for raw in ([["a"]], [{"a": 1}], [[]], [set()]):
        s = _soft(_read_current(), grow=raw)
        assert s == _withheld("none", _L_NONE, False)


# ═══ 13. watchlist_soft_line ═════════════════════════════════════════════════

_KINDS = {
    "stands": lambda: _soft(_read_current()),
    "changed": lambda: _soft(_changed()),
    "unread": lambda: _soft(_read_unread()),
    "none": lambda: _soft(_read_current(), grow=None),
}
_LINE_OF = {"stands": None, "changed": _L_CHANGED, "unread": _L_UNREAD, "none": _L_NONE}
_REFRESH_OF = {"stands": False, "changed": True, "unread": True, "none": False}


@pytest.mark.parametrize("kind", sorted(_KINDS))
def test_each_soft_carries_the_pinned_line_and_refresh(kind):
    s = _KINDS[kind]()
    assert s["line"] == _LINE_OF[kind]
    assert s["refresh"] is _REFRESH_OF[kind]
    assert s["withheld"] is (kind != "stands")


@pytest.mark.parametrize("kind", sorted(_KINDS))
def test_enter_now_states_the_line_whatever_the_reason(kind):
    assert sw.watchlist_soft_line(_KINDS[kind](), "ENTER_NOW") == _LINE_OF[kind]


@pytest.mark.parametrize("kind", sorted(_KINDS))
def test_entry_held_states_the_line_only_when_a_refresh_is_offered(kind):
    expect = _LINE_OF[kind] if _REFRESH_OF[kind] else None
    assert sw.watchlist_soft_line(_KINDS[kind](), "ENTRY_HELD") == expect


@pytest.mark.parametrize("action", ["NEAR_ENTRY", "WAIT_ENTRY", "REMOVE", "HOLD_OFF_EARNINGS",
                                    "DATA_UNAVAILABLE", "enter_now", "", "x", None, 7])
@pytest.mark.parametrize("kind", sorted(_KINDS))
def test_every_other_action_gets_no_line(kind, action):
    assert sw.watchlist_soft_line(_KINDS[kind](), action) is None


@pytest.mark.parametrize("soft", [None, "x", {}, 7, [], {"line": 5, "refresh": True},
                                  {"line": None, "refresh": True}])
@pytest.mark.parametrize("action", ["ENTER_NOW", "ENTRY_HELD", "NEAR_ENTRY"])
def test_a_garbage_soft_never_raises_and_states_no_line(soft, action):
    assert sw.watchlist_soft_line(soft, action) is None


def test_a_hand_built_soft_line_is_relayed_verbatim_on_enter_now():
    assert sw.watchlist_soft_line({"line": "No x", "refresh": False}, "ENTER_NOW") == "No x"
    assert sw.watchlist_soft_line({"line": "No x", "refresh": True}, "ENTRY_HELD") == "No x"
    assert sw.watchlist_soft_line({"line": "No x", "refresh": False}, "ENTRY_HELD") is None


# ═══ 14. text hygiene and the refresh pairing ═══════════════════════════════

@pytest.mark.parametrize("kind", ["changed", "unread", "none"])
def test_withheld_lines_are_plain_decision_text(kind):
    line = _KINDS[kind]()["line"]
    assert line.startswith("No sector-overlap caution decision")
    assert not _BAD_CHARS.search(line), line
    low = " ".join(line.split()).lower()
    for phrase in _ca._DISCLAIMER_PHRASES:
        assert phrase not in low, (phrase, line)


@pytest.mark.parametrize("kind", sorted(_KINDS))
def test_refresh_is_offered_exactly_when_the_line_names_the_button(kind):
    s = _KINDS[kind]()
    assert s["refresh"] is (_REFRESH in (s["line"] or ""))


# ═══ 15. withheld never yields the Grow Today overlap text; the action is unchanged ═══

def test_a_withheld_leg_never_yields_the_overlap_caution_and_the_action_is_the_same():
    stands = _soft(_read_current(), tickers={"Technology": {"AAA"}})
    base = _card(_ctx_gate(5.0, grow_today_sectors=stands["grow_sectors"],
                           grow_today_sector_tickers=stands["grow_sector_tickers"]))
    assert base["action"] == "ENTER_NOW"
    assert "Grow Today is also recommending" in base["portfolio_caution"]      # firing control
    for kind in ("changed", "unread", "none"):
        s = _KINDS[kind]()
        card = _card(_ctx_gate(5.0, grow_today_sectors=s["grow_sectors"],
                               grow_today_sector_tickers=s["grow_sector_tickers"]))
        assert card["action"] == base["action"]
        assert card["portfolio_caution"] is None
        assert not any("Grow Today is also recommending" in t for t in _all_strings(card))


def test_a_withheld_leg_on_a_held_card_keeps_the_held_action():
    s = _KINDS["changed"]()
    card = _card(_ctx_gate(5.0, grow_today_sectors=s["grow_sectors"],
                           grow_today_sector_tickers=s["grow_sector_tickers"]), tone=BEAR)
    assert card["action"] == "ENTRY_HELD" and card["portfolio_caution"] is None


# ═══ 16. app.py wiring (📋 Watchlist page) ═══════════════════════════════════

_APP_SRC = None


def _src():
    global _APP_SRC
    if _APP_SRC is None:
        _APP_SRC = _APP.read_text(encoding="utf-8")
    return _APP_SRC


def _wl_segment_text():
    src = _src()
    start = src.index('elif page == "📋 Watchlist":')
    end = src.index("# PAGE — THESIS", start)
    return src[start:end]


def _wl_if():
    tree = shared_tree(_APP)
    hits = [n for n in ast.walk(tree)
            if isinstance(n, ast.If) and isinstance(n.test, ast.Compare)
            and ast.unparse(n.test) == "page == '📋 Watchlist'"]
    assert len(hits) == 1
    return hits[0]


def _wl_nodes():
    return [n for stmt in _wl_if().body for n in ast.walk(stmt)]


def _calls(nodes, dotted):
    return [n for n in nodes if isinstance(n, ast.Call) and ast.unparse(n.func) == dotted]


def test_the_segment_is_found_and_non_trivial():
    seg = _wl_segment_text()
    assert "build_watchlist_recommendation(" in seg and "for _wr in _wl_view:" in seg
    assert len(_wl_nodes()) > 1000


def test_no_alert_cache_or_alert_key_on_the_watchlist_page():
    seg = _wl_segment_text()
    assert "_risk_high_alerts_cache" not in seg
    assert "active_high_risk_alerts" not in seg
    assert "_wl_high_alerts" not in seg
    consts = {n.value for n in _wl_nodes() if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    assert "_risk_high_alerts_cache" not in consts and "active_high_risk_alerts" not in consts


def test_decide_gets_exactly_the_two_inputs():
    calls = _calls(_wl_nodes(), "watchlist_offline.decide")
    assert len(calls) == 1
    assert sorted(k.arg for k in calls[0].keywords) == ["brief_offline", "grow_sectors"]
    assert calls[0].args == []


def test_the_grow_sectors_cache_is_read_with_get_or_offline_and_never_collapsed():
    nodes = _wl_nodes()
    reads = [c for c in _calls(nodes, "_get_or_offline")
             if [ast.unparse(a) for a in c.args] == ["st.session_state", "'_grow_today_sectors_cache'"]]
    assert len(reads) == 1
    assert "set(_wl_grow_sectors_raw or [])" not in _wl_segment_text()
    assert all(ast.unparse(c) != "set(_wl_grow_sectors_raw or [])" for c in _calls(nodes, "set"))


def test_exactly_one_soft_read_before_the_card_build_and_one_verified_act_read():
    nodes = _wl_nodes()
    soft_calls = _calls(nodes, "stale_withhold.watchlist_soft")
    builds = _calls(nodes, "build_watchlist_recommendation")
    assert len(soft_calls) == 1 and len(builds) == 1
    assert soft_calls[0].lineno < builds[0].lineno
    assert len(_calls(nodes, "_verified_act_today_read")) == 1
    kw = {k.arg: k.value for k in soft_calls[0].keywords}
    assert sorted(kw) == ["grow_freshness", "grow_sector_tickers", "grow_sectors"]
    assert ast.unparse(kw["grow_sectors"]) == "_wl_grow_sectors_raw"
    assert ast.unparse(kw["grow_sector_tickers"]) == "_wl_gt_sector_tickers"
    consts = {n.value for n in ast.walk(kw["grow_freshness"])
              if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    assert "_grow_today_sectors_cache" in consts
    assert any(ast.unparse(c.func).endswith("classify") for c in ast.walk(kw["grow_freshness"])
               if isinstance(c, ast.Call))


def test_pctx_takes_the_soft_values_and_drops_the_alerts():
    assigns = [n for n in _wl_nodes() if isinstance(n, ast.Assign) and isinstance(n.value, ast.Dict)
               and any(isinstance(t, ast.Name) and t.id == "_wl_pctx" for t in n.targets)]
    assert len(assigns) == 1
    d = assigns[0].value
    pairs = {k.value: ast.unparse(v) for k, v in zip(d.keys, d.values)
             if isinstance(k, ast.Constant)}
    assert "active_high_risk_alerts" not in pairs
    assert pairs["grow_today_sectors"] == "_wl_soft['grow_sectors']"
    assert pairs["grow_today_sector_tickers"] == "_wl_soft['grow_sector_tickers']"


def test_the_wl_soft_refresh_button_is_gated_and_drawn_once_before_the_ticker_rows():
    nodes = _wl_nodes()
    btn = [c for c in _calls(nodes, "_render_stale_refresh")
           if c.args and isinstance(c.args[0], ast.Constant) and c.args[0].value == "wl_soft"]
    assert len(btn) == 1
    gates = [n for n in nodes if isinstance(n, ast.If) and ast.unparse(n.test) == "_wl_soft['refresh']"
             and any(x is btn[0] for s in n.body for x in ast.walk(s))]
    assert len(gates) == 1, "the wl_soft button must be gated by _wl_soft['refresh']"
    loops = [n for n in nodes if isinstance(n, ast.For) and ast.unparse(n.target) == "_wr"
             and ast.unparse(n.iter) == "_wl_view"]
    assert loops and btn[0].lineno < min(n.lineno for n in loops)


def test_the_card_line_sits_between_the_caution_block_and_the_deterioration_line():
    nodes = _wl_nodes()
    pc = [n for n in nodes if isinstance(n, ast.Assign) and ast.unparse(n) == "_pcaution = _wr.get('portfolio_caution')"]
    assert len(pc) == 1
    lines = _calls(nodes, "stale_withhold.watchlist_soft_line")
    assert len(lines) == 1
    assert [ast.unparse(a) for a in lines[0].args][0] == "_wl_soft"
    assert ast.unparse(lines[0].args[1]) in ("_wr.get('action')", "_wr['action']")
    det = [n for n in nodes if isinstance(n, ast.If) and ast.unparse(n.test) == "_wr.get('deterioration_warning')"
           and n.lineno > pc[0].lineno]
    assert det
    assert pc[0].lineno < lines[0].lineno < min(n.lineno for n in det)


# ═══ 17. coordination registry ═══════════════════════════════════════════════

def test_the_watchlist_surface_no_longer_claims_the_alert_cache():
    keys = cf.keys_for_surface("wl")
    assert "_risk_high_alerts_cache" not in keys


def test_the_watchlist_surface_keeps_its_other_keys_control():
    keys = cf.keys_for_surface("wl")
    for k in ("_grow_today_sectors_cache", "_port_risk_cache", "_new_position_budget_cache",
              "_home_synth_cache", "_group_cap_cache"):
        assert k in keys, k


def test_the_alert_cache_stays_registered_for_the_sidebar_badge():
    assert "_risk_high_alerts_cache" in cf.PORTFOLIO_DEPENDENT_KEYS


# ═══ 18. antipattern baseline ════════════════════════════════════════════════

def _baseline_instances():
    """{file: {"RULE\\x1fsite text": count}} (scripts/antipattern_baseline.json)."""
    return json.loads(_BASELINE.read_text(encoding="utf-8"))["instances"]


def test_the_two_alert_collapse_sites_are_gone_from_the_baseline():
    inst = _baseline_instances()
    sep = "\x1f"
    assert 'OFFLINE_SENTINEL_COLLAPSE' + sep + 'st.session_state.get("_risk_high_alerts_cache", []) or []' \
        not in inst.get("app.py", {})
    assert 'OFFLINE_SENTINEL_COLLAPSE' + sep + 'portfolio_ctx.get("active_high_risk_alerts") or []' \
        not in inst.get("stock_analyzer/watchlist_advisor.py", {})
    # whichever file the key sits in, it is gone
    for entries in inst.values():
        for k in entries:
            assert "_risk_high_alerts_cache" not in k or "OFFLINE_SENTINEL_COLLAPSE" not in k, k
            assert "active_high_risk_alerts" not in k, k


def test_the_baseline_shape_and_other_entries_are_intact_control():
    inst = _baseline_instances()
    assert "app.py" in inst and isinstance(inst["app.py"], dict) and len(inst["app.py"]) > 5
    assert all(isinstance(v, int) for e in inst.values() for v in e.values())
    # the sibling sentinel-collapse entry for the Grow Today sectors cache is not part of this change
    assert any(k.startswith("OFFLINE_SENTINEL_COLLAPSE") for k in inst["app.py"])

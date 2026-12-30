"""VerifyWithBrokerLines (2026-12-25): the four lines that used to say "verify against your broker"
now state what is in force and what clears it.

* `stock_analyzer.unverified_read`: the 🏠 Home price-cross-check banner tail, the 📈 Analysis
  note, and the "verdict withheld" fundamentals-gap line (all pure, plain text).
* The manual-stops invariant the banner / K2 wording rests on: a composed stop is never below
  the automatic one.
* `buy_decision.decide` carries `grow_lane` so 📈 Analysis can say which Grow Today answer a
  withheld verdict leaves standing.
* app.py wiring (AST / text only; app.py is never imported).
"""
import ast
import datetime
import itertools
import pathlib
import re

import pytest

from stock_analyzer import unverified_read as uvr
from tests._ast_cache import shared_tree, source_segment
from tests.test_buy_decision import EPOCH, TICKER, TODAY, _book, _decide   # fixtures reused

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP_PATH = _ROOT / "app.py"
_APP = _APP_PATH.read_text(encoding="utf-8")

_BAD_PHRASES = ("$", "**", "broker", "verify", "caution", "before acting", "in a minute")


def _row(prev_ok=True, live_ok=True, primary="finnhub"):
    return {"ok": False, "prev_ok": prev_ok, "live_ok": live_ok, "primary_source": primary,
            "validator": "yahoo_finance", "other_price": 10.0}


def _assert_clean(text):
    assert isinstance(text, str) and text
    low = text.lower()
    for p in _BAD_PHRASES:
        assert p not in low, (p, text)


# ═════════════════ (a) Home banner tail ═══════════════════════════════════════════════
def test_home_prev_only_names_the_exclusion_and_the_stand():
    t = uvr.xcheck_home_text({"ANT": _row(prev_ok=False)}, "today", "Finnhub")
    assert t == (
        "ANT's move today is left out of Day Shock and the day change shown for it while the "
        "two prior closes disagree. "
        "For every name above, the stop, value and P&L stand as shown, and so do "
        "🔴 Act Today's calls on it: stop calls are made on Finnhub's live price and the daily "
        "price history behind each stop. This banner clears when the sources agree.")
    _assert_clean(t)


def test_home_live_only_has_no_exclusion_sentence():
    t = uvr.xcheck_home_text({"ANT": _row(live_ok=False)}, "today", "Finnhub")
    assert "left out of Day Shock" not in t
    assert t.startswith("For every name above, the stop, value and P&L stand as shown")
    assert "calls on it:" in t
    _assert_clean(t)


def test_home_mixed_rows_name_only_the_prev_names_in_the_exclusion():
    bad = {"CCC": _row(live_ok=False), "BBB": _row(prev_ok=False), "AAA": _row(prev_ok=False)}
    t = uvr.xcheck_home_text(bad, "in the last session (Fri Dec 25)", "Finnhub")
    assert t.startswith("AAA and BBB's move in the last session (Fri Dec 25) is left out of "
                        "Day Shock and the day change shown for them while the two prior closes "
                        "disagree.")
    assert "calls on them:" in t       # the standing sentence covers all three rows
    assert "CCC's move" not in t
    _assert_clean(t)


def test_home_three_names_join_with_commas_and_and():
    bad = {n: _row(prev_ok=False) for n in ("A1", "B2", "C3")}
    t = uvr.xcheck_home_text(bad, "today", "Finnhub")
    assert t.startswith("A1, B2 and C3's move today")


def test_home_when_phrase_falsy_reads_today():
    for w in (None, "", "   ", 5):
        t = uvr.xcheck_home_text({"ANT": _row(prev_ok=False)}, w, "Finnhub")
        assert "ANT's move today is left out" in t


def test_home_primary_label_falls_back():
    for lab in (None, "", "  ", 3, ["x"]):
        t = uvr.xcheck_home_text({"ANT": _row(live_ok=False)}, "today", lab)
        assert "the primary source's live price" in t, lab


@pytest.mark.parametrize("bad", [None, {}, [], "ANT", 5, {"ANT": None}, {"ANT": "x"},
                                 {None: _row()}, {"": _row()}, {"nan": _row()},
                                 {"$": _row()}, [_row()]])
def test_home_none_without_a_usable_row(bad):
    assert uvr.xcheck_home_text(bad, "today", "Finnhub") is None


def test_home_skips_malformed_rows_but_keeps_the_good_one():
    t = uvr.xcheck_home_text({"BAD": "x", "ANT": _row(prev_ok=False), "Z": None},
                             "today", "Finnhub")
    assert t.startswith("ANT's move today")
    assert "BAD" not in t and "calls on it:" in t


def test_home_ticker_markup_is_cleaned():
    t = uvr.xcheck_home_text({" ant<b> ": _row(prev_ok=False)}, "today", "Finnhub")
    assert t.startswith("ANTB's move today")
    assert "<" not in t and "*" not in t and "$" not in t


def test_home_prev_ok_must_be_False_not_just_falsy():
    t = uvr.xcheck_home_text({"ANT": _row(prev_ok=None)}, "today", "Finnhub")
    assert "left out of Day Shock" not in t


# ═════════════════ primary source ═════════════════════════════════════════════════════
def test_primary_source_is_the_first_named_one():
    bad = {"A": {"primary_source": ""}, "B": _row(primary="fmp"), "C": _row(primary="finnhub")}
    assert uvr.xcheck_primary_source(bad) == "fmp"


@pytest.mark.parametrize("bad", [None, {}, [], {"A": None}, {"A": {"primary_source": None}},
                                 {"A": {"primary_source": 5}}])
def test_primary_source_none_when_unnamed(bad):
    assert uvr.xcheck_primary_source(bad) is None


# ═════════════════ (b) Analysis note ══════════════════════════════════════════════════
def test_analysis_text_names_and_clears():
    t = uvr.xcheck_analysis_text({"BBB": _row(live_ok=False), "AAA": _row(prev_ok=False)})
    assert t == ("This page's calls for AAA and BBB stand as shown. "
                 "This note clears when the sources agree.")
    _assert_clean(t)


def test_analysis_text_single_name():
    assert uvr.xcheck_analysis_text({"ANT": _row()}).startswith("This page's calls for ANT stand")


@pytest.mark.parametrize("bad", [None, {}, [], "x", {"A": None}, {"": _row()}])
def test_analysis_none_without_a_usable_row(bad):
    assert uvr.xcheck_analysis_text(bad) is None


# ═════════════════ (c) fundamentals gap ═══════════════════════════════════════════════
_R = (" 🔄 Refresh All Data in the sidebar re-reads them. This is a data gap, not a change "
      "in the company.")


def _gap(held=False, lane=None, book_known=True, refresh=False, ticker="ANT"):
    return uvr.fundamentals_gap_text(ticker, held=held, lane=lane, book_known=book_known,
                                     refresh_clears=refresh)


def test_gap_held():
    assert _gap(held=True, refresh=True) == (
        "No add decision on ANT from this page until its fundamentals read again; "
        "🏠 Grow Today's call on ANT stands as shown there." + _R)
    assert _gap(held=True, refresh=False).endswith("stands as shown there.")


def test_gap_held_beats_lane_and_unknown_book():
    for lane in (True, False, None):
        for known in (True, False):
            assert _gap(held=True, lane=lane, book_known=known).startswith(
                "No add decision on ANT")


def test_gap_book_unknown():
    assert _gap(book_known=False, lane=True, refresh=True) == (
        "No buy or add decision on ANT until its fundamentals and your holdings read again." + _R)
    assert _gap(book_known=False, lane=False).startswith("No buy or add decision on ANT")


def test_gap_lane_true():
    assert _gap(lane=True, refresh=True) == (
        "This page's verdict is withheld; 🏠 Grow Today's call on ANT (or today's emailed "
        "pick) was made on an earlier read and stands as shown there." + _R)
    # Review r1 blocker: never claim a BUY call stands (a released / leverage-held / budget-held
    # pick stays in grow_tickers with no size); relay whatever Grow Today shows.
    assert "buy call" not in _gap(lane=True)


def test_gap_lane_false():
    assert _gap(lane=False) == (
        "No buy decision on ANT until its fundamentals read again: 🏠 Grow Today has no buy "
        "call on ANT today.")


def test_gap_lane_unknown():
    for lane in (None, "x", 1):
        assert _gap(lane=lane, refresh=True) == (
            "No buy decision on ANT from this page until its fundamentals read again; any "
            "🏠 Grow Today call on ANT stands as shown there." + _R)


_WL_GAP = ("No buy decision on ANT from this page until its fundamentals read again; "
           "the 📋 Watchlist's call on ANT (emailed with a size today) stands as shown there.")


def _gap_wl(watchlist_emailed, **kw):
    kw.setdefault("held", False)
    kw.setdefault("lane", None)
    kw.setdefault("book_known", True)
    kw.setdefault("refresh", False)
    return uvr.fundamentals_gap_text("ANT", held=kw["held"], lane=kw["lane"],
                                     book_known=kw["book_known"], refresh_clears=kw["refresh"],
                                     watchlist_emailed=watchlist_emailed)


def test_gap_watchlist_emailed_branch_text_and_refresh_suffix():
    # C3b-1 (OQ2): an emailed Watchlist name is no longer in Grow Today's lane, so the line must
    # not say "Grow Today has no buy call on ANT today" while Home's lane shows it
    for lane in (False, None):
        assert _gap_wl(True, lane=lane) == _WL_GAP
        assert _gap_wl(True, lane=lane, refresh=True) == _WL_GAP + _R
    assert "Grow Today has no buy call" not in _gap_wl(True, lane=False)
    assert "Refresh All Data" not in _gap_wl(True, lane=False, refresh=None)


def test_gap_watchlist_emailed_precedence():
    # held first, then an unreadable book, then lane True; the Watchlist branch is next
    assert _gap_wl(True, held=True, lane=False).startswith("No add decision on ANT")
    assert _gap_wl(True, book_known=False, lane=False).startswith(
        "No buy or add decision on ANT")
    assert _gap_wl(True, book_known=None, lane=False).startswith("No buy or add decision on ANT")
    assert _gap_wl(True, lane=True) == _gap(lane=True)       # lane True wins
    assert "(or today's emailed pick)" in _gap_wl(True, lane=True)
    assert _gap_wl(True, lane=False) != _gap(lane=False)


@pytest.mark.parametrize("flag", [None, False, "x", 1, 0])
def test_gap_without_a_true_watchlist_flag_is_byte_identical_to_the_old_branches(flag):
    for kw in (dict(held=True), dict(book_known=False), dict(book_known=None), dict(lane=True),
               dict(lane=False), dict(lane=None), dict(lane="x")):
        for refresh in (True, False, None):
            old = uvr.fundamentals_gap_text("ANT", held=kw.get("held", False),
                                            lane=kw.get("lane"),
                                            book_known=kw.get("book_known", True),
                                            refresh_clears=refresh)
            new = uvr.fundamentals_gap_text("ANT", held=kw.get("held", False),
                                            lane=kw.get("lane"),
                                            book_known=kw.get("book_known", True),
                                            refresh_clears=refresh, watchlist_emailed=flag)
            assert new == old, (kw, refresh, flag)


def test_gap_watchlist_emailed_is_keyword_only_with_a_none_default():
    import inspect
    p = inspect.signature(uvr.fundamentals_gap_text).parameters["watchlist_emailed"]
    assert p.default is None and p.kind is inspect.Parameter.KEYWORD_ONLY


@pytest.mark.parametrize("ticker", [None, "", "  ", "$", object()])
def test_gap_watchlist_branch_bad_ticker_reads_this_name(ticker):
    t = uvr.fundamentals_gap_text(ticker, held=False, lane=False, book_known=True,
                                  refresh_clears=True, watchlist_emailed=True)
    assert "this name" in t and "Watchlist" in t


@pytest.mark.parametrize("held,lane,known,refresh", list(itertools.product(
    (True, False, None), (True, False, None), (True, False, None), (True, False, None))))
def test_every_watchlist_gap_output_is_clean(held, lane, known, refresh):
    _assert_clean(uvr.fundamentals_gap_text("ANT", held=held, lane=lane, book_known=known,
                                            refresh_clears=refresh, watchlist_emailed=True))


def test_gap_refresh_claim_only_when_true():
    for kw in (dict(held=True), dict(book_known=False), dict(lane=True), dict(lane=False),
               dict(lane=None)):
        assert "Refresh All Data" not in _gap(refresh=False, **kw)
        assert "Refresh All Data" not in _gap(refresh=None, **kw)
        assert "Refresh All Data" in _gap(refresh=True, **kw)


def test_gap_book_known_must_be_True_to_be_known():
    # an unreadable flag fails closed: no lane answer is relayed on it
    assert _gap(book_known=None, lane=True).startswith("No buy or add decision on ANT")


@pytest.mark.parametrize("ticker", [None, "", "  ", "nan", "None", "$", 5.5, object()])
def test_gap_bad_ticker_reads_this_name_and_never_raises(ticker):
    for kw in (dict(held=True), dict(book_known=False), dict(lane=True), dict(lane=False),
               dict(lane=None)):
        t = uvr.fundamentals_gap_text(ticker, held=kw.get("held", False), lane=kw.get("lane"),
                                      book_known=kw.get("book_known", True), refresh_clears=True)
        assert "this name" in t, (ticker, kw)


def test_gap_ticker_is_cleaned_and_upper_cased():
    assert "on ANT" in _gap(ticker=" ant ")
    assert "<" not in _gap(ticker="a<b>") and "*" not in _gap(ticker="a*b")
    assert "$" not in _gap(ticker="$a")


def test_gap_none_ticker_names_this_name():
    assert "on this name" in _gap(ticker=None, lane=False)


@pytest.mark.parametrize("held,lane,known,refresh", list(itertools.product(
    (True, False, None), (True, False, None), (True, False, None), (True, False, None))))
def test_every_gap_output_is_clean(held, lane, known, refresh):
    _assert_clean(uvr.fundamentals_gap_text("ANT", held=held, lane=lane, book_known=known,
                                            refresh_clears=refresh))


# the refresh claim is true only when Business Quality is the missing pillar and technical is not
@pytest.mark.parametrize("bundle,want", [
    ({"fundamentals_available": False, "val_available": False}, True),
    ({"fundamentals_available": False}, True),
    ({"fundamentals_available": False, "t_available": False}, False),
    ({"val_available": False}, False),                          # valuation-only gap
    ({"t_available": False}, False),
    ({}, False), (None, False), ("x", False),
    ({"asset_type": "etf", "etf_available": False}, False),
])
def test_refresh_clears_gap(bundle, want):
    assert uvr.refresh_clears_gap(bundle) is want


# ═════════════════ the manual-stop invariant the banner / K2 wording rests on ═════════
def test_composed_stop_is_never_below_the_automatic_stop():
    from stock_analyzer.held_stop import compose_with_manual
    autos = (10.0, 50.25, 0.5)
    for auto in autos:
        for manual in (None, 0.0, -1.0, auto - 1.0, auto - 0.01, auto, auto + 0.01, auto + 5.0,
                       float("nan")):
            stop, _is_manual = compose_with_manual(auto, manual)
            assert stop is not None and stop >= auto, (auto, manual, stop)
    # a manual stop higher than the automatic one wins; a lower one never does
    assert compose_with_manual(10.0, 11.0) == (11.0, True)
    assert compose_with_manual(10.0, 9.0) == (10.0, False)


# ═════════════════ buy_decision.decide carries grow_lane ══════════════════════════════
def _lane_book(grow_tickers, allocs=None, **over):
    return _book(budget={"day": TODAY.isoformat(), "grow_tickers": list(grow_tickers),
                         "per_ticker": {}}, allocs=allocs, **over)


def test_decide_carries_grow_lane_true():
    d = _decide(book=_lane_book([TICKER], allocs={}))
    assert d["grow_lane"] is True


def test_decide_carries_grow_lane_false():
    d = _decide(book=_lane_book([], allocs={}))
    assert d["grow_lane"] is False


def test_decide_carries_grow_lane_none_for_a_budget_from_another_day():
    book = _book(budget={"day": (TODAY - datetime.timedelta(days=1)).isoformat(),
                         "grow_tickers": [TICKER], "per_ticker": {}}, allocs={})
    assert _decide(book=book)["grow_lane"] is None
    assert _decide()["grow_lane"] is None                 # no budget at all


def test_decide_grow_lane_equals_in_lane():
    from stock_analyzer import entry_rr_hold as erh
    _wl = {TICKER: {"released_at": None, "source": "scan:watchlist"}}
    _gr = {TICKER: {"released_at": None, "source": "scan:morning"}}
    _unk = {TICKER: {"released_at": None}}
    for book in (_lane_book([TICKER], allocs={}), _lane_book([], allocs={}), _book(),
                 _lane_book([], allocs=_wl), _lane_book([], allocs=_gr),
                 _lane_book([], allocs=_unk), _book(allocs=_wl)):
        want = erh.in_lane(TICKER, erh.lane_budget(book.get("budget"), book.get("memo"), TODAY,
                                                   EPOCH), book.get("allocs"), TODAY)
        assert _decide(book=book)["grow_lane"] is want


def test_crash_dict_has_grow_lane_none():
    d = _decide(bundle={"rec": None})            # a malformed bundle makes decide fail closed
    assert d.get("decide_crashed") is True
    assert "grow_lane" in d and d["grow_lane"] is None
    assert "watchlist_emailed" in d and d["watchlist_emailed"] is None      # C3b-1


def test_decide_carries_watchlist_emailed_beside_a_false_lane():
    # an emailed Watchlist name: not in Grow Today's lane (False), emailed (True); the page's
    # withheld-verdict line reads the pair
    wl = {TICKER: {"released_at": None, "source": "scan:watchlist"}}
    d = _decide(book=_lane_book([], allocs=wl))
    assert d["grow_lane"] is False and d["watchlist_emailed"] is True
    assert uvr.fundamentals_gap_text(
        TICKER, held=False, lane=d["grow_lane"], book_known=True, refresh_clears=False,
        watchlist_emailed=d["watchlist_emailed"]).startswith(
            f"No buy decision on {TICKER} from this page until its fundamentals read again; the "
            "📋 Watchlist's call")
    assert _decide(book=_lane_book([], allocs={}))["watchlist_emailed"] is False
    assert _decide()["watchlist_emailed"] is None          # no allocations key: unread


# ═════════════════ app.py wiring (text / AST only) ════════════════════════════════════
def test_app_imports_the_module():
    assert re.search(r"^from stock_analyzer import unverified_read\b", _APP, re.M)


def test_site2_home_banner_calls_xcheck_home_text():
    tree = shared_tree(_APP_PATH)
    calls = [n for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr == "xcheck_home_text"]
    assert len(calls) == 1
    src = source_segment(_APP, calls[0])
    assert "_xc_bad" in src and "_move_when_phrase(" in src and "_provider_label(" in src
    assert "Treat stops" not in _APP


def test_site3_analysis_note_calls_xcheck_analysis_text():
    tree = shared_tree(_APP_PATH)
    calls = [n for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr == "xcheck_analysis_text"]
    assert len(calls) == 1
    assert "_an_bad" in source_segment(_APP, calls[0])
    assert "Verify against your broker before acting" not in _APP


def test_site4_gap_line_calls_fundamentals_gap_text_inside_safe_html_with_the_lane():
    tree = shared_tree(_APP_PATH)
    calls = [n for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr == "fundamentals_gap_text"]
    assert len(calls) == 1
    src = source_segment(_APP, calls[0])
    assert ".get('grow_lane')" in src or '.get("grow_lane")' in src
    # Review r1: pin the derivations, so a later edit can't silently flip one.
    norm = src.replace('"', "'")
    assert ".get('held') is True or _da_entry.get('unpriced') is True" in norm
    assert ".get('holdings_unknown') is not True" in norm
    assert ".get('decide_crashed') is not True" in norm
    assert "refresh_clears_gap(r)" in norm
    # C3b-1: the Watchlist-emailed flag is relayed from the decision, never recomputed here
    assert ".get('watchlist_emailed')" in norm
    for kw in ("held", "lane", "watchlist_emailed", "book_known", "refresh_clears"):
        assert any(k.arg == kw for k in calls[0].keywords), kw
    # the call sits inside a _safe_html(...) call
    outer = [n for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
             and n.func.id == "_safe_html"
             and any(c is calls[0] for c in ast.walk(n))]
    assert outer, "fundamentals_gap_text must be wrapped in _safe_html"


def test_old_broker_sentences_are_gone_from_app():
    for old in ("verify against your broker", "verify on your broker",
                "Verify against your broker", "check your broker's stop orders",
                "momentarily missing here", "Treat stops / P&L"):
        assert old not in _APP, old
    assert "verify against your broker before trusting a stop" not in _APP


def test_user_guide_states_the_new_banner_sentence():
    assert ("a red banner names the ticker and says that its stop, value, P&L and "
            "🔴 Act Today's calls stand as shown (stop calls use the primary source's live "
            "price) until the sources agree") in _APP


# ═════════════════ XcheckStraddleStop (S2b): the stop line for a disputed stop ═════════
_STOP_LINE = "MSFT's stop sale stands on Friday's close while the two sources disagree on its price (🔴 Act Today)."
_PLAIN_TAIL = ("the stop, value and P&L stand as shown, and so do 🔴 Act Today's calls on {it}: "
               "stop calls are made on Finnhub's live price and the daily price history behind "
               "each stop.")


def test_home_no_stop_lines_is_byte_identical_to_today():
    bad = {"ANT": _row(prev_ok=False), "MSFT": _row(live_ok=False)}
    base = uvr.xcheck_home_text(bad, "today", "Finnhub")
    for sl in (None, {}, {"ANT": ""}, {"ANT": 5}, {"ZZZ": _STOP_LINE}, "x", []):
        assert uvr.xcheck_home_text(bad, "today", "Finnhub", stop_lines=sl) == base, sl


def test_home_mixed_plain_and_disputed_names():
    bad = {"AAPL": _row(live_ok=False), "MSFT": _row(live_ok=False)}
    t = uvr.xcheck_home_text(bad, "today", "Finnhub", stop_lines={"MSFT": _STOP_LINE})
    assert t == (
        "For AAPL, " + _PLAIN_TAIL.format(it="it") + " " + _STOP_LINE + " "
        "The value and P&L shown for MSFT stand. This banner clears when the sources agree.")
    _assert_clean(t)


def test_home_all_names_disputed():
    bad = {"MSFT": _row(live_ok=False), "AAPL": _row(live_ok=False)}
    sl = {"MSFT": _STOP_LINE, "AAPL": "AAPL's line."}
    t = uvr.xcheck_home_text(bad, "today", "Finnhub", stop_lines=sl)
    assert t == ("AAPL's line. " + _STOP_LINE + " "
                 "The value and P&L shown for AAPL and MSFT stand. "
                 "This banner clears when the sources agree.")
    assert "stand as shown" not in t


def test_home_stop_line_for_a_name_not_on_the_banner_is_ignored():
    bad = {"AAPL": _row(live_ok=False)}
    base = uvr.xcheck_home_text(bad, "today", "Finnhub")
    assert uvr.xcheck_home_text(bad, "today", "Finnhub",
                                stop_lines={"MSFT": _STOP_LINE}) == base


def test_home_prev_close_sentence_stays_first_with_stop_lines():
    bad = {"MSFT": _row(prev_ok=False)}
    t = uvr.xcheck_home_text(bad, "today", "Finnhub", stop_lines={"MSFT": _STOP_LINE})
    assert t.startswith("MSFT's move today is left out of Day Shock")
    assert _STOP_LINE in t and t.index("left out of Day Shock") < t.index(_STOP_LINE)

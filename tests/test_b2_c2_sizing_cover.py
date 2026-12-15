"""B2 chunk 2 (docs/plans/b2-brief-news-pass.md, "Chunk 2"): sizing and cover wording.

MacroAff leg 2: a stop breach that recovered live no longer covers its name, but the Brief was
built when it did, so the macro cards' "Affected" text and the pre-event trim's "Not T: ... sells
all of it" were left as built. `macro_affected.refresh_after_recovery` (called by `act_today_view`)
fixes the WORDING only; the pick never changes (owner Q2, 2026-11-26).
BetaTrimNearBookNoop: `beta_trim_size.pick` is the one pick the beta card and the rec_events row
share; a trim whose shown drop is 0.00 is no trim (display precision, not a threshold).
RiskOffTrimPctVsShares: the risk-off trim text states the percentage the share count delivers.
"""
import copy
import datetime

import pandas as pd
import pytest

from stock_analyzer import act_sell_cover as asc
from stock_analyzer import beta_trim_size
from stock_analyzer import daily_briefing as db
from stock_analyzer import exit_advisor
from stock_analyzer import macro_affected
from stock_analyzer import macro_trim_target as mtt
from stock_analyzer import protective_resend
from stock_analyzer import rec_events_capture as rec
from stock_analyzer import risk_advisor
from stock_analyzer.act_today_view import act_today_view
from stock_analyzer.constants import (
    MACRO_AFFECTED_TRIM_THRESHOLD_PCT,
    RISK_OFF_TRIM_PCT,
    STOP_RECOVERY_MARGIN_PCT,
)
from stock_analyzer.macro_calendar import HIGH as MC_HIGH
from stock_analyzer.market_time import ET, today_et
from tests.conftest import find_rec, make_risk_advisor_inputs
from tests.test_b1_c3a_cover_map import WATCH as _WATCH_TIMING

pytestmark = pytest.mark.fast

M = STOP_RECOVERY_MARGIN_PCT
_FRI = datetime.date(2026, 11, 27)             # a Friday; the event of the day-of card is today
_PV = 10_000.0
_BREACH_SENTENCE = "Not AAA: today's Act Today call already sells all of it."
_RECOVERED_SENTENCE = ("Not AAA: its stop-breach sale is off (the live price is back above the "
                       "stop); this trim was picked before that and stays on BBB.")


# ════════════════════════════════════════════════════════════════════════════
# MacroAff leg 2
# ════════════════════════════════════════════════════════════════════════════

@pytest.fixture(autouse=True)
def _tech_is_the_affected_sector(monkeypatch):
    monkeypatch.setattr("stock_analyzer.macro_calendar.affected_sectors", lambda _c: ["Tech"])


def _book():
    rows = [{"Ticker": t, "Sector": "Tech", "Weight (%)": w, "Score": sc, "Score Available": True,
             "Shares": 10.0, "Price": 100.0}
            for t, w, sc in (("AAA", 15.0, 60.0), ("BBB", 15.0, 65.0), ("CCC", 10.0, 70.0))]
    rows.append({"Ticker": "ZZZ", "Sector": "Energy", "Weight (%)": 60.0, "Score": 70.0,
                 "Score Available": True, "Shares": 10.0, "Price": 100.0})
    return pd.DataFrame(rows)


def _ev(days=1):
    return {"date": (_FRI + datetime.timedelta(days=days)).isoformat(), "impact": MC_HIGH,
            "category": "Inflation", "event": "CPI", "affected_tickers": ["AAA", "BBB", "CCC"]}


def _item(kind, t="AAA", **kw):
    return {"ticker": t, "kind": kind, "priority": "high", "icon": "x", "action": "A",
            "directive": "d", "why": "w", "trigger": "t", "weight": 10.0, "pnl_pct": 0.0, **kw}


def _breach(t="AAA", **kw):
    return _item("stop_breach", t, priority="critical", shares=10, **kw)


_DIRECTIVE = "Hold through the print — no new entries in affected names until it clears."


def _macro_act_card():
    why = "Inflation release today. Affected: AAA, BBB, CCC."
    return {"priority": "high", "icon": "🌐", "ticker": None, "kind": "macro",
            "action": "MACRO — CPI", "directive": _DIRECTIVE, "why": why,
            "reason": f"{_DIRECTIVE} {why}", "trigger": "t", "weight": None, "pnl_pct": None,
            "_affected_all": ["AAA", "BBB", "CCC"], "_event_category": "Inflation",
            "_event_date": _FRI, "_event_time_et": "08:30"}


def _brief(act_in, alts=None):
    """A Brief as the build leaves it: the Review lane's macro item, the Act macro card, and
    the final `_rewrite_macro_affected` pass over both (the order `build_daily_briefing` runs)."""
    review = db._review_list(_book(), [], [_ev()], {}, _FRI, portfolio_value=_PV,
                             act_today=list(act_in))
    act = list(act_in) + [_macro_act_card()]
    db._rewrite_macro_affected(act, set(asc.sell_cover_summary(act, review)), review)
    brief = {"act_today": act, "review_list": review}
    if alts is not None:
        brief["breach_alternates"] = alts
    return brief


def _view(brief, gap=15.0, ticker="AAA", now=None):
    pe = pd.DataFrame({"Ticker": [ticker], "Stop": [45.0], "Gap to Stop (%)": [gap]})
    return act_today_view(brief, False, pe, {}, M, now)


def _all(view):
    return list(view["active"]) + list(view["aware"])


def _atype(item):
    a = item.get("action")
    return a.get("type") if isinstance(a, dict) else None


def _trim_card(view):
    (it,) = [i for i in _all(view) if _atype(i) == "PROTECTIVE_TRIM"]
    return it


def _macro_card(view):
    (it,) = [i for i in _all(view) if i.get("kind") == "macro"]
    return it


def _recovered(brief, **kw):
    v = _view(brief, **kw)
    assert [i["ticker"] for i in v["resolved"]] == ["AAA"]
    return v


# ---- the moved text builders are the same text ----

def test_affected_text_and_left_out_clause_moved_verbatim():
    assert macro_affected.affected_text(list("ABCDE")) == "A, B, C, D, E"
    assert macro_affected.affected_text(list("ABCDEFG")) == "A, B, C, D, E +2 more"
    assert macro_affected.affected_text([]) == ""
    assert (macro_affected.left_out_clause(1)
            == "(1 affected name with its own Act Today call not listed)")
    assert (macro_affected.left_out_clause(3)
            == "(3 affected names with their own Act Today calls not listed)")
    assert db._affected_text is macro_affected.affected_text
    assert db._left_out_clause is macro_affected.left_out_clause


def test_act_why_and_review_headline_text():
    assert (macro_affected.act_why("Inflation", ["A", "B", "C"], ["A"])
            == "Inflation release today. Affected: B, C. (1 affected name with its own "
               "Act Today call not listed)")
    assert (macro_affected.act_why("Inflation", ["A", "B"], [])
            == "Inflation release today. Affected: A, B.")
    assert (macro_affected.act_why("Inflation", ["a"], ["A"])
            == "Inflation release today. Other affected names already carry today's own "
               "Act Today calls.")
    assert (macro_affected.review_headline("CPI in 1d (x)", ["A", "B"], ["A"])
            == "CPI in 1d (x) · affected: B (1 affected name with its own Act Today call "
               "not listed)")
    assert (macro_affected.review_headline("CPI in 1d (x)", ["A"], ["A"])
            == "CPI in 1d (x) · affected: names already carrying their own Act Today calls")


# ---- the build stores what the view needs ----

def test_the_build_stores_the_dropped_names_and_the_trim_cards_pieces():
    b = _brief([_breach("AAA")])
    macro = next(i for i in b["act_today"] if i.get("kind") == "macro")
    assert macro["_affected_dropped"] == ["AAA", "BBB"]          # AAA breach + BBB's own trim
    (trim,) = [i for i in b["review_list"] if _atype(i) == "PROTECTIVE_TRIM"]
    assert trim["action"]["trim_ticker"] == "BBB"
    assert trim["_affected_dropped"] == ["AAA"]                  # its own target stays listed
    assert trim["_macro_why_base"].startswith("Affected-sector exposure")
    assert trim["_macro_skipped"] == [{"ticker": "AAA", "reason": "exit",
                                       "trim_shares": 5}]
    assert trim["_macro_beside"] == ""
    assert trim["why"] == trim["_macro_why_base"] + " " + _BREACH_SENTENCE
    assert trim["headline"].endswith("affected: BBB, CCC (1 affected name with its own Act "
                                     "Today call not listed)")


def test_the_pick_reports_every_rows_size_and_leaves_skipped_ahead_as_it_was():
    rows = [{"ticker": t, "score": s, "score_available": True, "weight": w, "price": 100.0}
            for t, s, w in (("AAA", 60.0, 15.0), ("BBB", 65.0, 15.0))]
    cover = {"AAA": {"exit": True, "shares": None}}
    out = mtt.pick(rows, cover, _PV)
    assert out["sizes"] == {"AAA": 5, "BBB": 5}
    assert out["skipped_ahead"] == [{"ticker": "AAA", "reason": "exit"}]


# ---- the view: no recovery -> identical ----

def test_no_recovered_breach_leaves_every_card_as_built():
    b = _brief([_breach("AAA")])
    v = _view(b, gap=-1.0)                                       # still below the stop
    assert v["resolved"] == []
    assert _macro_card(v)["why"] == next(
        i for i in b["act_today"] if i.get("kind") == "macro")["why"]
    assert _trim_card(v)["why"].endswith(_BREACH_SENTENCE)


def test_the_pure_refresh_without_resolved_or_a_cover_returns_the_items_untouched():
    b = _brief([_breach("AAA")])
    items = [dict(i) for i in b["review_list"]]
    snap = copy.deepcopy(items)
    assert macro_affected.refresh_after_recovery(items, [], {}) == snap
    assert macro_affected.refresh_after_recovery(items, [{"ticker": "AAA"}], None) == snap
    assert items == snap                                         # never mutated


def test_a_legacy_brief_without_the_new_keys_is_unchanged():
    b = _brief([_breach("AAA")])
    keys = ("_affected_dropped", "_macro_why_base", "_macro_skipped", "_macro_beside",
            "_macro_all_covered")
    for lane in ("act_today", "review_list"):
        for it in b[lane]:
            for k in keys:
                it.pop(k, None)
    v = _recovered(b)
    assert _macro_card(v)["why"] == ("Inflation release today. Affected: CCC. (2 affected "
                                     "names with their own Act Today calls not listed)")
    assert _trim_card(v)["why"].endswith(_BREACH_SENTENCE)


# ---- the view: a recovered, unsold name is listed again, the trim stays where it was ----

def test_a_recovered_unsold_name_is_listed_again_in_both_affected_texts():
    v = _recovered(_brief([_breach("AAA")]))
    # BBB still carries the pre-event trim, so only AAA comes back on the Act macro card
    assert _macro_card(v)["why"] == ("Inflation release today. Affected: AAA, CCC. (1 "
                                     "affected name with its own Act Today call not listed)")
    assert _trim_card(v)["headline"].endswith("affected: AAA, BBB, CCC")
    assert _macro_card(v)["reason"] == f"{_DIRECTIVE} {_macro_card(v)['why']}"


def test_the_recovered_trim_says_so_and_the_pick_never_changes():
    b = _brief([_breach("AAA")])
    before = _trim_card(_view(b, gap=-1.0))
    v = _recovered(b)
    after = _trim_card(v)
    assert after["why"].endswith(_RECOVERED_SENTENCE)
    assert "sells all of it" not in after["why"]
    assert after["why"].startswith(after["_macro_why_base"])
    assert after["action"] == before["action"]                   # same name, same shares
    assert after["action"]["trim_ticker"] == "BBB"


def test_a_name_still_covered_by_a_restored_exit_keeps_the_sells_all_sentence():
    alts = {"AAA": {"act": [_item("deterioration_exit")], "review": []}}
    v = _recovered(_brief([_breach("AAA")], alts))
    assert _trim_card(v)["why"].endswith(_BREACH_SENTENCE)
    assert "AAA" not in _macro_card(v)["why"].split("Affected:")[1].split(".")[0]


def test_a_restored_sale_of_at_least_the_trim_reads_at_least_this_much():
    alts = {"AAA": {"act": [_item("deterioration_trim", trim_shares=5)], "review": []}}
    v = _recovered(_brief([_breach("AAA")], alts))
    assert _trim_card(v)["why"].endswith(
        "Not AAA: today's Act Today call already sells at least this much of it.")


def test_a_smaller_restored_sale_gets_the_recovered_sentence():
    alts = {"AAA": {"act": [_item("deterioration_trim", trim_shares=2)], "review": []}}
    v = _recovered(_brief([_breach("AAA")], alts))
    assert _trim_card(v)["why"].endswith(_RECOVERED_SENTENCE)
    # a sale of any size is still a sale: the name stays off the Act macro card's list
    assert "AAA" not in _macro_card(v)["why"].split("Affected:")[1].split(".")[0]


def test_a_suffix_added_after_the_build_survives_the_rewrite():
    b = _brief([_breach("AAA")])
    (trim,) = [i for i in b["review_list"] if _atype(i) == "PROTECTIVE_TRIM"]
    trim["why"] += " Also flagged on recent negative headlines: x."
    v = _recovered(b)
    assert _trim_card(v)["why"].endswith(_RECOVERED_SENTENCE + " Also flagged on recent "
                                         "negative headlines: x.")


def test_a_merged_or_reworded_trim_card_is_left_alone():
    b = _brief([_breach("AAA")])
    (trim,) = [i for i in b["review_list"] if _atype(i) == "PROTECTIVE_TRIM"]
    trim["why"] = "reworded by something else"
    v = _recovered(b)
    assert _trim_card(v)["why"] == "reworded by something else"


# ---- all affected names were covered ----

def _all_covered_brief():
    return _brief([_breach("AAA"), _breach("BBB"), _breach("CCC")])


def test_an_all_covered_watch_names_a_recovered_name():
    b = _all_covered_brief()
    (w,) = [i for i in b["review_list"] if i.get("_macro_all_covered")]
    assert w["action"]["type"] == "WATCH"
    assert w["_macro_all_covered"]["names"] == ["AAA", "BBB", "CCC"]
    v = _recovered(b)
    why = [i for i in v["aware"] if i.get("_macro_all_covered")][0]["why"]
    assert "the stop-breach sale on AAA is off" in why and "BBB is off" not in why
    assert "CCC is off" not in why and why != w["why"]


def test_an_all_covered_watch_whose_recovered_name_is_still_sold_keeps_its_text():
    alts = {"AAA": {"act": [_item("deterioration_exit")], "review": []}}
    b = _all_covered_brief()
    (w,) = [i for i in b["review_list"] if i.get("_macro_all_covered")]
    v = _recovered(dict(b, breach_alternates=alts))
    assert [i for i in v["aware"] if i.get("_macro_all_covered")][0]["why"] == w["why"]


# ---- a conditional ("watch the close") stop never covered, so nothing is re-listed ----

def test_a_conditional_stop_that_resolves_relists_nothing():
    b = _brief([_breach("AAA", breach_timing=_WATCH_TIMING)])
    macro = next(i for i in b["act_today"] if i.get("kind") == "macro")
    built = macro["why"]
    (trim,) = [i for i in b["review_list"] if _atype(i) == "PROTECTIVE_TRIM"]
    assert trim["action"]["trim_ticker"] == "AAA"          # a conditional stop covers nothing
    assert trim["_macro_skipped"] == [] or "_macro_skipped" not in trim
    v = _recovered(b)
    # AAA carries the pre-event trim itself, so it stays off the Act card's list as at build
    assert _macro_card(v)["why"] == built
    assert _trim_card(v)["why"] == trim["why"]
    assert "stop-breach sale" not in _trim_card(v)["why"]


# ---- time context ----

def test_intraday_recovery_after_release_the_reason_is_the_released_directive_plus_new_why():
    b = _brief([_breach("AAA")])
    now = ET.localize(datetime.datetime(2026, 11, 27, 11, 0))    # after the 08:30 print
    v = _recovered(b, now=now)
    card = _macro_card(v)
    assert card["directive"].startswith("Released at 08:30 ET")
    assert card["why"].startswith("Inflation release today. Affected: AAA, CCC.")
    assert card["reason"] == f"{card['directive']} {card['why']}"


def test_intraday_recovery_before_release_keeps_the_pre_release_directive():
    now = ET.localize(datetime.datetime(2026, 11, 27, 8, 0))
    card = _macro_card(_recovered(_brief([_breach("AAA")]), now=now))
    assert card["directive"] == _DIRECTIVE
    assert card["reason"] == f"{_DIRECTIVE} {card['why']}" and "AAA, CCC" in card["why"]


def test_after_close_with_no_live_gap_there_is_no_resolved_name_and_the_build_text_stays():
    b = _brief([_breach("AAA")])
    pe = pd.DataFrame({"Ticker": ["AAA"], "Stop": [45.0], "Gap to Stop (%)": [float("nan")]})
    v = act_today_view(b, False, pe, {}, M, ET.localize(datetime.datetime(2026, 11, 27, 17, 0)))
    assert v["resolved"] == []
    assert _trim_card(v)["why"].endswith(_BREACH_SENTENCE)
    assert _macro_card(v)["why"].startswith("Inflation release today. Affected: CCC. (2 ")


def test_a_weekend_visit_with_a_friday_definite_breach_rereads_the_live_gap():
    # Saturday: the Friday print is in the past; the recovery is a live-gap read, no clock math
    now = ET.localize(datetime.datetime(2026, 11, 28, 11, 0))
    v = _recovered(_brief([_breach("AAA")]), now=now)
    assert _trim_card(v)["why"].endswith(_RECOVERED_SENTENCE)
    assert "AAA" in _macro_card(v)["why"] and _macro_card(v)["directive"].startswith("Released")


def test_the_wording_has_no_dollar_bold_or_digits():
    s = mtt.recovered_sentence("AAA", "BBB")
    assert s == _RECOVERED_SENTENCE
    why = mtt.all_covered_after_recovery_why(40.0, ["AAA", "BBB"], ["AAA"])
    assert why.startswith(f"Affected-sector exposure 40.0% > "
                          f"{MACRO_AFFECTED_TRIM_THRESHOLD_PCT:.0f}% trim threshold.")
    for t in (s, why):
        assert "$" not in t and "**" not in t
    assert not any(c.isdigit() for c in s)
    assert "the stop-breach sale on AAA is off" in why and "BBB is off" not in why


# ════════════════════════════════════════════════════════════════════════════
# BetaTrimNearBookNoop
# ════════════════════════════════════════════════════════════════════════════

_BPV = 100_000.0


def _c(t, beta, weight):
    mv = weight / 100 * _BPV
    return {"ticker": t, "beta": beta, "weight": weight, "market_value": mv,
            "price": 100.0, "shares": mv / 100.0}


def test_pick_ranks_by_weight_times_excess_beta_not_weight_times_beta():
    # book 1.38: a large 1.39 name has excess 0.4; a small 2.0 name has 1.86
    out = beta_trim_size.pick([_c("BIG", 1.39, 40.0), _c("SMALL", 2.0, 3.0)], 1.38, set())
    assert out["row"]["ticker"] == "SMALL" and out["excluded_recent"] == []
    assert out["n_at_or_below_book"] == 0


def test_pick_ties_break_on_higher_beta_then_ticker():
    # excess 10 each (exact in binary): beta 2.0 x 10% vs beta 3.0 x 5% on a book of 1.0
    assert beta_trim_size.pick([_c("A", 2.0, 10.0), _c("B", 3.0, 5.0)], 1.0, set())["row"][
        "ticker"] == "B"
    assert beta_trim_size.pick([_c("Z", 2.0, 10.0), _c("Y", 2.0, 10.0)], 1.0, set())["row"][
        "ticker"] == "Y"


def test_pick_skips_names_at_or_below_the_book_and_counts_them():
    out = beta_trim_size.pick([_c("LOW", 1.2, 40.0), _c("EQ", 1.38, 20.0), _c("HI", 1.9, 5.0)],
                              1.38, set())
    assert out["row"]["ticker"] == "HI" and out["n_at_or_below_book"] == 2


def test_pick_walks_past_a_bought_today_name_and_lists_it():
    out = beta_trim_size.pick([_c("TOP", 2.5, 12.0), _c("NEXT", 1.8, 8.0)], 1.38, {"TOP"})
    assert out["row"]["ticker"] == "NEXT"
    assert [e["ticker"] for e in out["excluded_recent"]] == ["TOP"]
    none = beta_trim_size.pick([_c("TOP", 2.5, 12.0)], 1.38, {"TOP"})
    assert none["row"] is None and [e["ticker"] for e in none["excluded_recent"]] == ["TOP"]


def test_pick_lists_a_bought_today_name_only_when_it_would_have_been_picked():
    out = beta_trim_size.pick([_c("LOW", 1.2, 40.0), _c("HI", 2.0, 10.0)], 1.38, {"LOW"})
    assert out["row"]["ticker"] == "HI" and out["excluded_recent"] == []


def test_pick_on_nothing_above_the_book():
    out = beta_trim_size.pick([_c("LOW", 1.2, 40.0)], 1.38, set())
    assert out == {"row": None, "excluded_recent": [], "n_at_or_below_book": 1}
    assert beta_trim_size.pick([], 1.38, set())["row"] is None


def test_shows_no_change_is_display_precision():
    assert beta_trim_size.shows_no_change(1.38, 1.38) is True
    assert beta_trim_size.shows_no_change(1.384, 1.376) is True        # 1.38 vs 1.38
    assert beta_trim_size.shows_no_change(1.38, 1.37) is False
    assert beta_trim_size.shows_no_change(1.3849, 1.3751) is True
    assert beta_trim_size.shows_no_change(1.385, 1.375) is False


def _fill(rows, extra_w=0.0):
    """Pad `rows` with beta-0.9 fillers to a whole book of _BPV."""
    used = sum(r["weight"] for r in rows) + extra_w
    left = 100.0 - used
    n = 4
    out = list(rows)
    for i in range(n):
        out.append({"ticker": f"F{i}", "weight": left / n, "market_value": left / n / 100 * _BPV,
                    "beta": 0.9, "price": 100.0, "shares": left / n / 100 * _BPV / 100.0})
    return out


def _mk(t, beta, weight, price=100.0):
    mv = weight / 100 * _BPV
    return {"ticker": t, "beta": beta, "weight": weight, "market_value": mv, "price": price,
            "shares": mv / price}


def _inputs(rows, book):
    return make_risk_advisor_inputs(rows, beta=book, portfolio_value=_BPV)


def _card(rows, book, trades_df=None):
    kw = {} if trades_df is None else {"trades_df": trades_df}
    return find_rec(risk_advisor.build_risk_advisor_recommendations(*_inputs(rows, book), **kw),
                    "beta")


def _row_for(rows, book, trades_df=None):
    i = _inputs(rows, book)
    return rec._build_beta_trim_row(i[0], i[2], i[1], trades_df, today_et())


def test_a_large_name_just_above_the_book_loses_to_a_small_high_beta_name():
    rows = _fill([_mk("BIG", 1.39, 40.0), _mk("SMALL", 2.0, 3.0)])
    card = _card(rows, 1.38)
    assert card["beta_levers"]["trim"]["ticker"] == "SMALL"
    assert card["beta_levers"]["trim"]["new_beta_after"] == 1.37       # a real, shown change
    assert "1.38 → 1.37" in card["recommendation"]
    assert _row_for(rows, 1.38)["ticker"] == "SMALL"


def test_a_trim_that_shows_no_change_is_no_trim_with_a_line_and_no_history_row():
    rows = _fill([_mk("BIG", 1.39, 40.0)])
    card = _card(rows, 1.38)
    assert card["beta_levers"]["trim"] is None and card["trim_shares"] is None
    txt = card["recommendation"]
    assert ("Trimming **BIG** (the largest excess beta by weight) moves portfolio beta by less "
            "than 0.01, so no trim is suggested.") in txt
    assert "Sell " not in txt.split("A cash-funded")[0]
    assert "1.38 → 1.38" not in txt
    assert txt.endswith("A cash-funded add of a lower-beta name is the lever that lowers it: "
                        "it dilutes the book rather than removing a source.")
    assert "$-" not in txt
    assert _row_for(rows, 1.38) is None                                # no rec_events row


def test_the_no_change_guard_leaves_a_real_capped_trim_alone():
    rows = _fill([_mk("HIGH", 2.0, 20.0, price=100.0)])
    card = _card(rows, 1.5)
    assert card["beta_levers"]["trim"]["ticker"] == "HIGH"
    assert card["beta_levers"]["trim"]["new_beta_after"] < 1.5
    assert _row_for(rows, 1.5)["ticker"] == "HIGH"


def test_trim_target_tickers_has_the_picked_name():
    rows = _fill([_mk("BIG", 1.39, 40.0), _mk("SMALL", 2.0, 3.0)])
    assert "SMALL" in risk_advisor.trim_target_tickers(_card(rows, 1.38))


def test_root_cause_names_a_sold_name_outside_the_top_three():
    rows = _fill([_mk("A", 1.30, 30.0), _mk("B", 1.25, 25.0), _mk("C", 1.2, 20.0),
                  _mk("SMALL", 2.0, 3.0)])
    card = _card(rows, 1.38)
    assert card["beta_levers"]["trim"]["ticker"] == "SMALL"
    assert "SMALL" not in [r["ticker"] for r in card["root_tickers"]]
    assert ("The trim falls on **SMALL** (β 2.00 · 3.0% of portfolio), outside that top three, "
            "because it has the largest weight × (its beta − your portfolio's beta) among "
            "holdings above your portfolio's beta.") in card["root_cause"]


def test_root_cause_is_unchanged_when_the_sold_name_is_in_the_top_three():
    card = _card(_fill([_mk("HIGH", 2.0, 20.0)]), 1.5)
    assert "The trim falls on" not in card["root_cause"]


# ---- the card and the rec_events row share the pick (grid, including the guard) ----

def _bought_today(*tickers):
    from tests.test_risk_advisor import _et_noon_today_as_utc_iso
    return pd.DataFrame([{"ticker": t, "action": "BUY", "traded_at": _et_noon_today_as_utc_iso()}
                         for t in tickers])


_GRID_NAMES = [
    [(1.39, 40.0), (2.0, 3.0)],                      # large near-book vs small high-beta
    [(1.39, 40.0)],                                  # only a no-change name
    [(1.20, 40.0), (1.9, 5.0), (1.8, 5.0)],
    [(2.0, 10.0), (3.0, 5.0)],                       # exact tie on weight x excess (book 1.0)
    [(1.6, 20.0), (1.6, 20.0)],                      # tie on both -> ticker order
    [(4.15, 30.0), (2.0, 20.0)],
    [(1.5, 8.0), (1.45, 30.0), (1.7, 2.0)],
]


@pytest.mark.parametrize("book", [1.32, 1.38, 1.5])
@pytest.mark.parametrize("names", _GRID_NAMES)
@pytest.mark.parametrize("bought", [(), ("N0",)])
def test_the_card_and_the_history_row_pick_the_same_name(book, names, bought):
    rows = _fill([_mk(f"N{i}", b, w) for i, (b, w) in enumerate(names)])
    td = _bought_today(*bought) if bought else None
    card = _card(rows, book, td)
    row = _row_for(rows, book, td)
    lv = card["beta_levers"]["trim"]
    assert (None if lv is None else lv["ticker"]) == (None if row is None else row["ticker"])
    if lv is not None:
        assert row["rec_dollars"] == lv["trim_dollars"]
        assert row["metric_predicted_after"] == lv["new_beta_after"]
        assert f"{book:.2f}" != f"{lv['new_beta_after']:.2f}"          # the guard held


# ════════════════════════════════════════════════════════════════════════════
# RiskOffTrimPctVsShares
# ════════════════════════════════════════════════════════════════════════════

_NEW = "Trim {n} share{s} of {t} (≈{p}% of the position; a 25% trim rounds down to whole shares)"


def test_the_constant_the_cases_below_assume():
    assert RISK_OFF_TRIM_PCT == 25.0


@pytest.mark.parametrize("shares,n,pct", [(5, 1, 20), (10, 2, 20), (4.5, 1, 22), (7, 1, 14),
                                          (9, 2, 22)])
def test_a_rounded_down_trim_states_the_percentage_it_delivers(shares, n, pct):
    got = exit_advisor.risk_off_trim_clause(shares, 25.0, n, "DELL")
    assert got == _NEW.format(n=n, s="" if n == 1 else "s", t="DELL", p=pct)


@pytest.mark.parametrize("shares,n", [(4, 1), (8, 2), (12, 3), (40, 10)])
def test_a_trim_that_delivers_the_policy_percentage_keeps_todays_text(shares, n):
    assert exit_advisor.risk_off_trim_clause(shares, 25.0, n, "DELL") == (
        f"Trim ≈25% ({n} share{'s' if n != 1 else ''}) of DELL")


def test_a_sub_share_trim_keeps_todays_text_and_says_so():
    assert exit_advisor.risk_off_trim_clause(3, 25.0, 0, "DELL") == (
        "Trim ≈25% of DELL (under one whole share)")
    # an unknown share count: no claim about shares at all
    assert exit_advisor.risk_off_trim_clause(0, 25.0, 0, "DELL") == "Trim ≈25% of DELL"
    assert exit_advisor.risk_off_trim_clause(None, 25.0, 0, "DELL") == "Trim ≈25% of DELL"


_SPY_DOWN = pd.DataFrame({"Close": [200.0 - i * 0.5 for i in range(250)]})


def _ro_port(shares):
    rows = [("AAA", 20.0, 2.0), ("BBB", 18.0, 1.9), ("CCC", 15.0, 1.8)]
    port = pd.DataFrame([
        {"Ticker": t, "Weight (%)": w, "Price": 100.0, "Shares": s, "P&L (%)": 5.0,
         "Gap to Stop (%)": 10.0, "Stop": 90.0, "Stop Type": "Trailing", "Score": 60.0,
         "Avg Cost": 80.0}
        for (t, w, _b), s in zip(rows, shares)])
    held = {t: {"risk_metrics": {"beta": b}} for t, _w, b in rows}
    return port, held


def test_the_card_directive_uses_the_clause_and_trim_shares_is_unchanged():
    port, held = _ro_port([5, 10, 4])
    cards = exit_advisor.assess_risk_off_derisk(
        port, held, fragility={"severity": "fragile"}, spy_trend_df=_SPY_DOWN, vix_level=14.0)
    by = {c["ticker"]: c for c in cards}
    assert [by[t]["trim_shares"] for t in ("AAA", "BBB", "CCC")] == [1, 2, 1]
    assert by["AAA"]["directive"].startswith(
        "Trim 1 share of AAA (≈20% of the position; a 25% trim rounds down to whole shares)")
    assert by["BBB"]["directive"].startswith(
        "Trim 2 shares of BBB (≈20% of the position; a 25% trim rounds down to whole shares)")
    assert by["CCC"]["directive"].startswith("Trim ≈25% (1 share) of CCC")
    for c in cards:
        assert c["directive"].endswith(".") and "$" not in c["directive"].split(" — ")[0]


def test_home_and_the_email_say_the_same_thing_and_the_resend_key_is_unchanged():
    from tests.test_brief_consolidation_c2 import _email, _parity_inputs
    port, det, _act, _review = _parity_inputs()
    alerts, seen = _email(port, det)
    cards = {c["ticker"]: c for c in seen["cards"]}
    assert alerts and [a["directive"] for a in alerts] == [
        cards[a["ticker"]]["directive"] for a in alerts]
    assert any("a 25% trim rounds down to whole shares" in a["directive"] for a in alerts)
    for a in alerts:
        assert protective_resend.alert_key(a) == f"risk_off_derisk:{a['ticker']}"
        assert (protective_resend.alert_key({**a, "directive": "something else"})
                == protective_resend.alert_key(a))

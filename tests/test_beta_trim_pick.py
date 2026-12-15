"""R4 C1 (docs/plans/r4-sell-cards.md §1 rows #1 and #9, owner decision Q1 (a) 2026-12-06):
the Tune-up beta card trims only a name that LOWERS the book's beta.

The pick walks the whole b*w-ranked contributor list (not just the top 3), skips a name bought
today (listed in `beta_trim_excluded_recent` only if it would otherwise have been picked) and a
name whose own beta is at or below the book's, and picks the first name strictly above it. With
no such name the card sells nothing and says why. The "Trimming further" total never quotes more
than the whole position.
"""
import re

import pandas as pd
import pytest

import ast
from pathlib import Path

from stock_analyzer import risk_advisor
from stock_analyzer.beta_repair import dollars_to_target_trim
from stock_analyzer.constants import PORTFOLIO_BETA_ELEVATED
from tests._ast_cache import parse_file_cached
from tests.conftest import find_rec, make_port_df, make_risk_advisor_inputs
from tests.test_risk_advisor import _et_noon_today_as_utc_iso

pytestmark = pytest.mark.fast

_PV = 100_000.0
_NO_ELIGIBLE = "No holding with a measured beta is above your portfolio's beta ("


def _row(ticker, beta, weight, px=100.0, shares=None):
    mv = weight / 100 * _PV
    return {"ticker": ticker, "beta": beta, "weight": weight, "market_value": mv,
            "price": px, "shares": mv / px if shares is None else shares}


def _rec(rows, beta, trades_df=None):
    kw = {} if trades_df is None else {"trades_df": trades_df}
    recs = risk_advisor.build_risk_advisor_recommendations(
        *make_risk_advisor_inputs(rows, beta=beta, portfolio_value=_PV), **kw)
    return find_rec(recs, "beta")


def _bought_today(*tickers):
    return pd.DataFrame([{"ticker": t, "action": "BUY", "traded_at": _et_noon_today_as_utc_iso()}
                         for t in tickers])


def _trim_ticker(rec):
    lv = rec["beta_levers"]["trim"]
    return None if lv is None else lv["ticker"]


def _all_text(rec):
    return " ".join(str(rec.get(k, "")) for k in
                    ("title", "problem", "root_cause", "recommendation", "expected_outcome"))


# -- the pick: a name that lowers the book -------------------------------------------

def test_a_high_weight_name_below_the_book_beta_is_not_trimmed_the_high_beta_one_is():
    # book 1.38. LOWB has the top b*w (1.20 x 40% = 0.48) but sits below the book: trimming it
    # would RAISE the book beta. HIGHB (2.0 x 10% = 0.20) is the name that lowers it.
    rows = [_row("LOWB", 1.20, 40.0), _row("MIDB", 1.10, 20.0), _row("HIGHB", 2.0, 10.0)]
    rec = _rec(rows, 1.38)
    assert rec["root_tickers"][0]["ticker"] == "LOWB"           # attribution unchanged
    assert _trim_ticker(rec) == "HIGHB"
    assert "of **HIGHB**" in rec["recommendation"] and "**LOWB**" not in rec["recommendation"].split("saving")[0]
    assert rec["beta_levers"]["trim"]["new_beta_after"] < 1.38
    assert rec["beta_trim_excluded_recent"] == []


def test_a_name_at_exactly_the_book_beta_is_skipped():
    rows = [_row("EQUAL", 1.38, 40.0), _row("HIGHB", 2.0, 10.0)]
    assert _trim_ticker(_rec(rows, 1.38)) == "HIGHB"


def test_a_name_at_the_book_beta_plus_a_hundredth_is_a_candidate_but_ranks_by_its_excess():
    # B2 C2 (owner option (b) 2026-12-09): ranked by weight x (beta - book beta), the small high-beta
    # name (5 x 0.62) beats the large near-book one (40 x 0.01), which used to be picked first.
    rows = [_row("JUSTABOVE", 1.39, 40.0), _row("HIGHB", 2.0, 5.0)]
    assert _trim_ticker(_rec(rows, 1.38)) == "HIGHB"
    # alone it is the pick, and a sale that shows 1.38 -> 1.38 is no trim (the no-change line)
    rec = _rec([_row("JUSTABOVE", 1.39, 40.0), _row("LOWB", 1.0, 10.0)], 1.38)
    assert _trim_ticker(rec) is None and rec["trim_shares"] is None
    assert "Trimming **JUSTABOVE** (the largest excess beta by weight)" in rec["recommendation"]


def test_the_comparison_uses_unrounded_betas():
    # 1.384 rounds to 1.38 (the displayed book beta) but is above an unrounded 1.3799
    rows = [_row("TENTHOU", 1.384, 40.0), _row("LOWB", 1.0, 10.0)]
    rec = _rec(rows, 1.3799)          # TENTHOU is the pick (above the unrounded book) ...
    assert "Trimming **TENTHOU** (the largest excess beta by weight)" in rec["recommendation"]
    assert _NO_ELIGIBLE not in rec["recommendation"]        # ... not "no name is above it"
    # ... and a name whose unrounded beta is BELOW the book is skipped though it rounds equal
    rows = [_row("BELOW", 1.376, 40.0), _row("LOWB", 1.0, 10.0)]
    assert _trim_ticker(_rec(rows, 1.38)) is None


def test_an_eligible_name_fourth_or_lower_by_contribution_is_picked():
    rows = [_row("A", 1.20, 30.0), _row("B", 1.15, 25.0), _row("C", 1.10, 20.0),
            _row("D", 1.9, 6.0)]                                 # 4th by b*w
    rec = _rec(rows, 1.38)
    assert [r["ticker"] for r in rec["root_tickers"]] == ["A", "B", "C"]   # still the top 3
    assert _trim_ticker(rec) == "D"


# -- no eligible name -----------------------------------------------------------------------

def test_every_name_at_or_below_the_book_beta_sells_nothing_and_says_why():
    rows = [_row("A", 1.20, 40.0), _row("B", 1.38, 20.0), _row("C", 1.0, 10.0)]
    rec = _rec(rows, 1.38)
    assert rec["trim_shares"] is None
    assert rec["beta_levers"]["trim"] is None
    assert rec["beta_trim_excluded_recent"] == []
    assert (f"{_NO_ELIGIBLE}1.38), so trimming any single one wouldn't lower it.") in rec["recommendation"]
    assert "Sell " not in rec["recommendation"].split("A cash-funded")[0]
    assert "bought today" not in rec["recommendation"]
    assert "$-" not in _all_text(rec)


def test_the_no_trim_card_still_carries_its_attribution_and_the_bought_today_key():
    rec = _rec([_row("A", 1.20, 40.0), _row("C", 1.0, 10.0)], 1.38)
    assert [r["ticker"] for r in rec["root_tickers"]] == ["A", "C"]
    assert rec["beta_trim_excluded_recent"] == []


# -- bought today ---------------------------------------------------------------------------

def test_the_top_eligible_name_bought_today_is_skipped_listed_and_the_next_eligible_is_picked():
    rows = [_row("LOWB", 1.20, 40.0), _row("TOPE", 2.5, 12.0), _row("NEXTE", 1.8, 8.0)]
    rec = _rec(rows, 1.38, trades_df=_bought_today("TOPE"))
    assert _trim_ticker(rec) == "NEXTE"
    assert {c["ticker"] for c in rec["beta_trim_excluded_recent"]} == {"TOPE"}


def test_a_bought_today_name_that_would_not_have_been_picked_is_not_listed():
    # LOWB is below the book AND bought today: it is not an excluded trim candidate
    rows = [_row("LOWB", 1.20, 40.0), _row("HIGHB", 2.0, 10.0)]
    rec = _rec(rows, 1.38, trades_df=_bought_today("LOWB"))
    assert _trim_ticker(rec) == "HIGHB"
    assert rec["beta_trim_excluded_recent"] == []


def test_all_eligible_names_bought_today_keeps_the_existing_sentence():
    rows = [_row("TOPE", 2.5, 12.0), _row("NEXTE", 1.8, 8.0)]
    rec = _rec(rows, 1.38, trades_df=_bought_today("TOPE", "NEXTE"))
    assert rec["beta_levers"]["trim"] is None and rec["trim_shares"] is None
    assert "Your highest-beta contributors were all bought today" in rec["recommendation"]
    assert _NO_ELIGIBLE not in rec["recommendation"]
    assert {c["ticker"] for c in rec["beta_trim_excluded_recent"]} == {"TOPE", "NEXTE"}


def test_mixed_some_bought_today_the_rest_at_or_below_names_both_reasons():
    rows = [_row("LOWB", 1.20, 40.0), _row("TOPE", 2.5, 12.0)]
    rec = _rec(rows, 1.38, trades_df=_bought_today("TOPE"))
    assert rec["beta_levers"]["trim"] is None and rec["trim_shares"] is None
    txt = rec["recommendation"]
    assert ("All holdings with a measured beta above your portfolio's beta (1.38) were bought "
            "today") in txt
    assert "The rest sit at or below it, so trimming them wouldn't lower it." in txt
    assert _NO_ELIGIBLE not in txt
    assert {c["ticker"] for c in rec["beta_trim_excluded_recent"]} == {"TOPE"}


# -- the invariant: a trim the card offers never raises the book -----------------------------

_SAVING = re.compile(r"saving ≈\$([-\d,]+)")


@pytest.mark.parametrize("book", [1.31, 1.38, 1.45, 1.8, 2.4])
@pytest.mark.parametrize("betas_weights", [
    [(1.20, 40.0), (1.10, 20.0), (2.0, 10.0)],
    [(1.35, 50.0), (1.40, 20.0), (1.50, 8.0), (3.0, 3.0)],
    [(2.0, 60.0), (1.0, 30.0)],
    [(1.0, 50.0), (1.2, 30.0), (1.3, 10.0)],
    [(4.15, 60.0), (2.0, 20.0)],
    [(1.9, 5.0), (1.8, 5.0), (1.7, 5.0), (1.6, 5.0), (1.5, 5.0)],
])
def test_grid_a_trim_never_raises_the_book_and_never_saves_a_negative(book, betas_weights):
    rows = [_row(f"N{i}", b, w) for i, (b, w) in enumerate(betas_weights)]
    rec = _rec(rows, book)
    if rec is None:                                    # book at/under the elevated line: no card
        assert book <= PORTFOLIO_BETA_ELEVATED
        return
    text = _all_text(rec)
    assert "$-" not in text
    lv = rec["beta_levers"]["trim"]
    if lv is None:
        assert rec["trim_shares"] is None
        return
    pick_beta = dict((f"N{i}", b) for i, (b, _w) in enumerate(betas_weights))[lv["ticker"]]
    assert pick_beta > book
    assert lv["new_beta_after"] <= book
    for m in _SAVING.finditer(text):
        assert int(m.group(1).replace(",", "")) >= 0


# -- #9: "trimming further" never quotes more than the whole position -------------------------

def _further_sentence(rec):
    m = re.search(r"Trimming further into \*\*HIGH\*\* — selling (.*?) in total", rec["recommendation"])
    assert m, rec["recommendation"]
    return m.group(1)


def _high_book(px, shares):
    mv = px * shares
    return [_row("HIGH", 2.0, mv / _PV * 100, px=px, shares=shares)]


def test_fractional_holding_needing_a_ceiling_above_the_shares_quotes_the_whole_position():
    # 10.4 sh; the target needs 10.30 sh -> whole shares 11 > 10.4 held. The old text read
    # "11 sh (...)  ≈106% of the position".
    need = dollars_to_target_trim(current_beta=1.36, current_value=_PV,
                                  target=PORTFOLIO_BETA_ELEVATED, position_beta=2.0)
    px = round(need / 10.3, 2)
    rec = _rec(_high_book(px, 10.4), 1.36)
    sentence = _further_sentence(rec)
    assert "11 sh" not in sentence and "106%" not in sentence
    assert "all 10.4 sh" in sentence and "100% of the position" in sentence
    pcts = [int(p) for p in re.findall(r"(\d+)%", rec["recommendation"])]
    assert max(pcts) <= 100


def test_whole_position_quote_when_the_share_count_is_unknown():
    need = dollars_to_target_trim(current_beta=1.36, current_value=_PV,
                                  target=PORTFOLIO_BETA_ELEVATED, position_beta=2.0)
    px = round(need / 0.98, 2)                     # one whole share (px) is dearer than the position
    mv = px * 0.98
    row = {"ticker": "HIGH", "beta": 2.0, "weight": mv / _PV * 100, "market_value": mv, "price": px}
    rec = _rec([row], 1.36)
    assert "Trimming further" in rec["recommendation"]
    sentence = _further_sentence(rec)
    assert sentence.startswith("the whole position") and "100% of the position" in sentence
    assert max(int(p) for p in re.findall(r"(\d+)%", rec["recommendation"])) <= 100


def test_exactly_the_held_shares_needed_reads_one_hundred_percent():
    # 10 sh @ $857.15: the target needs 9.9998 sh -> 10 whole shares = all of it
    rec = _rec(_high_book(857.15, 10.0), 1.36)
    sentence = _further_sentence(rec)
    assert sentence.startswith("10 sh (") and "100% of the position" in sentence
    assert "all " not in sentence


# -- B2: no cash-funded-add paragraph that contradicts "no trim lowers it" ---------------------

_OLD_ADD = "A cash-funded add of a defensive name reaches the same target"
_NEW_ADD = ("A cash-funded add of a lower-beta name is the lever that lowers it: it dilutes "
            "the book rather than removing a source.")


def test_no_eligible_name_swaps_the_cash_funded_add_paragraph_for_the_lever_line():
    rec = _rec([_row("A", 1.20, 40.0), _row("C", 1.0, 10.0)], 1.38)
    txt = rec["recommendation"]
    assert "than a trim needs" not in txt and _OLD_ADD not in txt
    assert txt.endswith(_NEW_ADD)


def test_bought_today_and_mixed_cases_keep_the_original_cash_funded_add_paragraph():
    for rows, bought in (([_row("TOPE", 2.5, 12.0), _row("NEXTE", 1.8, 8.0)], ("TOPE", "NEXTE")),
                         ([_row("LOWB", 1.20, 40.0), _row("TOPE", 2.5, 12.0)], ("TOPE",))):
        txt = _rec(rows, 1.38, trades_df=_bought_today(*bought))["recommendation"]
        assert _OLD_ADD in txt and "than a trim needs" in txt
        assert _NEW_ADD not in txt


def test_a_picked_trim_keeps_the_original_cash_funded_add_paragraph():
    txt = _rec([_row("HIGHB", 2.0, 10.0)], 1.38)["recommendation"]
    assert _OLD_ADD in txt and _NEW_ADD not in txt


# -- B1: add-blocking sets read the name the card sells, not just the top 3 ----------------------

def _four_name_book():
    # ranked by b*w: A, B, C, then FOURTH (the only name above the 1.38 book)
    return [_row("A", 1.20, 30.0), _row("B", 1.15, 25.0), _row("C", 1.10, 20.0),
            _row("FOURTH", 1.9, 6.0)]


def test_helper_returns_root_tickers_upper_cased_in_order_plus_the_beta_trim_name():
    rec = _rec(_four_name_book(), 1.38)
    assert risk_advisor.trim_target_tickers(rec) == ["A", "B", "C", "FOURTH"]
    lower = {"type": "beta", "root_tickers": [{"ticker": "aaa"}, {"ticker": "Bbb"}],
             "beta_levers": {"trim": {"ticker": "ccc"}}}
    assert risk_advisor.trim_target_tickers(lower) == ["AAA", "BBB", "CCC"]
    # the trim name already among the top 3 is not listed twice
    dup = {"type": "beta", "root_tickers": [{"ticker": "AAA"}],
           "beta_levers": {"trim": {"ticker": "aaa"}}}
    assert risk_advisor.trim_target_tickers(dup) == ["AAA"]


def test_helper_on_a_sharpe_rec_ignores_beta_levers_and_returns_only_root_tickers():
    rec = {"type": "sharpe", "root_tickers": [{"ticker": "xyz"}],
           "beta_levers": {"trim": {"ticker": "other"}}}
    assert risk_advisor.trim_target_tickers(rec) == ["XYZ"]


def test_helper_on_a_beta_rec_with_no_trim_returns_only_root_tickers():
    rec = _rec([_row("A", 1.20, 40.0), _row("C", 1.0, 10.0)], 1.38)
    assert rec["beta_levers"]["trim"] is None
    assert risk_advisor.trim_target_tickers(rec) == ["A", "C"]


@pytest.mark.parametrize("bad", [
    None, "x", 5, [], {}, {"type": "beta"}, {"type": "beta", "root_tickers": None},
    {"type": "beta", "root_tickers": ["AAA", None, 3, {"ticker": ""}, {"nope": 1}]},
    {"type": "beta", "root_tickers": [], "beta_levers": None},
    {"type": "beta", "root_tickers": [], "beta_levers": {"trim": "AAA"}},
    {"type": "beta", "root_tickers": [], "beta_levers": {"trim": {"ticker": None}}},
    {"type": "beta", "root_tickers": [], "beta_levers": {"trim": {"ticker": ""}}},
    {"type": "beta", "root_tickers": [], "beta_levers": {"trim": {"ticker": 7}}},
])
def test_helper_never_raises_on_a_malformed_rec(bad):
    out = risk_advisor.trim_target_tickers(bad)
    assert out == [] and isinstance(out, list)


def test_trim_targets_names_a_fourth_ranked_beta_trim_name_with_reason_beta():
    from stock_analyzer.daily_briefing import _trim_targets
    rec = _rec(_four_name_book(), 1.38)
    assert rec["priority"] in ("HIGH", "MEDIUM")
    got = _trim_targets([rec])
    assert got["FOURTH"]["reason"] == "beta" and got["FOURTH"]["priority"] == rec["priority"]
    assert set(got) == {"A", "B", "C", "FOURTH"}


def test_g01_blocks_an_add_to_the_fourth_ranked_name_the_beta_card_sells():
    from tests.test_beta_gate_grow_today import HIGH_BOOK, HIGH_TICK, _add_scn, _fit
    from stock_analyzer.daily_briefing import _grow_today
    from tests.test_grow_today_golden import _TODAY

    def run(levers):
        s = _add_scn(HIGH_TICK)
        risk_recs = [{"type": "beta", "priority": "HIGH", "title": "Beta too high",
                      "root_tickers": [{"ticker": "OTHERA"}, {"ticker": "OTHERB"},
                                       {"ticker": "OTHERC"}],
                      "beta_levers": levers}]
        port_df = make_port_df(s["port_rows"])
        ctx = {"tone": s["tone"], "sp500_pct": s["pct"], "nasdaq_pct": 1.0, "leading_sectors": []}
        return _grow_today(port_df, None, [], s["held_data"], _TODAY, 100_000.0, ctx,
                           risk_recs=risk_recs, beta_fit=_fit(HIGH_BOOK))

    blocked = run({"target": 1.3, "trim": {"ticker": "ZADDOK"}})
    assert "ZADDOK" in [i["ticker"] for i in blocked["risk_blocked_adds"]]
    assert "ZADDOK" not in [i["ticker"] for i in blocked["beta_blocked_adds"]]
    assert "ZADDOK" not in [i["ticker"] for i in blocked["add_positions"]]
    # control: with no trim name on the card it is not G-01 blocked (the pre-fix behaviour)
    free = run({"target": 1.3, "trim": None})
    assert "ZADDOK" not in [i["ticker"] for i in free["risk_blocked_adds"]]


def test_rebalancer_builds_its_risk_trim_set_through_the_shared_helper():
    path = Path(__file__).resolve().parent.parent / "app.py"
    tree = parse_file_cached(path)
    assigns = [n.lineno for n in ast.walk(tree)
               if isinstance(n, (ast.Assign, ast.AnnAssign))
               and any(isinstance(t, ast.Name) and t.id == "_rb_risk_trim_set"
                       for t in (n.targets if isinstance(n, ast.Assign) else [n.target]))]
    assert len(assigns) == 1, "the Rebalancer's _rb_risk_trim_set assignment moved"
    start = assigns[0]
    end = next(n.lineno for n in ast.walk(tree)
               if isinstance(n, ast.keyword) and n.arg == "risk_trim_set"
               and isinstance(n.value, ast.Name) and n.value.id == "_rb_risk_trim_set")
    assert end > start
    in_block = [n for n in ast.walk(tree) if getattr(n, "lineno", 0) and start <= n.lineno <= end]
    assert any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
               and n.func.attr == "trim_target_tickers" for n in in_block)
    assert not any(isinstance(n, ast.Constant) and n.value == "root_tickers" for n in in_block)

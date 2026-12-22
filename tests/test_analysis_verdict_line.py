"""Batch 1b C1a (docs/plans/batch-1b-golden-rule-legs.md, "C1a"): 📈 Analysis states ONE
decision under the verdict.

* `analysis_verdict_line.decision_line` relays the decision 🏠 Research a Stock already
  states (`buy_decision.research_view`), and for a HELD Sell / Strong Sell the Act Today sell
  state (`buy_decision.held_sell_line`), so the two pages cannot disagree on a ticker.
* The verdict rationales (`scoring.recommendation`, `etf_scoring`) describe; none says what to do.
* `util.withheld_notice_text` leaves the portfolio-wide withheld-score notice off 📈 Analysis.
* App wiring is pinned structurally (no test imports app.py).
"""
import ast
import pathlib

import pytest

from stock_analyzer import analysis_verdict_line as avl
from stock_analyzer import buy_decision as bd
from stock_analyzer import entry_eligibility as ee
from stock_analyzer import etf_scoring
from stock_analyzer import scoring
from stock_analyzer.constants import (
    COMPOSITE_BUY, COMPOSITE_HOLD, COMPOSITE_SELL, COMPOSITE_STRONG_BUY,
)
from stock_analyzer.util import score_withheld_banner_text, withheld_notice_text
from tests._ast_cache import shared_tree, source_segment
from tests.test_buy_decision import (
    FLAT, HOLD_S, NEG_NEWS, TICKER, _ADD, _NOT_CALLED, _PAUSED, _bundle, _decide,
    _etf_bundle, _held_book, _rv, _run,
)

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = _ROOT / "app.py"

_BREACH_CAP = ("⛔ Your stop is breached: price \\$9.50 is below your stop \\$10.00. "
               "Today's Brief says it sells at the next open.")


def _line(d, sells=frozenset(), *, stop=10.0, price=11.0, caption=None, **rv_kw):
    """`decision_line` for decision `d` the way the page wires it: the Research view and the
    held-sell relay, both built from the same `sells`."""
    view = _rv(d, sells=sells, **rv_kw)
    hs = bd.held_sell_line(TICKER, sells, stop, price=price)
    return avl.decision_line(d, view=view, held_sell=hs, breach_caption=caption)


def _shape(out):
    assert set(out) == {"text", "tone", "body", "source"}
    assert out["tone"] in ("green", "amber", "grey", "red")
    return out


# ───────────────────────────── withheld ────────────────────────────────────────────
@pytest.mark.parametrize("held", [False, True])
def test_a_withheld_verdict_has_no_decision_line(held):
    d = _decide(bundle={}, book=_held_book() if held else None)
    assert d["basis"] == "withheld"
    assert _line(d) is None


# ─────────────── a HELD Sell / Strong Sell: Act Today's sell state ──────────────────
@pytest.mark.parametrize("label", ["Sell", "Strong Sell"])
def test_held_sell_that_act_today_sells_is_the_act_today_line_in_red(label):
    d = _decide(bundle=_bundle(label), book=_held_book())
    out = _shape(_line(d, sells={TICKER}))
    assert out["tone"] == "red"
    assert out["text"] == _rv(d, sells={TICKER})["title"]
    assert "Act Today" in out["text"]


@pytest.mark.parametrize("label", ["Sell", "Strong Sell"])
def test_held_sell_with_a_breached_stop_names_the_breach_caption(label):
    d = _decide(bundle=_bundle(label), book=_held_book())
    out = _shape(_line(d, sells=frozenset(), price=9.5, caption=_BREACH_CAP))
    assert out["tone"] == "red"
    # the page escapes `$` itself; the line carries plain text
    assert out["text"] == _BREACH_CAP.replace("\\$", "$")
    assert "\\$" not in out["text"]


def test_held_sell_breached_without_a_caption_says_the_stop_rule():
    d = _decide(bundle=_bundle("Sell"), book=_held_book())
    out = _line(d, sells=frozenset(), price=9.5, caption=None)
    assert out["tone"] == "red"
    assert out["text"] == "Your held stop is breached — exit per Act Today's stop rule."
    assert _line(d, sells=None, price=9.5, caption="")["text"] == out["text"]


@pytest.mark.parametrize("label", ["Sell", "Strong Sell"])
def test_held_sell_checked_and_not_sold_is_no_sell_today_in_grey(label):
    d = _decide(bundle=_bundle(label), book=_held_book())
    out = _shape(_line(d, sells=frozenset()))
    assert out["tone"] == "grey"
    assert out["text"] == ("No sell today — Act Today doesn't sell NEWT; "
                           "the held stop $10.00 is the exit.")


@pytest.mark.parametrize("label", ["Sell", "Strong Sell"])
def test_held_sell_with_the_sell_check_unread_is_no_decision_in_grey(label):
    d = _decide(bundle=_bundle(label), book=_held_book())
    out = _shape(_line(d, sells=None))
    assert out["tone"] == "grey"
    assert out["text"] == "No sell decision — today's Act Today sell check couldn't run."


def test_held_sell_unpriced_holding_reads_the_views_no_decision_not_a_sell_state():
    d = _decide(bundle=_bundle("Sell"), book=_held_book(unpriced={TICKER}))
    out = _line(d, sells=frozenset())
    assert out["text"] == _rv(d)["title"]
    assert out["text"].startswith("No decision — ")


# ──────────── a HELD Hold / Buy: Grow Today's add call, relayed ─────────────────────
@pytest.mark.parametrize("label", ["Hold", "Buy", "Strong Buy"])
@pytest.mark.parametrize("grow,tone", [(_ADD, "green"), (_PAUSED, "amber"),
                                       (_NOT_CALLED, "grey"), (None, "grey")])
def test_held_hold_and_buy_relay_the_add_call(label, grow, tone):
    d = _decide(bundle=_bundle(label), book=_held_book(grow=grow))
    v = _rv(d)
    out = _shape(_line(d))
    assert out["text"] == v["title"] and out["tone"] == tone
    assert out["body"] == "" and out["source"] is None     # only the hold banner carries these


def test_held_buy_under_a_reduce_call_is_no_add_today():
    d = _decide(book=_held_book())
    out = _line(d, reduce=True)
    assert out["text"] == f"No add today — {TICKER} has an open Reduce/Exit call."
    assert out["tone"] == "amber"


def test_held_buy_the_trend_holds_keeps_the_banner_body_and_source():
    d = _decide(book=_held_book(), run=_run(trend=HOLD_S))
    v = _rv(d, trend_state=HOLD_S)
    assert v["badge"] == "Not an add today"
    out = _shape(_line(d, trend_state=HOLD_S))
    assert (out["text"], out["body"], out["source"]) == (v["title"], v["body"], v["source"])
    assert out["tone"] == "amber"


# ───────────────────────── NOT held: the entry decision ────────────────────────────
def test_not_held_buy_that_passes_is_buy_today():
    d = _decide()
    out = _shape(_line(d))
    assert out["text"] == "✅ Buy today — the entry checks pass" and out["tone"] == "green"
    # the Research body points at "▶ Analyze": nonsense on the Analysis page itself
    assert out["body"] == "" and out["source"] is None


@pytest.mark.parametrize("kw", [{"news": NEG_NEWS}, {"run": _run(trend=HOLD_S)}])
def test_not_held_buy_held_by_a_gate_is_the_hold_banner(kw):
    d = _decide(**kw)
    v = _rv(d, tone_state=FLAT, home_state=ee.HOME_NOT_TODAY, trend_state=HOLD_S)
    assert v["badge"] == "Not an entry today"
    out = _shape(_line(d, tone_state=FLAT, home_state=ee.HOME_NOT_TODAY, trend_state=HOLD_S))
    assert (out["text"], out["body"], out["source"]) == (v["title"], v["body"], v["source"])
    assert out["tone"] == "amber"


@pytest.mark.parametrize("label", ["Hold", "Sell", "Strong Sell"])
def test_not_held_non_buy_is_not_a_buy(label):
    out = _line(_decide(bundle=_bundle(label)))
    assert out["text"] == bd.not_a_buy_line(label) and out["tone"] == "grey"


def test_not_held_with_holdings_unread_is_no_decision():
    out = _line(_decide(book=_held_book(holdings_state="unknown")))
    assert out["text"] == "No decision — your holdings couldn't be checked this session"
    assert out["tone"] == "grey"


# ─────────────────────────────────── ETF ───────────────────────────────────────────
@pytest.mark.parametrize("label,want", [
    ("Buy", "✅ Buy today — the entry checks pass"),
    ("Hold", bd.not_a_buy_line("Hold")),
    ("Sell", bd.not_a_buy_line("Sell")),
])
def test_an_etf_reads_the_same_not_held_lines(label, want):
    assert _line(_decide(bundle=_etf_bundle(label)))["text"] == want


def test_a_held_etf_sell_reads_the_held_sell_state():
    d = _decide(bundle=_etf_bundle("Sell"), book=_held_book())
    assert d["basis"] == "etf" and d["held"] is True
    assert _line(d, sells=frozenset())["text"].startswith("No sell today — Act Today doesn't sell")


# ─────────────────────────────── never raises ──────────────────────────────────────
_CRASH = "No decision — the buy check couldn't run"


@pytest.mark.parametrize("decision,view,hs", [
    (_decide(), object(), None),                                  # a view that is not a dict
    (_decide(), None, None),
    (None, None, None),                                           # no decision at all
    ("x", {"title": "t", "tone": "green"}, None),
    (_decide(bundle=_bundle("Sell"), book=_held_book()), {"title": "t", "tone": "red"}, object()),
    (_decide(bundle=_bundle("Sell"), book=_held_book()), {"tone": "red"}, {"state": "sold"}),
])
def test_a_bad_input_is_the_crash_title_in_grey(decision, view, hs):
    out = avl.decision_line(decision, view=view, held_sell=hs, breach_caption=None)
    assert out is not None and out["text"] == _CRASH and out["tone"] == "grey"


def test_a_decision_that_crashed_is_the_crash_title():
    d = bd.decide(ticker=TICKER, bundle=_bundle(), sctx=None, news_items=None, book=None,
                  run=None, today=None, now_et=None, epoch=1)
    assert d["decide_crashed"] is True
    assert _line(d)["text"] == _CRASH


# ═══════════════ the verdict rationales describe; they never say what to do ═════════
_FORBIDDEN = ("may wait", "consider", "entry", "maintain")


def _stock_rationales():
    return [scoring.recommendation(s)["rationale"]
            for s in (COMPOSITE_STRONG_BUY, COMPOSITE_BUY, COMPOSITE_HOLD, COMPOSITE_SELL, 0.0)]


@pytest.mark.parametrize("text", _stock_rationales() + list(etf_scoring._ETF_RATIONALE.values()))
def test_no_rationale_says_what_to_do(text):
    low = text.lower()
    assert not [w for w in _FORBIDDEN if w in low], text


def test_the_rationale_texts_are_the_decided_descriptions():
    got = {scoring.recommendation(s)["label"]: scoring.recommendation(s)["rationale"]
           for s in (COMPOSITE_STRONG_BUY, COMPOSITE_BUY, COMPOSITE_HOLD, COMPOSITE_SELL, 0.0)}
    assert got == {
        "Strong Buy": "Strong technical momentum, solid fundamentals, and positive sentiment all align.",
        "Buy": "Positive signals across most dimensions.",
        "Hold": "Mixed signals across the pillars.",
        "Sell": "Weakening technicals or fundamentals.",
        "Strong Sell": "Multiple bearish signals. High risk of continued decline.",
    }
    # only the ETF Buy changed: "for the position" implied a holding
    assert etf_scoring._ETF_RATIONALE["Buy"] == (
        "Favorable technical trend and a reasonable expense ratio.")
    assert etf_scoring._ETF_RATIONALE["Strong Buy"].startswith("Strong technical trend and a cost-efficient")


def test_the_rationale_finder_does_fire():
    assert [w for w in _FORBIDDEN if w in "Favorable risk/reward entry".lower()] == ["entry"]


# ═══════════ Q2: the portfolio-wide withheld-score notice is not drawn on Analysis ═════
_ROWS = [{"ticker": "ANT"}]


def test_withheld_notice_is_none_on_analysis_and_unchanged_elsewhere():
    assert withheld_notice_text(_ROWS, "an") is None
    assert withheld_notice_text(_ROWS, "pf") == score_withheld_banner_text(_ROWS)
    assert withheld_notice_text(_ROWS, "") == score_withheld_banner_text(_ROWS)
    assert withheld_notice_text(None, "pf") is None
    assert withheld_notice_text([], "an") is None


def test_the_matching_the_analysis_page_clause_is_gone_on_every_page():
    for rows in (_ROWS, [{"ticker": "AAA"}, {"ticker": "BBB", "missing": ["Valuation"]},
                         {"ticker": "CCC", "missing": ["Technical"], "t_bars": 30}]):
        t = score_withheld_banner_text(rows)
        assert "matching the Analysis page" not in t and "here too" not in t
    assert score_withheld_banner_text(_ROWS).endswith(
        "a guess rather than a measurement — it's withheld. "
        "Price, weight, stops and risk metrics still apply.")
    t = score_withheld_banner_text([{"ticker": "AAA", "missing": ["Business Quality"]},
                                    {"ticker": "BBB", "missing": ["Technical"], "t_bars": 30}])
    assert "a guess rather than a measurement — it's withheld." in t


# ═════════════════════ app.py wiring, pinned structurally ═════════════════════════
def _app():
    return _APP.read_text(encoding="utf-8")


def _analysis_page():
    src = _app()
    a = src.index('elif page == "📈 Analysis":')
    return src[a:src.index('elif page == "📋 Watchlist":')]


def _app_fn(name):
    tree = shared_tree(_APP)
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    return source_segment(_app(), fn)


def test_research_and_analysis_both_call_the_one_input_helper():
    src = _app()
    assert src.count("def _decision_view_inputs(") == 1
    research = src[src.index("# ── Quick Research — label · input · button on one row"):
                   src.index("# ── Grow Today (before Act Today on bull days")]
    # Research passes Home's own book frame and its own surface: its behaviour is unchanged
    assert '_decision_view_inputs(_qr_t, _qr_dec, port_df, surface="research")' in research
    page = _analysis_page()
    assert "_decision_view_inputs(" in page and "_an_pdf" in page
    assert 'surface="research"' not in page
    # defined above Home (app.py runs top to bottom)
    assert src.index("def _decision_view_inputs(") < src.index(
        "# ── Quick Research — label · input · button on one row")


def test_the_input_helper_reads_the_exit_plans_held_row_and_sells():
    fn = _app_fn("_decision_view_inputs")
    assert "_held_stop_view.held_row(pdf, ticker)" in fn
    assert "_verified_act_today_sells()" in fn
    assert "act_sell_mention.analysis_plan_note(" in fn
    assert "act_today_precedence.is_stop_breached(" in fn
    assert '_get_or_offline(st.session_state, "_reduce_calls")' in fn
    assert "or {}" not in fn and "or []" not in fn


def test_analysis_sizes_before_the_strip_and_keeps_every_ask_output():
    page = _analysis_page()
    decide = page.index("_an_entry[_t] = buy_decision.decide(")
    loop = page.index("for _at, _ar in results.items():")
    plan = page.index("_an_bplan = _budget_downstream_plan(")
    dline = page.index("_an_dline[_t] = ")
    strip = page.index("if len(results) == 1:" + chr(10) + "        _an_strip_t")
    assert decide < loop < plan < dline < strip
    blk = page[loop:plan]
    assert "_an_ask_out[_at] = _an_out" in blk
    assert page.index("_an_ask_out = {}") < loop
    # the loop moved up as it was: the budget captions and `_an_sizing` stay where they were
    assert page.index("def _an_sizing(_t):") > page.index("_an_note in _entry_elig.analysis_notes(") > strip
    assert page.count("for _at, _ar in results.items():") == 1
    assert page.count("_an_bplan = _budget_downstream_plan(") == 1


def test_analysis_passes_its_own_plan_as_the_research_size():
    page = _analysis_page()
    i = page.index("_an_dline = {}")
    blk = page[i:page.index("if len(results) == 1:" + chr(10) + "        _an_strip_t", i)]
    assert "buy_decision.research_view(" in blk
    assert "analysis_verdict_line.decision_line(" in blk
    assert '"plan": _an_bplan' in blk and '"portfolio_value": portfolio_value' in blk
    assert '"net_capital": _f255_net_cap' in blk
    assert "size=_adl_sz" in blk
    # the same held row and stop caption the Exit Plan tab reads
    assert "_decision_view_inputs(_t, _adl_d, _an_pdf, price=_r[\"current_price\"])" in blk
    assert "buy_decision.held_sell_line(" in blk
    assert "_held_stop_view.held_exit_stop_caption(" in blk
    assert 'budget=_get_or_offline(st.session_state, "_new_position_budget_cache")' in blk
    for name in ("_an_tone_state", "_an_home_state", "_an_trend_state", "_an_built_at"):
        assert name in blk
    # a failed pre-pass is logged and says "couldn't run", never a silent blank
    assert "exc_info=True" in blk and "view=None" in blk


def test_the_single_ticker_strip_draws_the_decision_line_not_the_hold_banner():
    page = _analysis_page()
    i = page.index("if len(results) == 1:" + chr(10) + "        _an_strip_t")
    strip = page[i:page.index("if _an_need_ctx:", i)]
    assert "_an_dline.get(_an_strip_t)" in strip
    assert "analysis_hold_banner" not in strip and "_an_strip_b" not in page
    assert "_safe_text(" in strip
    assert "**" not in strip                       # no markdown bold inside the raw-HTML box
    # one box: the old amber "⏸" hold strip is gone from the top of the page
    assert "⏸ {_safe_html(_an_strip" not in page


def test_the_tab_headers_and_the_export_carry_the_decision_line():
    page = _analysis_page()
    # tab headers (ETF + stock): a "🚪" line under the rationale box, only on a multi-ticker page
    assert page.count('st.caption("🚪 " + _an_dline[ticker]["text"].replace("$", chr(92) + "$"))') == 2
    assert page.count("if len(results) > 1 and _an_dline.get(ticker) is not None:") == 2
    # the export: after the rationale, `$` escaped like the export's other lines
    exp = page[page.index("f\"**Rationale**: {_ap_display_rec['rationale']}\","):]
    assert exp.index("**Decision**") < 300
    assert "_an_dline[ticker]['text'].replace('$', chr(92) + '$')" in exp[:500]
    # a withheld row keeps its own lines (owner Q1b): no Decision line before its `continue`
    w = page[page.index("if _ap_withheld:"):]
    assert "**Decision**" not in w[:w.index("continue")]


def test_the_analyst_upside_pin_line_is_gone_from_both_renders():
    page = _analysis_page()
    assert "📍 {_safe_html(_sv_r['upside'])}" not in page
    assert "📍 {_safe_html(r['upside'])}" not in page
    assert "_sv_r.get('upside')" not in page


def test_the_withheld_notice_is_gated_through_the_pure_function():
    fn = _app_fn("_render_portfolio_stale_banner")
    assert "_withheld_notice_text(" in fn and "_score_withheld_banner_text(" not in fn
    assert "key_suffix" in fn
    # Home's own draw is unchanged
    assert _app().count("_score_withheld_banner_text(_pd_withheld)") == 1


def test_the_new_module_is_pure_and_a_gate_file():
    import sys
    src = (_ROOT / "stock_analyzer" / "analysis_verdict_line.py").read_text(encoding="utf-8")
    assert "import streamlit" not in src
    sys.path.insert(0, str(_ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/analysis_verdict_line.py" in p._GATE_FILES

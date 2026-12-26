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
    # Research passes Home's own book frame and its own surface (batch 1b C3b: through
    # `_relay_buy_view`, which hands them to the same helper): its behaviour is unchanged
    assert "view_pdf=port_df" in research and 'surface="research"' in research
    # (carry-in 8, batch 1b C3c: an AST check, not a whitespace-exact source pin)
    relay = next(n for n in ast.walk(shared_tree(_APP))
                 if isinstance(n, ast.FunctionDef) and n.name == "_relay_buy_view")
    helper_calls = [n for n in ast.walk(relay) if isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Name) and n.func.id == "_decision_view_inputs"]
    assert len(helper_calls) == 1
    assert [ast.unparse(a) for a in helper_calls[0].args] == ["ticker", "_rb_d", "view_pdf"]
    assert {k.arg: ast.unparse(k.value) for k in helper_calls[0].keywords} == {
        "surface": "surface"}
    page = _analysis_page()
    assert "_decision_view_inputs(" in page and "_an_pdf" in page
    assert 'surface="research"' not in page
    # defined above Home (app.py runs top to bottom)
    assert src.index("def _decision_view_inputs(") < src.index(
        "# ── Quick Research — label · input · button on one row")


def test_the_input_helper_reads_the_exit_plans_held_row_and_sells():
    fn = _app_fn("_decision_view_inputs")
    assert "_held_stop_view.held_row(pdf, ticker)" in fn
    # A6 C7: the sells come through `stale_withhold.analysis_read` over the one verified read
    assert "_verified_act_today_read()" in fn and "stale_withhold.analysis_read(" in fn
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


# ═══ Batch 1b C1b step 12 (BreachedHeldAddNoExitLine): a breached held stop is stated for ANY label ═══
@pytest.mark.parametrize("label", ["Hold", "Buy", "Strong Buy"])
@pytest.mark.parametrize("trend", [None, HOLD_S])
def test_held_hold_or_buy_with_a_breached_stop_states_the_exit(label, trend):
    run = _run(trend=trend) if trend else _run()
    d = _decide(bundle=_bundle(label), book=_held_book(), run=run)
    kw = {"trend_state": trend} if trend else {}
    # the Research view says "No add today — the stop is breached" (research_view's own leg);
    # the page's line says the EXIT, the breach caption, in red
    out = _shape(_line(d, sells=frozenset(), price=9.5, caption=_BREACH_CAP,
                       stop_breached=True, **kw))
    assert out["tone"] == "red"
    assert out["text"] == _BREACH_CAP.replace("\\$", "$")
    assert out["body"] == "" and out["source"] is None
    # no caption: the fallback wording
    dflt = _line(d, sells=frozenset(), price=9.5, caption=None, stop_breached=True, **kw)
    assert dflt["text"] == "Your held stop is breached — exit per Act Today's stop rule."


@pytest.mark.parametrize("label", ["Hold", "Buy", "Strong Buy"])
@pytest.mark.parametrize("trend", [None, HOLD_S])
def test_held_hold_or_buy_with_a_live_stop_keeps_the_relayed_add_call(label, trend):
    run = _run(trend=trend) if trend else _run()
    d = _decide(bundle=_bundle(label), book=_held_book(), run=run)
    kw = {"trend_state": trend} if trend else {}
    v = _rv(d, **kw)
    out = _line(d, sells=frozenset(), price=11.0, caption=_BREACH_CAP, **kw)
    assert out["text"] == v["title"]
    assert "breached" not in out["text"]


@pytest.mark.parametrize("label", ["Hold", "Buy"])
def test_held_hold_or_buy_that_act_today_sells_is_not_the_breach_line(label):
    # sold wins over breached (held_sell_line): the view's own Act Today line stands
    d = _decide(bundle=_bundle(label), book=_held_book())
    out = _line(d, sells={TICKER}, price=9.5, caption=_BREACH_CAP)
    assert out["text"] == _rv(d, sells={TICKER})["title"]


def test_the_breach_line_never_applies_to_a_not_held_name_or_a_broken_decision():
    # not held: no held stop to breach
    nd = _decide(bundle=_bundle("Hold"))
    hs = {"state": "breached", "line": None}
    assert avl.decision_line(nd, view=_rv(nd), held_sell=hs, breach_caption=_BREACH_CAP)[
        "text"] == bd.not_a_buy_line("Hold")
    # an unpriced holding / unread holdings read the view's own no-decision, never an exit
    for book in (_held_book(unpriced={TICKER}), _held_book(holdings_state="unknown")):
        d = _decide(bundle=_bundle("Hold"), book=book)
        out = avl.decision_line(d, view=_rv(d), held_sell=hs, breach_caption=_BREACH_CAP)
        assert out["text"] == _rv(d)["title"] and out["tone"] == "grey"
    # a withheld verdict still has no line
    w = _decide(bundle={}, book=_held_book())
    assert avl.decision_line(w, view=_rv(w), held_sell=hs, breach_caption=_BREACH_CAP) is None


def test_a_non_breached_held_sell_state_never_makes_a_hold_a_sell_line():
    d = _decide(bundle=_bundle("Hold"), book=_held_book())
    for hs in ({"state": "not_sold", "line": "No sell today"}, {"state": "unknown", "line": "x"},
               {"state": "sold", "line": None}, None, object()):
        out = avl.decision_line(d, view=_rv(d), held_sell=hs, breach_caption=_BREACH_CAP)
        assert out["text"] == _rv(d)["title"]


# ═══ Batch 1b C1b steps 7-9: the journal buttons say only the app's call ═══════════════
_NO_SELL = "No sell today — Act Today doesn't sell NEWT."
_SELL_UNREAD = "No sell decision — the sell check couldn't run."
_LOG = "Log the sale from 📒 Trade Journal."


def test_sell_button_in_the_cover_shows_with_the_covers_shares():
    out = avl.sell_button("newt", {"NEWT": {"exit": False, "shares": 7}})
    assert out == {"show": True, "shares": 7, "caption": None}


def test_sell_button_exit_without_a_count_uses_the_held_shares():
    cover = {"NEWT": {"exit": True, "shares": None}}
    assert avl.sell_button("NEWT", cover, held_shares=12.5)["shares"] == 12.5
    assert avl.sell_button("NEWT", cover)["shares"] is None
    # a partial sell of unknown size is never the whole position
    part = {"NEWT": {"exit": False, "shares": None}}
    assert avl.sell_button("NEWT", part, held_shares=12.5) == {
        "show": True, "shares": None, "caption": None}
    # a bad / bool / zero count is no count
    for bad in (0, -1, True, "3", float("nan"), 1.5):
        assert avl.sell_button("NEWT", {"NEWT": {"exit": False, "shares": bad}})["shares"] is None
    # a malformed entry is still "in the cover"
    assert avl.sell_button("NEWT", {"NEWT": "x"})["show"] is True


def test_sell_button_cover_without_the_ticker_has_no_button_and_says_why():
    out = avl.sell_button("NEWT", {"OTHER": {"exit": True, "shares": None}})
    assert out == {"show": False, "shares": None, "caption": _NO_SELL}
    assert avl.sell_button("NEWT", {})["caption"] == _NO_SELL


def test_sell_button_when_the_check_could_not_run_has_no_button_and_says_so():
    for cover in (None, "x", [("NEWT", 1)], 3):
        out = avl.sell_button("NEWT", cover)
        assert out == {"show": False, "shares": None, "caption": _SELL_UNREAD}


def test_sell_button_owner_q3_a_breach_outside_the_cover_gets_no_button():
    for cover in ({}, None, {"OTHER": {}}):
        out = avl.sell_button("NEWT", cover, breached=True)
        assert out == {"show": False, "shares": None, "caption": _LOG}
    # inside the cover the breach changes nothing: Act Today sells it
    assert avl.sell_button("NEWT", {"NEWT": {"exit": True, "shares": None}},
                           breached=True, held_shares=3)["show"] is True


def test_sell_button_never_raises():
    for t in (None, "", "  ", object()):
        out = avl.sell_button(t, {"NEWT": {}})
        assert out["show"] is False and out["caption"]
    assert avl.sell_button("NEWT", {"NEWT": {"shares": 2}}, held_shares=object())["show"] is True


def test_sell_signal_context_is_the_reduce_calls_text_else_the_brief_trim_label():
    from datetime import date
    from stock_analyzer import sell_trigger_prefill as stp
    today = date(2026, 12, 21)
    calls = {"NEWT": {"kind": "stop_breach"}}
    assert avl.sell_signal_context("newt", today, calls, True) == "Sell trigger: stop breach"
    # no mapped call / stale cache / no cache: the label Act Today's trim button writes
    for rc, fresh in (({}, True), (calls, False), (None, True), ("x", True)):
        assert avl.sell_signal_context("NEWT", today, rc, fresh) == stp.BRIEF_TRIM_LABEL
    assert avl.sell_signal_context(object(), None, None, None) == stp.BRIEF_TRIM_LABEL


_ADD_VERDICT = {"state": "add", "reason": "Grow Today's add call today",
                "item": {"sizing": {"shares": 4}}}


def test_add_button_shows_only_on_an_add_call_that_act_today_does_not_sell():
    out = avl.add_button("NEWT", _ADD_VERDICT, False)
    assert out == {"show": True, "shares": 4, "caption": None}
    # an add call with no size on the verdict: hidden, saying so (the drill-down reads the verdict's size)
    for bare in ({"state": "add", "item": {"sizing": {}}}, {"state": "add"}):
        assert avl.add_button("NEWT", bare, False) == {
            "show": False, "shares": None,
            "caption": "📒 Add button hidden — Grow Today has no add size for NEWT today."}
    for bad in (0, -2, True, "3", float("inf")):
        v = {"state": "add", "item": {"sizing": {"shares": bad}}}
        assert avl.add_button("NEWT", v, False)["show"] is False


def test_add_button_the_callers_own_sizing_decides_when_given():
    # 📈 Analysis sizes the add itself (its plan): `sized` is that plan's yes / no
    bare = {"state": "add"}
    assert avl.add_button("NEWT", bare, False, sized=True) == {
        "show": True, "shares": None, "caption": None}
    assert avl.add_button("NEWT", _ADD_VERDICT, False, sized=False) == {
        "show": False, "shares": None, "caption": "📒 Add button hidden — no add size today (see above)."}
    assert avl.add_button("NEWT", _ADD_VERDICT, False, sized=None)["show"] is True


def test_add_button_a_hold_has_no_button_and_says_where_the_size_is():
    out = avl.add_button("NEWT", _ADD_VERDICT, False, button=False, sized=False)
    assert out == {"show": False, "shares": None, "caption":
                   "📒 Add button hidden — the size is on its 🏠 Grow Today card on Home."}
    # the other states read as they do for a button
    assert avl.add_button("NEWT", {"state": "paused"}, False, button=False)["caption"].endswith(
        "isn't calling an add on NEWT today.")


_BREACH_ADD = "📒 Add button hidden — the stop is breached."


@pytest.mark.parametrize("verdict", [_ADD_VERDICT, {"state": "add"}, {"state": "paused"},
                                     {"state": "not_called"}, {"state": "unknown"}, None])
@pytest.mark.parametrize("act_sold", [False, True, None])
@pytest.mark.parametrize("kw", [{}, {"sized": True}, {"sized": False}, {"button": False}])
def test_add_button_a_breached_stop_hides_the_add_whatever_else_is_true(verdict, act_sold, kw):
    # checked FIRST: the breach caption beats a sold name, an unread sell check, an add call
    out = avl.add_button("NEWT", verdict, act_sold, breached=True, **kw)
    assert out == {"show": False, "shares": None, "caption": _BREACH_ADD}


@pytest.mark.parametrize("verdict", [_ADD_VERDICT, {"state": "paused"}, None])
def test_add_button_not_breached_changes_nothing(verdict):
    for flag in (False, None, "yes"):
        assert avl.add_button("NEWT", verdict, False, breached=flag) == avl.add_button(
            "NEWT", verdict, False)


@pytest.mark.parametrize("state,caption", [
    ("paused", "📒 Add button hidden — Grow Today isn't calling an add on NEWT today."),
    ("not_called", "📒 Add button hidden — Grow Today isn't calling an add on NEWT today."),
    ("unknown", "📒 Add button hidden — Grow Today's add call for NEWT isn't available."),
])
def test_add_button_hides_with_the_existing_wording_for_every_other_state(state, caption):
    out = avl.add_button("NEWT", {"state": state, "reason": "r"}, False)
    assert out == {"show": False, "shares": None, "caption": caption}


@pytest.mark.parametrize("verdict", [_ADD_VERDICT, {"state": "paused"}, {"state": "unknown"}, None])
def test_add_button_a_name_act_today_sells_never_gets_an_add(verdict):
    out = avl.add_button("NEWT", verdict, True)
    assert out == {"show": False, "shares": None,
                   "caption": "📒 Add button hidden — Act Today sells NEWT today."}


@pytest.mark.parametrize("verdict", [_ADD_VERDICT, {"state": "paused"}, None])
def test_add_button_an_unchecked_sell_check_fails_closed(verdict):
    for sold in (None, "yes", 1):
        out = avl.add_button("NEWT", verdict, sold)
        assert out["show"] is False and out["shares"] is None
        assert out["caption"] == ("📒 Add button hidden — today's Act Today sell check "
                                  "couldn't run.")


def test_add_button_a_missing_or_garbled_verdict_is_unavailable_and_never_raises():
    for v in (None, "x", [], {"state": 5}, {}):
        out = avl.add_button("NEWT", v, False)
        assert out["show"] is False
        assert out["caption"] == "📒 Add button hidden — Grow Today's add call for NEWT isn't available."
    assert avl.add_button(None, _ADD_VERDICT, False)["show"] is False


# ─── app.py wiring ───────────────────────────────────────────────────────────────────────
def _calls_named(tree, attr):
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            f = n.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
            if name == attr:
                out.append(n)
    return out


def _kw(call, name):
    return next((k.value for k in call.keywords if k.arg == name), None)


def test_one_helper_draws_every_holder_sell_button_from_act_today():
    fn = ast.parse(_app_fn("_render_sell_per_act_today"))
    btns = [c for c in _calls_named(fn, "_render_trade_button")
            if isinstance(_kw(c, "suggested_action"), ast.Constant)
            and _kw(c, "suggested_action").value == "SELL"]
    assert len(btns) == 1
    b = btns[0]
    # the consumer end: trigger / followed / label, and the producer end: shares from the button
    assert _kw(b, "trigger").value == "RECOMMENDATION"
    assert _kw(b, "followed_intent").value == "yes"
    assert _kw(b, "label").value == "📒 Sell per Act Today"
    assert ast.unparse(_kw(b, "shares")) == "sell_btn['shares']"
    # and it is drawn only under the sell_button's own show flag
    ifs = [n for n in ast.walk(fn) if isinstance(n, ast.If) and "['show']" in ast.unparse(n.test)]
    assert ifs and any(b in list(ast.walk(i)) for i in ifs)
    src = _app_fn("_render_sell_per_act_today")
    assert "sell_signal_context(" in src


def test_no_other_holder_sell_button_is_drawn_on_analysis_or_the_drill_down():
    page = _analysis_page()
    src = _app()
    drill = src[src.index("# Per-position drill-down"):src.index("d1, d2, d3, d4 = st.columns(4)",
                                                                  src.index("# Per-position drill-down"))]
    for blk in (page, drill):
        assert 'suggested_action="SELL"' not in blk
        assert "_render_sell_per_act_today(" in blk
        assert "analysis_verdict_line.sell_button(" in blk
    assert "_ap_followed_sell" not in src and "_ps_is_sell_signal" not in src
    assert 'label=f"📒 Trim {ticker}"' not in src
    assert 'label=f"📒 Sell {ticker}"' not in page and 'label=f"📒 Sell {sel}"' not in drill
    # the not-held Buy keeps its own intent
    assert "_ap_followed_buy" in page


def test_the_analysis_sell_buttons_read_one_cover_and_the_held_stop():
    page = _analysis_page()
    blk = page[page.index("_ap_sb = "):]
    # A6 C7: the cover is `analysis_read`'s, and the buttons are built above the plan tab
    assert '_ap_cover = _an_ar["cover"] if _sa_holding else None' in page
    assert 'held_shares=(_ap_held_shares if _an_ar["held_shares_ok"] else None)' in blk[:600]
    assert "buy_decision.stop_breached(" in page[page.index("_ap_breached = ("):]
    assert page.count("_render_sell_per_act_today(") == 3


def test_the_drill_down_add_goes_through_add_button_and_grow_todays_verdict():
    src = _app()
    drill = src[src.index("# Per-position drill-down"):src.index("d1, d2, d3, d4 = st.columns(4)",
                                                                  src.index("# Per-position drill-down"))]
    assert "buy_decision.held_add_for(" in drill
    assert "analysis_verdict_line.add_button(" in drill
    assert "_buy_book_inputs()" in drill
    i = drill.index('label=f"📒 Add to {sel}"')
    seg = drill[drill.rindex("_render_trade_button(", 0, i):i]
    assert 'trigger="RECOMMENDATION"' in seg and 'followed_intent="yes"' in seg
    assert 'followed_intent=("yes" if "Buy" in _ps_sig else None)' not in drill


def test_the_re_evaluate_and_entry_thesis_nags_are_gone():
    src = _app()
    assert "Re-evaluate this large position" not in src
    assert "Log your entry thesis next time" not in src
    assert "original reasoning before trimming" not in src
    i = src.index("def _render_journal_context(")
    blk = src[i:src.index("# Buy-check C3c: tickers whose C3b", i)]
    assert "📒 No Trade Journal entry found for" in blk
    # the lesson text is escaped like the thesis (it was raw)
    assert "_safe_html(str(_l_clip))" in blk and "{_l_clip}”" not in blk
    assert "_safe_html(str(_t_clip))" in blk and "_html.escape(" not in blk


def test_the_new_buttons_pure_functions_never_import_streamlit():
    src = (_ROOT / "stock_analyzer" / "analysis_verdict_line.py").read_text(encoding="utf-8")
    assert "import streamlit" not in src


# ─── C1b review fixes: a breached stop hides every Add; the drill-down states the exit call ───
def _drill_down():
    src = _app()
    a = src.index("# Per-position drill-down")
    return src[a:src.index("d1, d2, d3, d4 = st.columns(4)", a)]


def _fragment(whole, blk):
    """Parse `blk` (a slice of `whole` that begins mid-line) with its original indentation."""
    ls = whole.rindex("\n", 0, whole.index(blk)) + 1
    return ast.parse("if True:\n" + whole[ls:whole.index(blk) + len(blk)])


def test_both_add_sites_pass_the_breach_to_add_button():
    drill = _drill_down()
    page = _analysis_page()
    ap = page[page.index("_ap_ab = ("):page.index("with plan_tab:")]
    for name, blk in (("drill-down", drill), ("analysis", ap)):
        calls = _calls_named(_fragment(_app(), blk), "add_button")
        assert len(calls) == 1, name
        br = _kw(calls[0], "breached")
        assert br is not None and "breach" in ast.unparse(br), name
    # the breach flag is the app's own stop rule, the same one the Sell button reads
    assert "_ps_breached = buy_decision.stop_breached(" in drill
    assert "breached=_ps_breached" in drill
    seg = page[page.index("_ap_breached = ("):page.index("_ap_sb = (")]
    assert "buy_decision.stop_breached(" in seg and "Gap to Stop (%)" in seg
    assert page.count("breached=_ap_breached") == 2          # the sell button and the add button


def test_the_analysis_add_captions_all_come_from_add_button():
    page = _analysis_page()
    t = page[page.index("# ── Trade actions"):page.index("with _ap_c3:", page.index("# ── Trade actions"))]
    # no hand-written add-hidden caption is left beside the call it must match
    assert "Grow Today isn't calling an" not in t
    assert "Grow Today's add call for" not in t
    assert "no add size today" not in t
    assert t.count('st.caption(_ap_ab["caption"])') == 2     # held Hold, held Buy
    # the held Buy shows the button only when add_button says so
    assert 'elif _sa_holding and not _ap_ab["show"]:' in t
    # a Hold has no button of its own: add_button words where the size is
    # (A6 C7: `_ap_ab` is built above the plan tab)
    assert "button=not _sa_is_hold" in page[page.index("_ap_ab = ("):page.index("with plan_tab:")]


def test_the_drill_down_states_the_exit_call_when_a_breach_gets_no_sell_button():
    drill = _drill_down()
    tree = _fragment(_app(), drill)
    calls = _calls_named(tree, "held_exit_stop_caption")
    assert len(calls) == 1
    # the Exit Plan's own caption, from the drill-down's held row and price
    assert ast.unparse(calls[0]) == "_held_stop_view.held_exit_stop_caption(ps_row.to_dict(), price, _now_et())"
    # drawn only on a breach with no sell button, BEFORE the sell caption, with the fallback line
    i = drill.index("if _ps_breached and not _ps_sb[\"show\"]:")
    assert i < drill.index("_render_sell_per_act_today(")
    seg = drill[i:drill.index("_render_sell_per_act_today(")]
    assert "held_exit_stop_caption(" in seg and "analysis_verdict_line.BREACHED_DEFAULT" in seg


def test_the_breach_fallback_is_the_owner_confirmed_line():
    assert avl.BREACHED_DEFAULT == "Your held stop is breached — exit per Act Today's stop rule."

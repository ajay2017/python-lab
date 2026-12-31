"""Decision-consistency Phase 1 ratchet (docs/plans/decision-consistency.md; spec
c:/tmp/lane_c/dc_phase1/spec_v2.md v2 + v2.1 + v2.2 folds, owner Q1-Q9 2026-12-30).

Part 1 (this block): planted-snippet tests that pin the extractor in
tests/_decision_surface_ast.py, rule by rule, so no rule is left to the builder.
Part 2 (appended at D2): the registry / baseline ratchet against the real tree.

Snippets are tiny, so a plain ast.parse is fine here (the conftest guard only
fires on a >1M-char source).
"""
from __future__ import annotations

import ast
import textwrap
from collections import Counter

import pytest

from tests import _decision_surface_ast as dsa

pytestmark = pytest.mark.fast


def _tree(src: str) -> ast.Module:
    return ast.parse(textwrap.dedent(src))


PAGE_CLASS = {
    "🏠 Home": "D",
    "📈 Analysis": "D",
    "🥧 Portfolio Overview": "D",
    "🔗 Risk Analysis": "D",
    "📅 Economic Calendar": "F",
    "🎖️ Recommendation Outcomes": "H",
}
H_SUB = frozenset({"page:🔗 Risk Analysis/with:_ra_tab_stress"})
SCANNED = frozenset({"page:📅 Economic Calendar/with:_post_tab"})


def _l2(src, scanned=SCANNED, h_sub=H_SUB):
    return dsa.app_l2_hits(_tree(src), page_class=PAGE_CLASS, h_subanchors=h_sub,
                           scanned_prefixes=scanned)


def _keys(counter):
    return {(k[1], k[2]) for k in counter}


# ── text extraction and normalization ─────────────────────────────────────────────────────────


def test_fstring_constant_parts_join_with_braces():
    lits = dsa.app_literals(_tree('''
        if page == "🏠 Home":
            st.info(f"Hold your {n} shares — add if the score reaches {COMPOSITE_BUY}")
    '''))
    assert [l.text for l in lits] == ["Hold your {} shares — add if the score reaches {}"]
    assert lits[0].anchor == "page:🏠 Home"


def test_adjacent_literals_read_as_one_text():
    lits = dsa.app_literals(_tree('''
        if page == "🏠 Home":
            st.caption("it. The recommendation stands; this is a structured second "
                       "opinion before you act.")
    '''))
    assert lits[0].text == ("it. The recommendation stands; this is a structured second "
                            "opinion before you act.")


def test_plain_constant_replacement_fields_normalize_to_braces():
    lits = dsa.app_literals(_tree('''
        if page == "🏠 Home":
            st.info("sell {:,} shares of {t}".format(n, t=t))
    '''))
    assert lits[0].text == "sell {} shares of {}"


def test_docstrings_are_excluded():
    lits = dsa.app_literals(_tree('''
        """Sell 5 shares before the release."""
        def _helper():
            """Trim to 15% before earnings."""
            return 1
    '''))
    assert lits == []


def test_whitespace_collapses_in_segments():
    hits = dsa.phrase_hits("Hold   your\n 5 shares.  Next sentence.")
    assert ("h1", "Hold your 5 shares.") in hits


# ── patterns (v2 §5.2 table, widened by F5; all IGNORECASE) ───────────────────────────────────


@pytest.mark.parametrize("text, pid", [
    ("Reduce {}% before the release: **sell {} {} (≈${})**.", "s1"),
    ("Reduce {}% before the release: **sell {} {} (≈${})**.", "s3"),
    ("Reduce {}% before the release: **sell {} {} (≈${})**.", "w1"),
    ("**Trim to ≈{}% weight: sell {} (≈${})** before earnings.", "s1"),
    ("**Trim to ≈{}% weight: sell {} (≈${})** before earnings.", "s2"),
    ("**Trim to ≈{}% weight: sell {} (≈${})** before earnings.", "w1"),
    ("Trim ≈{}% ({} shares)", "s1"),
    ("trim about {}% of it", "s1"),
    ("trim ~{} shares", "s1"),
    ("Trim to ≈15% weight", "s2"),
    ("reduce 50% now", "s3"),
    ("SELL ALL before close", "s1"),
    ("Buy it today", "w2"),
    ("Enter now", "w3"),
    ("We recommend trimming the name", "a1"),
    ("Best practice would recommend trimming these", "a2"),
    ("Hold your 5 shares", "h1"),
    ("Hold — limited direct exposure.", "h2"),
    ("No pre-event action needed.", "h3"),
    ("acceptable at current size", "h4"),
    ("don't sell into the dip", "h5"),
    ("this is almost always worth the wait.", "h6"),
    ("Hold and reassess at next catalyst.", "h7"),
    ("Wait for LTCG", "h8"),
    ("Reallocate to: XLV", "p1"),
    ("Suggested size: 10 shares", "p2"),
    ("Neither reading overrides the other.", "d1"),
    ("shown rather than resolved", "d2"),
    ("Diagnostic only.", "d3"),
    ("this is a structured second opinion", "d4"),
    ("The recommendation stands; fine.", "d5"),
    ("the recommendation above is unchanged.", "d5"),
    ("This is not a directive.", "d6"),
    ("Does not change any recommendation.", "d7"),
    ("Context only — fine.", "d8"),
])
def test_pattern_fires(text, pid):
    assert pid in {p for p, _ in dsa.phrase_hits(text)}


@pytest.mark.parametrize("text", [
    "followed an app exit",
    "sizes no sale and no buy",
    "Holdings",
    "household",
])
def test_negative_fixtures_fire_nothing(text):
    assert dsa.phrase_hits(text) == []


def test_segment_is_the_matched_sentence():
    hits = dsa.phrase_hits("First part. Waiting until then can cut the tax rate. "
                           "Context only — the recommendation above is unchanged.")
    segs = {p: s for p, s in hits}
    assert segs["d8"] == "Context only — the recommendation above is unchanged."
    assert segs["d5"] == "Context only — the recommendation above is unchanged."


# ── anchor grammar (S6) and inheritance ───────────────────────────────────────────────────────


def test_anchor_page_branch_with_and_container():
    lits = dsa.app_literals(_tree('''
        if page == "🏠 Home":
            pass
        elif page == "🥧 Portfolio Overview":
            with _pa_tab_tax:
                with _alert_ph_x.container():
                    st.write("x1")
    '''))
    assert lits[0].anchor == "page:🥧 Portfolio Overview/with:_pa_tab_tax/with:_alert_ph_x"


def test_with_non_name_items_add_nothing():
    lits = dsa.app_literals(_tree('''
        if page == "🏠 Home":
            with st.expander("t"), _c1:
                st.write("x1")
    '''))
    assert lits[-1].anchor == "page:🏠 Home/with:_c1"


def test_streamlit_container_wrapper_adds_nothing():
    lits = dsa.app_literals(_tree('''
        if page == "🏠 Home":
            with st.container(key="k"):
                with st:
                    st.write("x1")
    '''))
    assert lits[-1].anchor == "page:🏠 Home"


def test_nested_def_inside_page_adds_def_element():
    lits = dsa.app_literals(_tree('''
        if page == "🏠 Home":
            def _inner():
                st.write("x1")
            _inner()
    '''))
    assert lits[0].anchor == "page:🏠 Home/def:_inner"


def test_single_caller_module_def_inherits_the_caller_anchor():
    """'Must NOT flag 1': a block moved into a def called once keeps its keys."""
    before = _l2('''
        if page == "🥧 Portfolio Overview":
            with _pa_tab_tax:
                with _c2:
                    st.write("this is almost always worth the wait.")
    ''')
    after = _l2('''
        def _render_tax_tab():
            with _c2:
                st.write("this is almost always worth the wait.")
        if page == "🥧 Portfolio Overview":
            with _pa_tab_tax:
                _render_tax_tab()
    ''')
    assert before == after and before


def test_inheritance_is_transitive_and_multi_caller_is_own_anchor():
    lits = dsa.app_literals(_tree('''
        def _leaf():
            st.write("leaf")
        def _mid():
            _leaf()
        def _shared():
            st.write("shared")
        if page == "🏠 Home":
            _mid()
            _shared()
        elif page == "📈 Analysis":
            _shared()
    '''))
    by_text = {l.text: l.anchor for l in lits}
    assert by_text["leaf"] == "page:🏠 Home"
    assert by_text["shared"] == "def:_shared"


def test_two_calls_from_one_anchor_still_inherit():
    lits = dsa.app_literals(_tree('''
        def _r():
            st.write("r")
        if page == "🏠 Home":
            _r()
            _r()
    '''))
    assert lits[0].anchor == "page:🏠 Home"


def test_def_with_no_resolvable_caller_is_own_anchor():
    lits = dsa.app_literals(_tree('''
        def _cb():
            st.write("cb")
        if page == "🏠 Home":
            st.button("go", on_click=_cb)
    '''))
    assert {l.text: l.anchor for l in lits}["cb"] == "def:_cb"


# ── page class and L2 scope (F2, G2) ──────────────────────────────────────────────────────────


def test_l2_rule1_h_subanchor_on_d_page_not_scanned():
    assert _l2('''
        if page == "🔗 Risk Analysis":
            with _ra_tab_stress:
                st.write("Sell 5 shares now.")
    ''') == Counter()


def test_l2_d_page_scanned_with_count_key():
    hits = _l2('''
        if page == "📈 Analysis":
            st.info(f"Hold your {n} shares — add if the score reaches {x}")
            st.info(f"Hold your {n} shares — add if the score reaches {x}")
    ''')
    key = ("app.py", "page:📈 Analysis", "h1", "Hold your {} shares — add if the score reaches {}")
    assert hits[key] == 2


def test_l2_rule2a_def_with_d_and_h_callers_is_scanned():
    hits = _l2('''
        def _render_debate_result():
            st.caption("this is a structured second opinion before you act.")
        if page == "🎖️ Recommendation Outcomes":
            _render_debate_result()
        elif page == "🏠 Home":
            _render_debate_result()
    ''')
    assert ("def:_render_debate_result", "d4") in _keys(hits)


def test_l2_rule2b_def_with_no_caller_is_scanned():
    hits = _l2('''
        def _cb():
            st.write("Sell 5 shares now.")
    ''')
    assert ("def:_cb", "s1") in _keys(hits)


def test_l2_rule3_nested_with_under_registered_f_surface_keyed_under_its_path():
    hits = _l2('''
        if page == "📅 Economic Calendar":
            with _post_tab:
                with _ppc2:
                    st.markdown(f"sell {n} shares at the open")
    ''')
    assert ("page:📅 Economic Calendar/with:_post_tab/with:_ppc2", "s1") in _keys(hits)


def test_l2_rule5_f_page_outside_registered_surface_not_scanned():
    assert _l2('''
        if page == "📅 Economic Calendar":
            with _other_tab:
                st.markdown(f"sell {n} shares at the open")
    ''') == Counter()


def test_l2_rule5_h_subtab_under_registered_surface_is_scanned():
    hits = _l2('''
        if page == "🔗 Risk Analysis":
            with _ra_tab_stress:
                st.write("Sell 5 shares now.")
    ''', scanned=frozenset({"page:🔗 Risk Analysis/with:_ra_tab_stress"}))
    assert ("page:🔗 Risk Analysis/with:_ra_tab_stress", "s1") in _keys(hits)


def test_l2_h_page_ledger_cell_not_scanned():
    """'Must NOT flag 2'."""
    assert _l2('''
        if page == "🎖️ Recommendation Outcomes":
            st.write(f"Buy {n} sh at ${p} on {d}")
    ''') == Counter()


def test_l2_g2_hit_under_no_page_branch_is_class_d():
    hits = _l2('''
        with st.sidebar:
            st.caption("Sell 5 shares now.")
    ''')
    assert ("", "s1") in _keys(hits)


def test_page_prefix_match_is_by_path_element_not_string_prefix():
    assert dsa.under_prefix("page:A/with:_t/with:_x", "page:A/with:_t")
    assert dsa.under_prefix("page:A/with:_t", "page:A/with:_t")
    assert not dsa.under_prefix("page:A/with:_tab2", "page:A/with:_t")


# ── calls: scope-aware aliases (S9) ───────────────────────────────────────────────────────────


def test_calls_resolve_module_and_scoped_aliases():
    calls = dsa.app_calls(_tree('''
        from stock_analyzer.macro_playbook import build_event_playbooks
        from stock_analyzer import act_today_view as _atv
        import stock_analyzer.portfolio as pf
        if page == "🏠 Home":
            _atv.act_today_view(b)
            pf.alerts(x)
        elif page == "🧵 Thesis":
            from stock_analyzer import thesis_card as _tc
            _tc.detect_tension(a, b, c, d)
        elif page == "📅 Economic Calendar":
            with _play_tab:
                build_event_playbooks(a, b, c)
                _tc.detect_tension(a, b, c, d)
    '''))
    got = [(c.anchor, c.callee) for c in calls]
    assert ("page:🏠 Home", "stock_analyzer.act_today_view.act_today_view") in got
    assert ("page:🏠 Home", "stock_analyzer.portfolio.alerts") in got
    assert ("page:🧵 Thesis", "stock_analyzer.thesis_card.detect_tension") in got
    assert ("page:📅 Economic Calendar/with:_play_tab",
            "stock_analyzer.macro_playbook.build_event_playbooks") in got
    # the 🧵 import binds only inside its branch
    assert ("page:📅 Economic Calendar/with:_play_tab",
            "stock_analyzer.thesis_card.detect_tension") not in got


def test_calls_to_app_defs_are_app_qualified_and_in_source_order():
    calls = dsa.app_calls(_tree('''
        def _relay_buy_view(t):
            return t
        if page == "🏠 Home":
            _relay_buy_view("A")
            _relay_buy_view("B")
    '''))
    home = [c for c in calls if c.callee == "app._relay_buy_view"]
    assert [c.lineno for c in home] == sorted(c.lineno for c in home) and len(home) == 2


def test_module_calls_anchor_is_function_qualname():
    calls = dsa.module_calls(_tree('''
        from stock_analyzer import notify
        class R:
            def go(self):
                notify.render_alert_email(x)
        def top():
            def inner():
                notify.render_pullback_email(y)
            inner()
        notify.ping()
    '''), "cron_runner.py")
    got = {(c.anchor, c.callee) for c in calls}
    assert ("R.go", "stock_analyzer.notify.render_alert_email") in got
    assert ("top.inner", "stock_analyzer.notify.render_pullback_email") in got
    assert ("<module>", "stock_analyzer.notify.ping") in got


def test_relative_import_inside_stock_analyzer_resolves():
    calls = dsa.module_calls(_tree('''
        from .portfolio import alerts
        from . import act_today_view as atv
        def f():
            alerts(x)
            atv.act_today_view(y)
    '''), "stock_analyzer/headless_alert_engine.py")
    got = {c.callee for c in calls}
    assert {"stock_analyzer.portfolio.alerts", "stock_analyzer.act_today_view.act_today_view"} <= got


# ── decision values (§5.1 rule 3, B4 (i)-(v)) ─────────────────────────────────────────────────

SRC = frozenset({"stock_analyzer.act_today_view.act_today_view"})
CACHES = frozenset({"_n_danger_cache", "_reduce_calls"})


def _dv(src):
    return dsa.decision_value_reads(_tree(src), sources=SRC, caches=CACHES)


def test_dv_i_name_bound_from_source_call_counts_where_loaded():
    reads = _dv('''
        from stock_analyzer.act_today_view import act_today_view
        if page == "🏠 Home":
            _act_view = act_today_view(b)
            with _c1:
                st.write(len(_act_view["active"]))
    ''')
    assert "stock_analyzer.act_today_view.act_today_view" in reads["page:🏠 Home/with:_c1"]


def test_dv_ii_iterate_subscript_get_propagate():
    reads = _dv('''
        from stock_analyzer.act_today_view import act_today_view
        if page == "🏠 Home":
            _act_view = act_today_view(b)
            _rows = _act_view.get("active")
            for it in _rows:
                with _c2:
                    st.write(it["ticker"])
    ''')
    assert "stock_analyzer.act_today_view.act_today_view" in reads["page:🏠 Home/with:_c2"]


def test_dv_iii_parameter_inherits_when_every_call_passes_a_dv():
    reads = _dv('''
        from stock_analyzer.act_today_view import act_today_view
        def _render_act_card(item):
            with _card:
                st.write(item["ticker"])
        def _render_other(item):
            with _oth:
                st.write(item)
        if page == "🏠 Home":
            _act_view = act_today_view(b)
            for it in _act_view["active"]:
                _render_act_card(it)
                _render_other(it)
            _render_other({"ticker": "X"})
    ''')
    assert "stock_analyzer.act_today_view.act_today_view" in reads["page:🏠 Home/with:_card"]
    # _render_other has a call that passes no decision value -> its param is not one
    assert "stock_analyzer.act_today_view.act_today_view" not in reads.get("page:🏠 Home/with:_oth", set())


def test_dv_iii_applies_to_defs_nested_in_a_page_branch():
    """The spec's own example: `_render_act_card(item)` is defined INSIDE 🏠 Home's branch."""
    reads = _dv('''
        from stock_analyzer.act_today_view import act_today_view
        if page == "🏠 Home":
            _act_view = act_today_view(b)
            with _db_col_left:
                def _render_act_card(item):
                    with _c:
                        st.write(item["ticker"])
                def _render_other(item):
                    with _o:
                        st.write(item)
                for it in _act_view["active"]:
                    _render_act_card(it)
                    _render_other(it)
                _render_other("x")
    ''')
    assert "stock_analyzer.act_today_view.act_today_view" in \
        reads["page:🏠 Home/with:_db_col_left/def:_render_act_card/with:_c"]
    assert "stock_analyzer.act_today_view.act_today_view" not in \
        reads.get("page:🏠 Home/with:_db_col_left/def:_render_other/with:_o", set())


def test_dv_ii_passthrough_builtins_enumerate_sorted_but_not_zip():
    reads = _dv('''
        from stock_analyzer.act_today_view import act_today_view
        if page == "🏠 Home":
            _act_view = act_today_view(b)
            with _db_col_left:
                def _render_act_card(item):
                    with _c:
                        st.write(item["ticker"])
                def _render_defensive_card(item, idx):
                    _render_act_card(item)
                for _ci, _item in enumerate(_act_view["active"]):
                    _render_defensive_card(_item, _ci)
                for x in zip(_act_view, other):
                    with _z:
                        st.write(x)
                for y in sorted(_act_view["active"]):
                    with _s:
                        st.write(y)
                _lst = list(_act_view["active"])
                _rev = reversed(_lst)
                for r in _rev:
                    with _r:
                        st.write(r)
    ''')
    src = "stock_analyzer.act_today_view.act_today_view"
    base = "page:🏠 Home/with:_db_col_left"
    assert src in reads[base + "/def:_render_act_card/with:_c"]
    assert src in reads[base + "/with:_s"]
    assert src in reads[base + "/with:_r"]
    assert src not in reads.get(base + "/with:_z", set())


def test_dv_iv_closure_load_counts():
    reads = _dv('''
        from stock_analyzer.act_today_view import act_today_view
        if page == "🏠 Home":
            _act_view = act_today_view(b)
            def _inner():
                st.write(_act_view)
            _inner()
    ''')
    assert "stock_analyzer.act_today_view.act_today_view" in reads["page:🏠 Home/def:_inner"]


def test_dv_v_cache_reads_through_session_state_and_get_or_offline():
    reads = _dv('''
        from stock_analyzer.util import get_or_offline as _get_or_offline
        if page == "🏠 Home":
            a = st.session_state["_n_danger_cache"]
        elif page == "📈 Analysis":
            b = st.session_state.get("_reduce_calls")
        elif page == "🥧 Portfolio Overview":
            c = _get_or_offline(st.session_state, "_reduce_calls")
        elif page == "🔗 Risk Analysis":
            d = st.session_state.get("_not_a_cache")
    ''')
    assert "cache:_n_danger_cache" in reads["page:🏠 Home"]
    assert "cache:_reduce_calls" in reads["page:📈 Analysis"]
    assert "cache:_reduce_calls" in reads["page:🥧 Portfolio Overview"]
    assert not reads.get("page:🔗 Risk Analysis")


def test_dv_binding_in_another_function_does_not_leak():
    reads = _dv('''
        from stock_analyzer.act_today_view import act_today_view
        def _a():
            _act_view = act_today_view(b)
            return _act_view
        def _b():
            st.write(_act_view)
        if page == "🏠 Home":
            _a()
        elif page == "📈 Analysis":
            _b()
    ''')
    assert "stock_analyzer.act_today_view.act_today_view" not in reads.get("page:📈 Analysis", set())


# ── L2 inside stock_analyzer / cron (F4, F5, G1, G6) ──────────────────────────────────────────


def _ml2(src, **kw):
    return dsa.module_l2_hits(_tree(src), "stock_analyzer/mod.py", **kw)


def test_module_l2_keys_by_function_qualname_with_count():
    hits = _ml2('''
        def line(t):
            return f"Consider trimming {t} and rotating"
        def line2(t):
            a = f"Consider trimming {t} and rotating"
            b = f"Consider trimming {t} and rotating"
            return a + b
    ''')
    assert hits[("stock_analyzer/mod.py", "line", "a1", "Consider trimming {} and rotating")] == 1
    assert hits[("stock_analyzer/mod.py", "line2", "a1", "Consider trimming {} and rotating")] == 2


def test_module_l2_owner_body_exempt_others_count():
    src = '''
        def owner_fn(t):
            return f"Consider trimming {t}"
        def voice_fn(t):
            return f"Consider trimming {t}"
    '''
    hits = _ml2(src, exempt_funcs=frozenset({"stock_analyzer.mod.owner_fn"}))
    assert {k[1] for k in hits} == {"voice_fn"}


def test_module_l2_prompt_constant_exempt_narrowly():
    src = '''
        _SYSTEM_PROMPT = ("Never say Consider trimming here. "
                          "Also: sell 5 shares is banned.")
        _OTHER_PROMPT = "Consider trimming {t}"
        _BUILT = "Consider selling " + "now"
        _WRAPPED = textwrap.dedent("Consider trimming in a call arg")
        FALLBACK = "Consider trimming it"
    '''
    pc = frozenset({"stock_analyzer.mod._SYSTEM_PROMPT", "stock_analyzer.mod._BUILT",
                    "stock_analyzer.mod._WRAPPED"})
    hits = _ml2(src, prompt_constants=pc)
    segs = {k[3] for k in hits}
    # (ii) registered plain / implicit-concatenation and + chain: exempt
    assert not any("Never say" in s or "sell 5 shares" in s or "Consider selling" in s for s in segs)
    # (iii) an unregistered *_PROMPT constant counts
    assert "Consider trimming {}" in segs
    # (iv) G6: a call argument inside a registered assignment still counts
    assert "Consider trimming in a call arg" in segs
    # (i) an ordinary module literal counts
    assert "Consider trimming it" in segs


def test_cron_l2_skips_logger_and_print_arguments():
    hits = dsa.module_l2_hits(_tree('''
        def run():
            _log.info("sell 5 shares logged")
            log.warning(f"sell {n} shares")
            logger.debug("Trim to 15% weight")
            logging.info("enter now")
            print("buy it today")
            body = "Sell 5 shares now."
    '''), "cron_runner.py", skip_logger_calls=True)
    assert {k[3] for k in hits} == {"Sell 5 shares now."}


# ── candidates for D0 / L3 (G1, G7) ───────────────────────────────────────────────────────────


def test_prompt_candidates_match_prompt_or_system_names_incl_annotated():
    names = dsa.prompt_candidates(_tree('''
        _SYSTEM_PROMPT = "a"
        _BULL_SYSTEM: str = "b"
        SYSTEM_TRUST_LABEL = "c"
        USER_PROMPT_TMPL = "d"
        OTHER = "e"
        def f():
            _LOCAL_PROMPT = "x"
    '''))
    assert names == ["SYSTEM_TRUST_LABEL", "USER_PROMPT_TMPL", "_BULL_SYSTEM", "_SYSTEM_PROMPT"]


def test_getattr_on_registered_modules_listed():
    found = dsa.getattr_on_modules(_tree('''
        from stock_analyzer import macro_playbook as mp
        if page == "🏠 Home":
            fn = getattr(mp, "build_" + kind)
            g = getattr(obj, "x")
    '''), frozenset({"stock_analyzer.macro_playbook"}))
    assert [(f.anchor, f.module) for f in found] == [("page:🏠 Home", "stock_analyzer.macro_playbook")]


def test_with_names_by_page_lists_tab_variables():
    names = dsa.with_names_by_page(_tree('''
        if page == "🎯 My Edge":
            _me_tab_a, _me_tab_e = st.tabs(["a", "e"])
            with _me_tab_a:
                pass
            with _me_tab_e:
                with _col:
                    pass
    '''))
    assert names["🎯 My Edge"] == ["_col", "_me_tab_a", "_me_tab_e"]


# ── baseline I/O (F7) ─────────────────────────────────────────────────────────────────────────


def test_baseline_round_trip_keeps_unicode_and_lf(tmp_path):
    p = tmp_path / "b.tsv"
    lines = [
        dsa.BaselineLine("L2", "app.py|page:🥧 Portfolio Overview/with:_pa_tab_tax|h6|almost always worth the wait.", 1, "TaxWaitBesideSell"),
        dsa.BaselineLine("L1", "ec.pre|app.py|page:📅 Economic Calendar/with:_play_tab|stock_analyzer.macro_playbook.build_event_playbooks", 1, "A,B"),
        dsa.BaselineLine("L2", "stock_analyzer/x.py|f|s2|Trim to ≈{}% weight.", 2, "noise"),
    ]
    dsa.write_baseline(p, lines)
    raw = p.read_bytes()
    assert b"\r\n" not in raw
    assert raw.decode("utf-8").splitlines()[0] == "leg\tkey\tcount\trows"
    assert dsa.read_baseline(p) == sorted(lines)


def test_baseline_key_joins_with_pipe():
    assert dsa.l2_key_str(("app.py", "page:🏠 Home", "h1", "Hold your {} shares.")) == \
        "app.py|page:🏠 Home|h1|Hold your {} shares."


def test_shared_tree_is_not_mutated():
    t = _tree('''
        def _r():
            st.write("Sell 5 shares now.")
        if page == "🏠 Home":
            _r()
    ''')
    before = ast.dump(t, include_attributes=True)
    dsa.app_literals(t); dsa.app_calls(t); dsa.decision_value_reads(t, sources=SRC, caches=CACHES)
    _l2_tree = dsa.app_l2_hits(t, page_class=PAGE_CLASS, h_subanchors=H_SUB, scanned_prefixes=SCANNED)
    assert ast.dump(t, include_attributes=True) == before
    assert not any(hasattr(n, "parent") for n in ast.walk(t))


# ══════════════════════════════════════════════════════════════════════════════════════════════
# Part 2 (D2): the ratchet. Planted tests of the pure checks first, then the registry and the
# baseline against the real tree (one computation, tests/_decision_surface_ast.ratchet, F7).
# ══════════════════════════════════════════════════════════════════════════════════════════════

from dataclasses import dataclass as _dc  # noqa: E402
from pathlib import Path  # noqa: E402

from stock_analyzer import decision_surfaces as ds  # noqa: E402
from stock_analyzer import decision_surface_anchors as dsa_anchors  # noqa: E402

_ROOT = Path(__file__).resolve().parents[1]
_BASELINE = _ROOT / "scripts" / "decision_surface_baseline.tsv"


@_dc(frozen=True)
class _Surf:
    id: str
    status: str
    sources: frozenset
    file: str = "app.py"


def _site(anchor, producer, ln, file="app.py"):
    return dsa.Site(file, anchor, producer, ln)


_ROLES = {"m.owner_fn": ds.OWNER, "m.voice_fn": ds.VOICE, "m.relay_fn": ds.RELAY}
_SURFS = {
    "x.relay": _Surf("x.relay", ds.COMPLIES, frozenset({"m.owner_fn", "m.relay_fn"})),
    "x.voice": _Surf("x.voice", ds.RE_DECIDES, frozenset({"m.owner_fn"})),
}


def test_f1_complies_and_voice_share_an_anchor_path():
    sites = [_site("page:🏠 Home", "m.relay_fn", 10), _site("page:🏠 Home", "m.voice_fn", 20)]
    own = {("app.py", "page:🏠 Home", "m.relay_fn", "*"): "x.relay",
           ("app.py", "page:🏠 Home", "m.voice_fn", "*"): "x.voice"}
    owned, errs = dsa.check_ownership(sites, own, _ROLES, _SURFS)
    assert errs == []
    assert owned == {sites[0]: "x.relay", sites[1]: "x.voice"}


def test_f1c_voice_site_owned_by_a_complies_surface_fails():
    sites = [_site("page:🏠 Home", "m.voice_fn", 20)]
    own = {("app.py", "page:🏠 Home", "m.voice_fn", "*"): "x.relay"}
    _owned, errs = dsa.check_ownership(sites, own, _ROLES, _SURFS)
    assert any(e.startswith("(c)") for e in errs)


def test_f1a_unowned_site_prints_the_line_to_add():
    sites = [_site("page:🏠 Home/with:_t", "m.owner_fn", 5)]
    _owned, errs = dsa.check_ownership(sites, {}, _ROLES, _SURFS)
    assert len(errs) == 1 and errs[0].startswith("(a)")
    assert "('app.py', 'page:🏠 Home/with:_t', 'm.owner_fn', '*')" in errs[0]


def test_f1a_unowned_group_of_two_hints_the_star_key_first():
    # no key of the group exists yet: every site's hint is the '*' key, whatever the group's size
    sites = [_site("page:🏠 Home/with:_t", "m.owner_fn", 5), _site("page:🏠 Home/with:_t", "m.owner_fn", 9)]
    _owned, errs = dsa.check_ownership(sites, {}, _ROLES, _SURFS)
    assert len(errs) == 2
    assert all("('app.py', 'page:🏠 Home/with:_t', 'm.owner_fn', '*')" in e for e in errs)


def test_f1a_half_split_group_hints_the_missing_index_key():
    # the group is already split (index 1 exists): the unowned second site is told its index key
    sites = [_site("page:🏠 Home", "m.owner_fn", 5), _site("page:🏠 Home", "m.owner_fn", 9)]
    own = {("app.py", "page:🏠 Home", "m.owner_fn", "1"): "x.relay"}
    _owned, errs = dsa.check_ownership(sites, own, _ROLES, _SURFS)
    assert len(errs) == 1 and "('app.py', 'page:🏠 Home', 'm.owner_fn', '2')" in errs[0]


def test_f1a_owner_must_list_a_non_voice_producer_in_sources():
    sites = [_site("page:🏠 Home", "m.relay_fn", 5)]
    own = {("app.py", "page:🏠 Home", "m.relay_fn", "*"): "x.voice"}
    _owned, errs = dsa.check_ownership(sites, own, _ROLES, _SURFS)
    assert any(e.startswith("(a)") and "sources" in e for e in errs)


def test_f1a_star_and_index_at_one_path_is_ambiguous():
    sites = [_site("page:🏠 Home", "m.owner_fn", 5), _site("page:🏠 Home", "m.owner_fn", 9)]
    own = {("app.py", "page:🏠 Home", "m.owner_fn", "*"): "x.relay",
           ("app.py", "page:🏠 Home", "m.owner_fn", "2"): "x.voice"}
    _owned, errs = dsa.check_ownership(sites, own, _ROLES, _SURFS)
    assert any("ambiguous" in e for e in errs)


def test_f1a_index_keys_split_two_calls_between_two_owners():
    sites = [_site("page:🏠 Home", "m.owner_fn", 9), _site("page:🏠 Home", "m.owner_fn", 5)]
    own = {("app.py", "page:🏠 Home", "m.owner_fn", "1"): "x.relay",
           ("app.py", "page:🏠 Home", "m.owner_fn", "2"): "x.voice"}
    owned, errs = dsa.check_ownership(sites, own, _ROLES, _SURFS)
    assert errs == []
    assert owned[sites[1]] == "x.relay" and owned[sites[0]] == "x.voice"   # source order, not list order


def test_f1a_stale_ownership_entry_fails():
    own = {("app.py", "page:🏠 Home", "m.owner_fn", "*"): "x.relay"}
    _owned, errs = dsa.check_ownership([], own, _ROLES, _SURFS)
    assert len(errs) == 1 and "stale" in errs[0]


def test_compare_baseline_reports_add_delete_and_count():
    exp = Counter({("L2", "k1"): 1, ("L2", "k2"): 2, ("L1", "k3"): 1})
    have = [dsa.BaselineLine("L2", "k2", 1, "R"), dsa.BaselineLine("L1", "k3", 1, "R"),
            dsa.BaselineLine("L3", "gone", 1, "R")]
    errs = dsa.compare_baseline(exp, have)
    assert any(e.startswith("add:") and "L2\tk1\t1" in e for e in errs)
    assert any(e.startswith("delete:") and "L3\tgone" in e for e in errs)
    assert any("k2" in e and "count" in e for e in errs)
    assert not any("k3" in e for e in errs)


def test_compare_baseline_requires_exact_counts_both_ways():
    exp = Counter({("L2", "k"): 1})
    errs = dsa.compare_baseline(exp, [dsa.BaselineLine("L2", "k", 3, "R")])
    assert len(errs) == 1 and "count" in errs[0]   # a shrink is recorded, never left slack


def test_baseline_rows_rule_e():
    ok = [dsa.BaselineLine("L2", "a", 1, "noise"), dsa.BaselineLine("L1", "b", 1, "RowOne,RowTwo")]
    assert dsa.check_baseline_rows(ok) == []
    bad = [dsa.BaselineLine("L1", "c", 1, "noise"), dsa.BaselineLine("L2", "d", 1, ""),
           dsa.BaselineLine("L3", "e", 1, "?Suggested")]
    assert len(dsa.check_baseline_rows(bad)) == 3


def test_relay_token_only_on_owner_or_relay_text():
    lines = [dsa.BaselineLine("L2", "stock_analyzer/act_today_view.py|f|w2|Sell today.", 1, "relay"),
             dsa.BaselineLine("L2", "stock_analyzer/earnings_advisor.py|f|s1|Trim {}.", 1, "relay"),
             dsa.BaselineLine("L1", "x|app.py|a|p", 1, "relay")]
    errs = dsa.check_relay_lines(lines, ds, dsa_anchors)
    assert len(errs) == 1 and "earnings_advisor" in errs[0]   # a VOICE module; L1 is (e)'s case
    assert any("L2 lines only" in e for e in dsa.check_baseline_rows(lines))


_ACT_CARD = "app.py|page:🏠 Home/with:_db_col_left/def:_render_act_card|s1|sell ALL"


def _relay_errs(key, rows):
    return dsa.check_relay_lines([dsa.BaselineLine("L2", key, 1, rows)], ds, dsa_anchors)


def test_relay_on_app_line_needs_every_deepest_surface_ok_a():
    # hm.thesis_pressure (RE-DECIDES) is the deepest owner of this anchor; Home-wide OWNER surfaces
    # (hm.act, hm.snapshot at `page:🏠 Home`) must not lend it a plain `relay`.
    key = "app.py|page:🏠 Home/with:_alert_ph_thesis|h1|Hold your {} shares."
    assert len(_relay_errs(key, "relay")) == 1


def test_relay_sid_names_the_deepest_ok_surface_b():
    # the act card anchor has hm.act (OWNER), hm.debate (RE-DECIDES), hm.redeploy (LEAK) at one depth
    assert len(_relay_errs(_ACT_CARD, "relay")) == 1
    assert _relay_errs(_ACT_CARD, "relay:hm.act") == []
    errs = _relay_errs(_ACT_CARD, "relay:hm.debate")
    assert len(errs) == 1 and "hm.debate" in errs[0]
    assert len(_relay_errs(_ACT_CARD, "relay:hm.nosuch")) == 1


def test_relay_sid_on_a_module_line_fails_c():
    key = "stock_analyzer/act_today_view.py|f|w2|Sell today."
    assert _relay_errs(key, "relay") == []
    assert len(_relay_errs(key, "relay:hm.act")) == 1


def test_baseline_rows_accepts_relay_sid_on_l2_only_d():
    ok = [dsa.BaselineLine("L2", "a", 1, "relay:hm.act")]
    assert dsa.check_baseline_rows(ok) == []
    assert len(dsa.check_baseline_rows([dsa.BaselineLine("L1", "b", 1, "relay:hm.act")])) == 1
    for bad in ("relay:HM.act", "relay:hm", "relay:hm.act,RowOne", "relay:"):
        assert len(dsa.check_baseline_rows([dsa.BaselineLine("L2", "c", 1, bad)])) == 1, bad


def test_deepest_surfaces_skips_no_call_and_dead_and_keeps_the_longest_path():
    got = dsa.deepest_surfaces("page:🏠 Home/with:_db_col_left/def:_render_act_card/with:_x", ds, dsa_anchors)
    assert got == {"hm.act", "hm.debate", "hm.redeploy"}
    assert dsa.deepest_surfaces("page:🏠 Home/with:_nowhere", ds, dsa_anchors) >= {"hm.act"}
    assert dsa.deepest_surfaces("page:💤 No Such Page", ds, dsa_anchors) == set()


def test_baseline_rows_rejects_duplicate_keys():
    dup = [dsa.BaselineLine("L2", "a", 1, "R"), dsa.BaselineLine("L2", "a", 1, "R")]
    assert any("duplicate" in e for e in dsa.check_baseline_rows(dup))


def test_llm_callee_matches_complete_and_call_llm_only():
    assert dsa.is_llm_callee("stock_analyzer.llm.complete")
    assert dsa.is_llm_callee("stock_analyzer.ai_provider.call_llm")
    assert not dsa.is_llm_callee("stock_analyzer.ai_provider.default_eligible_selection")
    assert not dsa.is_llm_callee("stock_analyzer.other.complete")


def test_prompt_text_of_constant_and_function():
    t = _tree('''
        _SYS = ("You are X. "
                "Do not recommend selling.")
        def _system_prompt(n):
            return f"It does NOT recommend trades for {n}."
    ''')
    assert "Do not recommend selling." in dsa.prompt_text_in(t, "_SYS")
    assert "It does NOT recommend trades for" in dsa.prompt_text_in(t, "_system_prompt")
    assert dsa.prompt_text_in(t, "_MISSING") is None


def test_def_quals_mirror_the_walk_qualnames():
    t = _tree('''
        def a():
            def b():
                pass
        class C:
            def m(self):
                pass
        if x:
            def d():
                pass
    ''')
    assert dsa.def_quals(t) >= {"a", "a.b", "C", "C.m", "d"}


def test_app_prompt_text_matches_the_anchor_exactly():
    t = _tree('''
        if page == "🏠 Home":
            st.write("page-level text")
            with _x:
                st.write("GUARD only under a with")
    ''')
    text = dsa.app_prompt_text(t, "page:🏠 Home")
    assert "page-level text" in text
    assert "GUARD only under a with" not in text   # a literal under `with _x:` has another anchor
    assert "GUARD only under a with" in dsa.app_prompt_text(t, "page:🏠 Home/with:_x")
    assert dsa.app_prompt_text(t, "page:🏠 Nowhere") == ""


def test_direct_sdk_calls_lists_the_three_sdk_shapes():
    t = _tree('''
        def f(client, genai, llm):
            client.chat.completions.create(model="m")
            client.messages.create(model="m")
            m = genai.GenerativeModel("x")
            llm.complete("p")
            client.messages.count_tokens()
    ''')
    got = dsa.direct_sdk_calls(t)
    assert [txt for _ln, txt in got] == ["client.chat.completions.create", "client.messages.create",
                                         "genai.GenerativeModel"]
    assert [ln for ln, _t in got] == sorted(ln for ln, _t in got)


def test_def_span_finds_a_nested_def_by_statement_walk():
    t = _tree('''
        if page == "a":
            def _call(x):
                return x
        y = 1
    ''')
    span = dsa.def_span(t, "_call")
    assert span is not None and span[0] < span[1]
    assert dsa.def_span(t, "_missing") is None


def _page_surf(sid, page_class):
    return ds.Surface(sid, "app.py", frozenset(), frozenset(), ds.RE_DECIDES, "P3", page_class, ("R",))


class _FakeReg:
    """The real registry with its SURFACES swapped, so check_registry's other checks stay quiet."""

    def __init__(self, surfaces):
        self._real = ds
        self.SURFACES = tuple(surfaces)

    def __getattr__(self, name):
        return getattr(self._real, name)


class _FakeAnchors:
    def __init__(self, anchors):
        self.ANCHORS = anchors
        self.OWNERSHIP = {}


def _class_errs(page_class, paths):
    reg = _FakeReg([_page_surf("zz.one", page_class)])
    errs = dsa.check_registry(reg, _FakeAnchors({"zz.one": tuple(paths)}))
    return [e for e in errs if "page_class" in e]


def test_declared_page_class_must_match_the_anchors_f6():
    # a plain D page declared H, and an H_SUBANCHORS tab declared D
    assert len(_class_errs(ds.PAGE_H, ["page:🏠 Home"])) == 1
    errs = _class_errs(ds.PAGE_D, ["page:🔗 Risk Analysis/with:_ra_tab_rules"])
    assert len(errs) == 1 and "page_class D but its anchors read H" in errs[0] and "zz.one" in errs[0]
    # right declarations pass; the strongest class of several paths wins; def-only paths are skipped
    assert _class_errs(ds.PAGE_D, ["page:🏠 Home"]) == []
    assert _class_errs(ds.PAGE_H, ["page:🔗 Risk Analysis/with:_ra_tab_rules"]) == []
    assert _class_errs(ds.PAGE_D, ["page:🔗 Risk Analysis/with:_ra_tab_rules", "page:🏠 Home"]) == []
    assert _class_errs(ds.PAGE_F, ["page:📅 Economic Calendar"]) == []
    assert _class_errs(ds.PAGE_E, ["def:_helper"]) == []


# ── the real tree ─────────────────────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def ratchet():
    from tests._ast_cache import shared_tree
    return dsa.ratchet(lambda rel: shared_tree(_ROOT / rel), ds, dsa_anchors, dsa.sa_files(_ROOT))


def _fail(errs, title):
    if errs:
        pytest.fail(title + "\n" + "\n".join(errs), pytrace=False)


def test_registry_is_well_formed():
    errs = dsa.check_registry(ds, dsa_anchors)
    _fail(errs, "decision_surfaces.py / decision_surface_anchors.py:")


def test_module_roles_cover_every_gated_stock_analyzer_module():
    import sys
    sys.path.insert(0, str(_ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    gated = {f"stock_analyzer.{Path(f).stem}" for f in p._GATE_FILES
             if f.startswith("stock_analyzer/") and f.endswith(".py")}
    missing = sorted(gated - set(ds.MODULE_ROLES))
    assert not missing, f"add to MODULE_ROLES: {missing}"
    absent = sorted(m for m in ds.MODULE_ROLES
                    if not (_ROOT / "stock_analyzer" / (m.split(".", 1)[1] + ".py")).is_file())
    assert not absent, f"MODULE_ROLES names no file: {absent}"


def test_page_classes_mirror_stale_withhold():
    from stock_analyzer import stale_withhold as sw
    assert ds.DECISION_PAGE_CODES == frozenset(sw.DECISION_SURFACES)
    assert ds.FIGURE_PAGE_CODES == frozenset(sw._FIGURE_SURFACES)


def test_page_codes_cover_the_app(ratchet):
    errs = [f"PAGE_CODES[{lab!r}] should be {code!r}"
            for lab, code in sorted(ratchet.app_page_codes.items()) if ds.PAGE_CODES.get(lab) != code]
    _fail(errs, "page codes:")
    pages = ratchet.app_pages
    errs = [f"page {lab!r} has no PAGE_CODES entry" for lab in sorted(pages - set(ds.PAGE_CODES))]
    errs += [f"PAGE_CODES names no page: {lab!r}" for lab in sorted(set(ds.PAGE_CODES) - pages)]
    _fail(errs, "page labels:")


def test_l1_ownership_a_and_c(ratchet):
    _fail(ratchet.ownership_errors, "L1 ownership (a)/(c) (decision_surface_anchors.OWNERSHIP):")


def test_l1_owner_surfaces_read_a_source_b(ratchet):
    _fail(ratchet.read_errors, "L1 (b): a surface that must read its source does not:")


def test_l1_anchors_resolve_f(ratchet):
    _fail(ratchet.anchor_errors, "L1 (f) anchor moved: update decision_surface_anchors.py:")


def test_registered_producers_exist_and_dead_ones_have_no_caller(ratchet):
    _fail(ratchet.producer_errors, "PRODUCERS:")


def test_l3_llm_callers_are_registered_and_guarded(ratchet):
    _fail(ratchet.llm_errors, "L3 (decision_surfaces.LLM_CALLERS):")


def test_baseline_matches_the_tree_d(ratchet):
    have = dsa.read_baseline(_BASELINE)
    errs = dsa.compare_baseline(ratchet.expected, have)
    _fail(errs, "scripts/decision_surface_baseline.tsv is shrink-only; regenerate with "
                "`python scripts/decision_surface_scan.py --write-baseline` and give new lines rows:")


def test_baseline_lines_name_rows_e():
    _fail(dsa.check_baseline_rows(dsa.read_baseline(_BASELINE)), "baseline rows (e):")


def test_relay_lines_are_owner_or_relay_text():
    _fail(dsa.check_relay_lines(dsa.read_baseline(_BASELINE), ds, dsa_anchors), "baseline relay lines:")


def test_baseline_file_is_sorted_lf_utf8():
    raw = _BASELINE.read_bytes()
    assert b"\r\n" not in raw
    lines = raw.decode("utf-8").splitlines()
    assert lines[0] == "leg\tkey\tcount\trows"
    assert lines[1:] == sorted(lines[1:])


def test_only_the_registry_module_is_role_registry():
    got = {m for m, r in ds.MODULE_ROLES.items() if r == ds.REGISTRY}
    assert got == {"stock_analyzer.decision_surfaces"}, (
        f"REGISTRY silences L2 for a whole module: only the registry itself may hold it, found {sorted(got)}")


def test_direct_llm_sdk_calls_only_in_the_known_places_f5b():
    from tests._ast_cache import shared_tree
    bad: list[str] = []
    app = shared_tree(_ROOT / "app.py")
    span = dsa.def_span(app, "_call_ai_brief")
    assert span is not None, "app.py has no def _call_ai_brief (the one allowed direct SDK site)"
    for ln, txt in dsa.direct_sdk_calls(app):
        if not span[0] <= ln <= span[1]:
            bad.append(f"app.py:{ln} {txt}")
    for f in ["cron_runner.py"] + dsa.sa_files(_ROOT):
        if f in ("stock_analyzer/llm.py", "stock_analyzer/ai_provider.py"):
            continue
        tree = ast.parse((_ROOT / f).read_text(encoding="utf-8"))
        bad += [f"{f}:{ln} {txt}" for ln, txt in dsa.direct_sdk_calls(tree)]
    _fail(bad, "a direct LLM SDK call outside llm.py / ai_provider.py / _call_ai_brief is invisible to L3: "
               "route it through llm.complete or ai_provider.call_llm, or register it.")

"""Batch 1b C3d-1: the pure leg of 🔔 Catalyst Watch's relayed call.

`buy_call_relay.calendar_row` (an undecided row inside the earnings hold states the hold), the
"catalyst" relay surface in `act_sell_mention`, and the time-context matrix through
`catalyst_watch.build_catalyst_watch`. The page wiring is C3d-2 / C3d-3 and is not tested here.
"""
import ast
import inspect
from datetime import date

import pytest

from stock_analyzer import act_sell_mention as asm
from stock_analyzer import buy_call_relay as bcr
from stock_analyzer import catalyst_watch, entry_eligibility, market_time

HOLD_CELL = "🟠 Not an entry today"


def _view(badge, title="T", tone="green", body=None):
    return {"badge": badge, "title": title, "tone": tone, "body": body}


def _relayed(row, held=False):
    return {"row": row, "bundle": None, "decision": None, "held": held}


NOT_ANALYSED = _relayed(bcr.row_call(None))
AGE = _relayed(bcr.age_row("AAA", {"fetched_at": "2020-01-01T00:00:00+00:00"},
                           market_time.now_et()))
CRASH = _relayed(bcr.crash_row())
UNDECIDED = {"not analysed": NOT_ANALYSED, "age_row": AGE, "crash_row": CRASH}
DECIDED = {
    "Buy today": bcr.row_call(_view("Buy today", "Buy today", "green")),
    "Not an entry today": bcr.row_call(_view("Not an entry today", "Not an entry today", "amber")),
    "Not a buy": bcr.row_call(_view("Not a buy", "Not a buy", "grey")),
}


def _hold_why(d):
    return ("No buy until the report is out (earnings today)" if d == 0
            else f"No buy until the report is out (earnings in {d}d)")


# ═══════════════════════════ calendar_row ═══════════════════════════════════════════════
@pytest.mark.parametrize("name", list(DECIDED))
def test_a_decided_row_is_unchanged_at_report_day(name):
    row = DECIDED[name]
    out = bcr.calendar_row(_relayed(row), 0)
    assert out == {**row, "source": "relay"}


def test_a_held_row_is_unchanged_at_report_day():
    out = bcr.calendar_row(_relayed(bcr.row_call(None), held=True), 0)
    assert out == {**bcr.row_call(None), "source": "relay"}


def test_a_held_row_is_unchanged_even_with_a_decided_call():
    row = bcr.row_call(_view("Add today", "Add today", "green"))
    assert bcr.calendar_row(_relayed(row, held=True), 1) == {**row, "source": "relay"}


@pytest.mark.parametrize("which", list(UNDECIDED))
@pytest.mark.parametrize("d", [0, 1, 7])
def test_an_undecided_row_in_the_hold_reads_the_hold(which, d):
    out = bcr.calendar_row(UNDECIDED[which], d)
    assert out == {"call": "Not an entry today", "why": _hold_why(d), "tone": "amber",
                   "cell": HOLD_CELL, "source": "earnings_hold"}
    assert bcr.CALENDAR_HOLD_CALL == "Not an entry today"


@pytest.mark.parametrize("which", list(UNDECIDED))
@pytest.mark.parametrize("d", [8, -1, None, "3", True, 3.0])
def test_outside_the_hold_or_unreadable_days_the_relayed_no_decision_row_stands(which, d):
    relayed = UNDECIDED[which]
    out = bcr.calendar_row(relayed, d)
    assert out == {**relayed["row"], "source": "relay"}
    assert not bcr.call_decided(out)


@pytest.mark.parametrize("d", [None, "3", True, 3.0, -1])
def test_a_decided_row_ignores_unreadable_days(d):
    row = DECIDED["Buy today"]
    assert bcr.calendar_row(_relayed(row), d) == {**row, "source": "relay"}


def test_the_hold_why_is_exactly_the_earnings_line_hold_wording():
    r = entry_eligibility.check_earnings({"earnings_days": 3, "bundle": None})
    assert bcr.calendar_row(NOT_ANALYSED, 3)["why"] == f"No buy until the report is out ({r['reason']})"
    # earnings_line's hold text for the same days is the very same string.
    bundle = {"earnings": "2026-12-29"}
    line = bcr.earnings_line(bundle, date(2026, 12, 26), decision=None, held=None)
    assert line == {"text": bcr.calendar_row(NOT_ANALYSED, 3)["why"], "tone": "amber"}


def test_parity_sweep_hold_iff_check_earnings_holds():
    for d in range(-2, 16):
        r = entry_eligibility.check_earnings({"earnings_days": d, "bundle": None})
        held = isinstance(r, dict) and r.get("kind") == "hold" and r.get("check") == "earnings"
        out = bcr.calendar_row(NOT_ANALYSED, d)
        assert (out["source"] == "earnings_hold") is held, d


def test_a_ten_day_radar_window_holds_only_inside_the_imminent_edge():
    today = date(2026, 12, 21)
    rows = [{"ticker": f"T{i}", "date": f"2026-12-{21 + i}", "when": ""} for i in range(0, 11)]
    got = catalyst_watch.build_catalyst_watch(
        {r["ticker"] for r in rows}, set(), set(), {}, rows, {}, set(), today, window_days=10)
    assert [r["days"] for r in got] == list(range(0, 11))
    imminent = entry_eligibility.EARNINGS_IMMINENT_DAYS
    for r in got:
        out = bcr.calendar_row(NOT_ANALYSED, r["days"])
        assert (out["source"] == "earnings_hold") is (r["days"] <= imminent)


def test_the_hold_edge_follows_the_constant_check_earnings_reads(monkeypatch):
    monkeypatch.setattr(entry_eligibility, "EARNINGS_IMMINENT_DAYS", 10)
    for d in (8, 9, 10):
        assert bcr.calendar_row(NOT_ANALYSED, d)["source"] == "earnings_hold"
    assert bcr.calendar_row(NOT_ANALYSED, 11)["source"] == "relay"


def test_calendar_row_names_no_window_constant_and_no_literal_seven_and_calls_check_earnings():
    fn = next(n for n in ast.parse(inspect.getsource(bcr)).body
              if isinstance(n, ast.FunctionDef) and n.name == "calendar_row")
    names = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
    names |= {n.attr for n in ast.walk(fn) if isinstance(n, ast.Attribute)}
    assert "CATALYST_WATCH_WINDOW_DAYS" not in names and "EARNINGS_IMMINENT_DAYS" not in names
    ints = [n.value for n in ast.walk(fn) if isinstance(n, ast.Constant)
            and isinstance(n.value, int) and not isinstance(n.value, bool)]
    assert 7 not in ints
    assert any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
               and n.func.attr == "check_earnings"
               and isinstance(n.func.value, ast.Name) and n.func.value.id == "entry_eligibility"
               for n in ast.walk(fn))


@pytest.mark.parametrize("relayed", [None, [], {}, {"row": None}, {"row": "x"}, 5,
                                     {"row": {"call": 5}, "held": "yes"}])
@pytest.mark.parametrize("d", [0, 5, None, "x", object()])
def test_calendar_row_never_raises(relayed, d):
    out = bcr.calendar_row(relayed, d)
    assert set(out) == {"call", "why", "tone", "cell", "source"}


def test_a_malformed_relayed_value_is_the_not_analysed_row():
    assert bcr.calendar_row(None, 0) == {**bcr.row_call(None), "source": "relay"}
    assert bcr.calendar_row({"row": "x"}, 0) == {**bcr.row_call(None), "source": "relay"}


def test_no_text_carries_a_dollar_sign_or_bold_markers():
    outs = [bcr.calendar_row(r, d) for r in UNDECIDED.values() for d in (0, 1, 7, 8, None)]
    outs += [bcr.calendar_row(_relayed(r), 0) for r in DECIDED.values()]
    for o in outs:
        for k in ("call", "why", "cell"):
            assert "$" not in o[k] and "**" not in o[k], (k, o[k])


# ─── time context: days come from build_catalyst_watch's own date math ───────────────────────
def _days(today, report):
    rows = [{"ticker": "AAA", "date": report, "when": ""}]
    got = catalyst_watch.build_catalyst_watch(
        {"AAA"}, set(), set(), {}, rows, {}, set(), today, window_days=14)
    return got[0]["days"] if got else None


@pytest.mark.parametrize("today, report, days, holds", [
    (date(2026, 12, 26), "2026-12-28", 2, True),     # Saturday visit, Monday report
    (date(2026, 12, 25), "2026-12-28", 3, True),     # holiday Friday visit
    (date(2027, 3, 14), "2027-03-21", 7, True),      # Sunday DST change day, week later
    (date(2027, 3, 14), "2027-03-22", 8, False),     # one day beyond the hold
    (date(2026, 11, 1), "2026-11-08", 7, True),      # Sunday fall-back day
])
def test_time_context_days_and_hold(today, report, days, holds):
    assert _days(today, report) == days
    out = bcr.calendar_row(NOT_ANALYSED, days)
    assert (out["source"] == "earnings_hold") is holds
    if holds:
        assert out["why"] == _hold_why(days)


# ═══════════════════════════ the "catalyst" relay surface ════════════════════════════════
@pytest.mark.parametrize("verdict", ["buy", "hold", "sell", "withheld"])
def test_catalyst_surface_states_the_relay_sell_line(verdict):
    n = asm.analysis_plan_note("AAA", verdict, {"AAA"}, held=True, surface="catalyst")
    assert n["line"] == asm.RELAY_SELL_LINE.format(t="AAA")
    assert (n["act_sell"], n["show_add"]) == (True, False)


def test_catalyst_surface_covered_has_no_line():
    assert asm.analysis_plan_note("AAA", "buy", {"AAA"}, held=True, covered=True,
                                  surface="catalyst")["line"] is None


def test_catalyst_surface_not_held_or_not_sold_equals_the_default_surface():
    for sells, held in ((frozenset(), True), ({"AAA"}, False)):
        assert asm.analysis_plan_note("AAA", "buy", sells, held=held, surface="catalyst") == \
            asm.analysis_plan_note("AAA", "buy", sells, held=held)


def test_relay_surfaces_are_scanner_and_catalyst():
    assert asm.RELAY_SURFACES == frozenset({"scanner", "catalyst"})


def test_the_module_docstring_names_all_three_surfaces():
    doc = bcr.__doc__
    assert "Market Scanner" in doc and "since C3c" in doc
    assert "Catalyst Watch" in doc and "since C3d" in doc


# ═══════════════════════ C3d-2 / C3d-3: the 🔔 Catalyst Watch page (app.py AST) ═══════════════════
# No test imports app.py: the page is read as source, like the Scanner's pins in
# test_scanner_relay_c3c.py.
import json  # noqa: E402
import importlib.util  # noqa: E402
from pathlib import Path  # noqa: E402

from stock_analyzer import coord_freshness as cf  # noqa: E402
from stock_analyzer import stale_withhold as sw  # noqa: E402
from tests._ast_cache import shared_tree, source_segment  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
_APP_PATH = ROOT / "app.py"
_APP = _APP_PATH.read_text(encoding="utf-8")
_TREE = shared_tree(_APP_PATH)


def _page_if():
    hits = [n for n in ast.walk(_TREE) if isinstance(n, ast.If)
            and ast.unparse(n.test) == "page == '🔔 Catalyst Watch'"]
    assert len(hits) == 1
    return hits[0]


def _page_block():
    # the page's own body only: an `elif` chain hangs every later page off `orelse`
    return ast.Module(body=_page_if().body, type_ignores=[])


def _page_src():
    return "\n".join(source_segment(_APP, s) for s in _page_if().body)


def _fn_src(name):
    hits = [n for n in ast.walk(_TREE) if isinstance(n, ast.FunctionDef) and n.name == name]
    assert len(hits) == 1, name
    return source_segment(_APP, hits[0])


def _calls(root, name, base=None):
    out = []
    for n in ast.walk(root):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if base is None and isinstance(f, ast.Name) and f.id == name:
            out.append(n)
        elif (base is not None and isinstance(f, ast.Attribute) and f.attr == name
              and isinstance(f.value, ast.Name) and f.value.id == base):
            out.append(n)
    return out


def _kw(call):
    return {k.arg: ast.unparse(k.value) for k in call.keywords}


def _tab_withs(tab):
    return sorted((w for w in ast.walk(_page_block()) if isinstance(w, ast.With)
                   and ast.unparse(w.items[0].context_expr) == tab),
                  key=lambda w: w.lineno)


def _parents(root):
    par = {}
    for n in ast.walk(root):
        for c in ast.iter_child_nodes(n):
            par[c] = n
    return par


def test_the_page_relays_once_at_page_level_between_the_data_and_the_rows():
    page = _page_block()
    relays = _calls(page, "_relay_buy_views")
    assert len(relays) == 1
    assert _kw(relays[0])["surface"] == "'catalyst'"
    assert len(_calls(_TREE, "_relay_buy_views")) == 2     # the Scanner's and this page's
    par = _parents(page)
    cur, tab_withs = relays[0], []
    while cur in par:
        cur = par[cur]
        if (isinstance(cur, ast.With)
                and ast.unparse(cur.items[0].context_expr) in ("_cw_tab_radar", "_cw_tab_entry")):
            tab_withs.append(cur)
    assert not tab_withs, "the relay must sit outside both tab containers"
    radar, entry = _tab_withs("_cw_tab_radar"), _tab_withs("_cw_tab_entry")
    assert len(radar) == 2 and len(entry) == 2        # each tab is entered twice
    assert relays[0].lineno > radar[0].end_lineno and relays[0].lineno > entry[0].end_lineno
    assert relays[0].lineno < radar[1].lineno and relays[0].lineno < entry[1].lineno
    assert relays[0].lineno < min(c.lineno for c in _calls(page, "calendar_row", "buy_call_relay"))


def test_the_relay_covers_every_radar_and_candidate_name_once():
    src = _page_src()
    assert "for r in _cw_rows" in src and "for c in _cw_candidates" in src
    assert "dict.fromkeys(" in src
    assert "_cw_candidates = []" in src
    # the candidate list is initialised before the watchlist `if` that may leave it unbuilt
    assert src.index("_cw_candidates = []") < src.index("_build_candidates(")


def test_two_calendar_rows_and_the_candidate_one_reads_the_radar_days():
    calls = _calls(_page_block(), "calendar_row", "buy_call_relay")
    assert len(calls) == 2
    args = sorted(ast.unparse(c.args[1]) for c in calls)
    assert args == ["_cw_radar_days.get(_cw_k)", "_r['days']"]


def test_two_earnings_lines_each_with_the_decision_and_the_held_flag():
    calls = _calls(_page_block(), "earnings_line", "buy_call_relay")
    assert len(calls) == 2
    for c in calls:
        kws = _kw(c)
        assert kws["decision"] == "_cw_rel['decision']" and kws["held"] == "_cw_rel['held']"


def test_the_score_and_composite_show_only_beside_a_call_the_row_states():
    src = _page_src()
    assert '_cw_own = _cw_er["source"] == "relay" and buy_call_relay.call_decided(_cw_er)' in src
    assert 'f"Score {_cand[\'score\']:.0f} · " if _cw_own else ""' in src
    assert "if _cw_own:\n                        _info_parts.append(f\"Composite" in src
    # the Radar's earnings line is gated on the same condition
    assert ('if _cw_er["source"] == "relay" and buy_call_relay.call_decided(_cw_er)' in src)
    # the composite text can no longer appear in a header unconditionally
    assert src.count("composite_score_text(") == 1


def test_every_html_interpolation_on_the_page_goes_through_an_escaper():
    marks = [c for c in ast.walk(_page_block()) if isinstance(c, ast.Call)
             and ast.unparse(c.func) == "st.markdown"
             and any(k.arg == "unsafe_allow_html" for k in c.keywords)]
    assert len(marks) == 2          # the Radar card, and the earnings line under it
    for call in marks:
        js = [n for n in ast.walk(call.args[0]) if isinstance(n, ast.JoinedStr)]
        assert js
        for j in js:
            for fv in [v for v in j.values if isinstance(v, ast.FormattedValue)]:
                assert (isinstance(fv.value, ast.Call) and isinstance(fv.value.func, ast.Name)
                        and fv.value.func.id in ("_safe_html", "_safe_text")), ast.unparse(fv)
    card = ast.unparse(marks[0])
    for needle in ("_r['ticker']", "_r['sector']", "_hot", "_r['date']", "_when", "_bg", "_fg",
                   "_lbl", "_cw_er['cell']", "_cw_er['why']", "_cw_tone_hex"):
        assert needle in card, needle
    assert "**" not in card            # a literal **bold** prints its asterisks inside raw HTML


@pytest.mark.parametrize("phrase", [
    "Awareness only", "Pure awareness", "Decide for yourself", "does not recommend",
    "never a Buy recommendation", "proximity gates", "lookahead_days=30", "within 30 days",
    "Research on Analysis page", "Awareness only:",
])
def test_the_page_carries_none_of_the_deleted_voices(phrase):
    assert phrase.lower() not in _page_src().lower()


def test_the_banner_still_comes_before_the_tabs():
    page = _page_block()
    banners = _calls(page, "_render_portfolio_stale_banner")
    assert [_kw(c) for c in banners] == [{"key_suffix": "'cw'"}]
    tabs = [c for c in ast.walk(page) if isinstance(c, ast.Call) and ast.unparse(c.func) == "st.tabs"]
    assert len(tabs) == 1 and banners[0].lineno < tabs[0].lineno


def test_the_window_literals_are_constants_and_imported():
    src = _page_src()
    assert "lookahead_days=CATALYST_ENTRY_WINDOW_DAYS" in src
    assert src.count("{CATALYST_ENTRY_WINDOW_DAYS}") >= 2
    assert "CATALYST_WATCH_WINDOW_DAYS" in src
    imp = [n for n in ast.walk(_TREE) if isinstance(n, ast.ImportFrom)
           and n.module == "stock_analyzer.constants"]
    names = {a.name for n in imp for a in n.names}
    assert {"EARNINGS_URGENCY_SOON_DAYS", "CATALYST_ENTRY_WINDOW_DAYS"} <= names


def test_the_radar_and_entry_captions_state_the_age_limit_and_the_hold():
    src = _page_src()
    assert "RELAY_BUNDLE_MAX_AGE_SEC // 60" in src
    assert "not bought until the report is out" in src
    assert "No decision on" in src and "verdict withheld, so no composite ranks them" in src
    assert "▶ Analyze {_cand['ticker']}" in src
    # the verbatim offline-sentinel copy the baseline still holds
    assert '_cw_composites        = st.session_state.get("_grow_composites") or {}' in src


def test_the_page_names_no_new_comparison_against_a_policy_constant():
    names = {n.id for n in ast.walk(_page_block()) if isinstance(n, ast.Name)}
    compares = [c for c in ast.walk(_page_block()) if isinstance(c, ast.Compare)]
    for c in compares:
        used = {n.id for n in ast.walk(c) if isinstance(n, ast.Name)}
        assert not (used & {"CATALYST_WATCH_WINDOW_DAYS", "CATALYST_ENTRY_WINDOW_DAYS",
                            "EARNINGS_IMMINENT_DAYS", "EARNINGS_URGENCY_SOON_DAYS",
                            "COMPOSITE_BUY", "EARNINGS_MIN_BEAT_RATE_ENTRY"}), ast.unparse(c)
    assert "CATALYST_WATCH_WINDOW_DAYS" in names


# ── coordination ─────────────────────────────────────────────────────────────────────────────
def test_the_cw_surface_keys_are_pinned_exactly():
    assert cf.SURFACE_KEYS["cw"] == ("_grow_composites", "_port_risk_cache",
                                     "_new_position_budget_cache", "_home_synth_cache",
                                     "_group_cap_cache")
    assert "_reduce_calls" not in cf.SURFACE_KEYS["cw"]
    for k in cf.SURFACE_KEYS["cw"]:
        assert k in cf.PORTFOLIO_DEPENDENT_KEYS, k
    # the "sc" six minus `_reduce_calls`
    assert set(cf.SURFACE_KEYS["cw"]) == set(cf.SURFACE_KEYS["sc"]) - {"_reduce_calls"}


def test_cw_is_a_decision_surface_not_a_figure_surface():
    assert "cw" in sw.DECISION_SURFACES and "cw" not in sw._FIGURE_SURFACES


def test_the_relay_surface_name_the_page_passes_is_in_the_relay_set():
    assert "catalyst" in asm.RELAY_SURFACES


# ── antipattern gate and baseline ────────────────────────────────────────────────────────────
def _antipattern_module():
    spec = importlib.util.spec_from_file_location(
        "_check_antipatterns_c3d", ROOT / "scripts" / "check_antipatterns.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_NEW_PHRASES = ("not a buy signal", "decide for yourself", "recommend initiating",
                "does not recommend buying")


def test_the_four_catalyst_hedge_phrases_are_listed_and_survive_nowhere():
    mod = _antipattern_module()
    for p in _NEW_PHRASES:
        assert p in mod._DISCLAIMER_PHRASES, p
    assert "pure awareness" not in mod._DISCLAIMER_PHRASES      # it sits at other sites too
    pkg = "\n".join(p.read_text(encoding="utf-8").lower()
                    for p in (ROOT / "stock_analyzer").rglob("*.py"))
    for p in _NEW_PHRASES:
        assert p not in _APP.lower(), p
        assert p not in pkg, p


def test_the_six_catalyst_baseline_keys_are_gone():
    inst = json.loads((ROOT / "scripts" / "antipattern_baseline.json")
                      .read_text(encoding="utf-8"))["instances"]
    gone = ("never a Buy recommendation. Research any name o",
            "still awareness only, never a buy recommendation). - **",
            "currently leading. Awareness only",
            "Entry Candidates is still **awareness only**",
            "**Awareness only:** the app does not recommend initiating")
    for k in inst:
        for g in gone:
            assert g not in k, g
        assert not ("UNSAFE_HTML_DYNAMIC" in k and "border:1px solid #334155" in k
                    and "{_r['ticker']}</b>" in k and "display:flex" in k)


# ── User Guide ───────────────────────────────────────────────────────────────────────────────
def test_the_user_guide_states_the_call_and_drops_the_awareness_passages():
    assert "🔔 Catalyst Watch — earnings dates and the app's call" in _APP
    assert "forward earnings awareness" not in _APP
    assert "awareness, not a buy signal" not in _APP
    assert "**awareness, not a buy signal**" not in _APP
    assert "Entry Candidates is still **awareness only**" not in _APP
    assert "🟠 Not an entry today" in _APP
    # the {RELAY_MIN} number is filled in by the one replace idiom, never left literal
    seg = _APP[_APP.index("Each name states **the app's call**"):]
    seg = seg[:seg.index("st.markdown(")]
    assert '.replace("{RELAY_MIN}", str(RELAY_BUNDLE_MAX_AGE_SEC // 60))' in seg


# ═══════════════════════════ C3d-3: 📋 Positions reads the shared constants ════════════════════
def test_positions_has_no_day_count_literals_and_no_verify_before_acting():
    src = _fn_src("_render_holdings_earnings")
    for gone in ("<= 7]", "days <= 7", "days <= 14", "<= 7:", "<= 14:", "verify before acting",
                 "Within 7 days", "within 7 days", "≤7 days", "8–14 days", ">14 days",
                 "Imminent (≤7d)", "investor-relations"):
        assert gone not in src, gone


def test_positions_reads_imminent_from_the_state_not_a_day_count():
    src = _fn_src("_render_holdings_earnings")
    assert '_in_imminent = [r for r in _earn_rows if r["State"] == "imminent"]' in src
    assert 'f"Within {EARNINGS_IMMINENT_DAYS} days"' in src
    assert 'def _earn_color(state):' in src
    assert '{"imminent": "#ff4444", "soon": "#ffbb33"}.get(state, "#00C851")' in src
    assert '_earn_color(_r["State"])' in src
    assert 'f"🔴 Imminent (≤{EARNINGS_IMMINENT_DAYS}d)"' in src
    assert "{EARNINGS_IMMINENT_DAYS + 1}–{EARNINGS_URGENCY_SOON_DAYS} days" in src
    assert ">{EARNINGS_URGENCY_SOON_DAYS} days" in src


def test_the_old_seven_day_count_equals_the_imminent_state_for_days_0_to_20():
    from stock_analyzer import constants as C
    from stock_analyzer import earnings_date
    today = date(2026, 12, 21)
    for d in range(0, 21):
        resolved = {"state": earnings_date.STATE_DATE, "date": date.fromordinal(today.toordinal() + d).isoformat(),
                    "disagree": None}
        disp = earnings_date.display(resolved, today)
        assert disp["days"] == d
        assert (disp["urgency"] == "imminent") is (0 <= d <= C.EARNINGS_IMMINENT_DAYS), d
        want = ("imminent" if d <= C.EARNINGS_IMMINENT_DAYS
                else "soon" if d <= C.EARNINGS_URGENCY_SOON_DAYS else "ahead")
        assert disp["urgency"] == want, d


def test_positions_caption_keeps_both_pinned_halves_and_states_the_playbook():
    src = _fn_src("_render_holdings_earnings")
    assert "Dates from Yahoo Finance, checked against the Financial Modeling Prep calendar; " in src
    assert "a date on file that has passed with no confirmed next date shows as Unconfirmed. " in src
    assert "The 📋 Pre-Earnings Playbook below states the decision for each holding with a report coming up." in src
    assert "positions within" not in src and "Confirm with the company" not in src


def test_the_unconfirmed_warning_tail_is_the_grow_today_add_hold():
    src = _fn_src("_render_holdings_earnings")
    assert "It could report any day; 🏠 Grow Today makes no add to it while the date is unconfirmed." in src
    assert src.count("_verified_act_today_read()") == 1

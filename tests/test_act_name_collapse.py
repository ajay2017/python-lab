"""R4 C3 (docs/plans/r4-sell-cards.md, row #7 ActCountTwoCardsOneSale): a covered risk-off
trim folds into the same-name sale on 🏠 Act Today, at the VIEW level only.

Before: `risk_off_pool.settle_brief` only appended a note to the risk-off card, and
`act_today_view` counted both cards, so one name showed two Act Today cards for one sale
(12-04: SNOW) and every count (dock, sidebar, Summary) was one too high.

Pins: the collapse table (covered / partial / unknown / zero / equal / exit / no other card /
tie), the cover map unchanged by it, the Brief never touched, offline stays None, the rider
text rules, and the app.py wiring.
"""
import ast
import copy
import sys
from pathlib import Path

import pytest

from stock_analyzer import act_name_collapse as anc
from stock_analyzer import act_sell_cover as asc
from stock_analyzer import decision_bucket as dbk
from stock_analyzer.act_today_view import act_today_view
from tests._ast_cache import shared_tree, source_segment

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
MARGIN = 2.0


def _ro(ticker="SNOW", shares=1):
    return {"kind": "risk_off_derisk", "ticker": ticker, "trim_shares": shares,
            "directive": "De-risk", "why": "market in risk-off"}


def _act(kind, ticker="SNOW", **kw):
    return {"kind": kind, "ticker": ticker, "directive": "x", "why": "w", **kw}


def _rev(atype="TRIM_TO_TARGET", ticker="SNOW", shares=1, **action):
    return {"icon": "🔍", "ticker": ticker, "headline": "h", "why": "w",
            "action": {"type": atype, "trim_shares": shares, **action}}


def _det_trim(ticker="SNOW", shares=1):
    return _act("deterioration_trim", ticker, trim_shares=shares)


def _ids(items):
    return [(i.get("kind"), i.get("ticker")) for i in items]


# -- the collapse table ----------------------------------------------------------------

def test_replay_12_04_snow_risk_off_plus_weak_large_review_is_one_card_plus_two_names():
    brief = {"act_today": [_act("stop_breach", "AAA"), _ro("SNOW", 1), _act("stop_breach", "BBB")],
             "review_list": [_rev("TRIM_TO_TARGET", "SNOW", 1, reason_key="weak_large")]}
    v = act_today_view(brief, False, None, {}, MARGIN)
    assert v["n_active"] == 3
    assert v["state"] == "act"
    kinds = [i.get("kind") for i in v["active"]]
    assert "risk_off_derisk" not in kinds
    host = next(i for i in v["active"] if i.get("_source") == "review")
    assert host["ticker"] == "SNOW"
    assert anc.RIDER_KEY in host and "SNOW" in host[anc.RIDER_KEY]
    assert len(v["collapsed"]) == 1 and v["collapsed"][0]["kind"] == "risk_off_derisk"
    # nothing else carries a rider
    assert [i for i in v["active"] if anc.RIDER_KEY in i] == [host]


def test_partial_keeps_both_cards():
    out = anc.collapse([_ro("SNOW", 2), _rev("TRIM_TO_TARGET", "SNOW", 1)])
    assert len(out["active"]) == 2 and out["collapsed"] == []
    assert not any(anc.RIDER_KEY in i for i in out["active"])


def test_unknown_unsized_sell_keeps_both_cards():
    out = anc.collapse([_ro("SNOW", 1), _act("sell_signal", "SNOW")])
    assert len(out["active"]) == 2 and out["collapsed"] == []


def test_a_zero_need_card_has_no_zero_share_rider_any_more():
    # Batch 1d: `exit_advisor.split_subshare` takes a 0-share risk-off card out of the Brief
    # and says so, so the "sizes less than one share" rider is gone. A hand-built 0-need card
    # still folds into a same-name sale (act_sell_cover reads need 0 as covered), with the
    # plain sale wording.
    out = anc.collapse([_ro("SNOW", 0), _rev("TRIM_TO_TARGET", "SNOW", 1)])
    assert _ids(out["active"]) == [(None, "SNOW")]
    assert len(out["collapsed"]) == 1
    assert "sizes less than one share" not in out["active"][0][anc.RIDER_KEY]
    assert "sells at least as much" in out["active"][0][anc.RIDER_KEY]


def test_zero_need_beside_an_exit_uses_the_exit_wording():
    out = anc.collapse([_ro("SNOW", 0), _act("stop_breach", "SNOW")])
    assert "sells the whole position" in out["active"][0][anc.RIDER_KEY]


def test_share_covered_card_with_a_positive_need_keeps_the_sells_at_least_wording():
    out = anc.collapse([_ro("SNOW", 2), _rev("TRIM_TO_TARGET", "SNOW", 2)])
    assert "sells at least as much" in out["active"][0][anc.RIDER_KEY]


def test_zero_need_with_unsized_sale_collapses_too():
    out = anc.collapse([_ro("SNOW", 0), _act("sell_signal", "SNOW")])
    assert _ids(out["active"]) == [("sell_signal", "SNOW")]


def test_equal_deterioration_trim_collapses():
    out = anc.collapse([_ro("SNOW", 3), _det_trim("SNOW", 3)])
    assert _ids(out["active"]) == [("deterioration_trim", "SNOW")]
    assert anc.RIDER_KEY in out["active"][0]


def test_smaller_deterioration_trim_keeps_both():
    out = anc.collapse([_ro("SNOW", 4), _det_trim("SNOW", 3)])
    assert len(out["active"]) == 2


def test_exit_collapses_with_the_exit_wording():
    out = anc.collapse([_ro("SNOW", 9), _act("stop_breach", "SNOW")])
    assert _ids(out["active"]) == [("stop_breach", "SNOW")]
    rider = out["active"][0][anc.RIDER_KEY]
    assert "sells the whole position" in rider
    assert "sells at least as much" not in rider


def test_non_exit_host_uses_the_at_least_as_much_wording():
    out = anc.collapse([_ro("SNOW", 1), _rev("TRIM_TO_TARGET", "SNOW", 2)])
    rider = out["active"][0][anc.RIDER_KEY]
    assert "sells at least as much" in rider
    assert "whole position" not in rider


def test_no_other_card_on_the_name_keeps_the_risk_off_card():
    out = anc.collapse([_ro("SNOW", 1), _act("stop_breach", "OTHR")])
    assert len(out["active"]) == 2 and out["collapsed"] == []


def test_risk_off_alone_is_kept():
    out = anc.collapse([_ro("SNOW", 1)])
    assert _ids(out["active"]) == [("risk_off_derisk", "SNOW")]


def test_two_risk_off_cards_never_cover_each_other():
    out = anc.collapse([_ro("SNOW", 0), _ro("SNOW", 0)])
    assert len(out["active"]) == 2 and out["collapsed"] == []


def test_ticker_match_is_case_insensitive():
    out = anc.collapse([_ro("snow", 1), _rev("TRIM_TO_TARGET", "SNOW", 1)])
    assert _ids(out["active"]) == [(None, "SNOW")]


def test_tie_rider_goes_to_the_first_candidate():
    a = _rev("TRIM_TO_TARGET", "SNOW", 2)
    b = _det_trim("SNOW", 2)
    out = anc.collapse([_ro("SNOW", 1), a, b])
    assert anc.RIDER_KEY in out["active"][0] and anc.RIDER_KEY not in out["active"][1]
    out2 = anc.collapse([_ro("SNOW", 1), b, a])
    assert anc.RIDER_KEY in out2["active"][0] and anc.RIDER_KEY not in out2["active"][1]


def test_tie_larger_cover_wins_when_they_differ():
    small = _rev("TRIM_TO_TARGET", "SNOW", 2)
    big = _det_trim("SNOW", 5)
    out = anc.collapse([_ro("SNOW", 1), small, big])
    assert anc.RIDER_KEY not in out["active"][0] and anc.RIDER_KEY in out["active"][1]


def test_exit_beats_a_larger_share_count_as_the_host():
    big = _det_trim("SNOW", 50)
    ex = _act("stop_breach", "SNOW")
    out = anc.collapse([_ro("SNOW", 1), big, ex])
    assert anc.RIDER_KEY not in out["active"][0] and anc.RIDER_KEY in out["active"][1]


def test_known_shares_beat_unknown_as_the_host():
    unk = _act("sell_signal", "SNOW")
    known = _rev("TRIM_TO_TARGET", "SNOW", 3)
    out = anc.collapse([_ro("SNOW", 0), unk, known])
    assert anc.RIDER_KEY not in out["active"][0] and anc.RIDER_KEY in out["active"][1]


def test_macro_review_trim_subject_is_its_trim_ticker():
    macro = {"icon": "📅", "ticker": None, "headline": "CPI",
             "action": {"type": "PROTECTIVE_TRIM", "trim_ticker": "SNOW", "trim_shares": 2}}
    out = anc.collapse([_ro("SNOW", 1), macro])
    assert len(out["active"]) == 1 and anc.RIDER_KEY in out["active"][0]


def test_order_of_remaining_items_is_kept():
    items = [_act("stop_breach", "AAA"), _ro("SNOW", 1), _act("stop_breach", "BBB"),
             _rev("TRIM_TO_TARGET", "SNOW", 1)]
    out = anc.collapse(items)
    assert _ids(out["active"]) == [("stop_breach", "AAA"), ("stop_breach", "BBB"), (None, "SNOW")]


def test_other_names_risk_off_cards_are_untouched():
    items = [_ro("AAA", 1), _ro("SNOW", 1), _rev("TRIM_TO_TARGET", "SNOW", 1)]
    out = anc.collapse(items)
    assert _ids(out["active"]) == [("risk_off_derisk", "AAA"), (None, "SNOW")]


def test_never_mutates_the_inputs():
    items = [_ro("SNOW", 1), _rev("TRIM_TO_TARGET", "SNOW", 1)]
    before = copy.deepcopy(items)
    out = anc.collapse(items)
    assert items == before
    assert out["active"][0] is not items[1]            # the host is a copy


@pytest.mark.parametrize("bad", [None, "x", 3, {}, ()])
def test_non_list_input_is_returned_unchanged(bad):
    out = anc.collapse(bad)
    assert out["active"] is bad and out["collapsed"] == []


def test_non_dict_items_pass_through():
    items = [None, "x", _ro("SNOW", 1), 7, _rev("TRIM_TO_TARGET", "SNOW", 1)]
    out = anc.collapse(items)
    assert out["active"][:2] == [None, "x"] and out["active"][2] == 7
    assert len(out["active"]) == 4 and len(out["collapsed"]) == 1


def test_risk_off_without_a_ticker_is_kept():
    out = anc.collapse([{"kind": "risk_off_derisk", "trim_shares": 0}, _act("stop_breach", "SNOW")])
    assert len(out["active"]) == 2


# -- rider text -------------------------------------------------------------------------

@pytest.mark.parametrize("need", [0, 1])
@pytest.mark.parametrize("host", [_rev("TRIM_TO_TARGET", "SNOW", 2), _act("stop_breach", "SNOW")])
def test_rider_text_has_no_dollar_bold_or_digit(host, need):
    out = anc.collapse([_ro("SNOW", need), host])
    rider = next(i[anc.RIDER_KEY] for i in out["active"] if anc.RIDER_KEY in i)
    assert "$" not in rider and "**" not in rider
    assert not any(ch.isdigit() for ch in rider)
    assert "one sale, not two" in rider


def test_exact_rider_strings():
    a = anc.collapse([_ro("SNOW", 1), _rev("TRIM_TO_TARGET", "SNOW", 2)])["active"][0][anc.RIDER_KEY]
    assert a == ("🛡️ Today's risk-off de-risk also names SNOW; this sale sells at least as much, "
                 "so it is one sale, not two.")
    b = anc.collapse([_ro("SNOW", 1), _act("stop_breach", "SNOW")])["active"][0][anc.RIDER_KEY]
    assert b == ("🛡️ Today's risk-off de-risk also names SNOW; this exit sells the whole "
                 "position, so it is one sale, not two.")


# -- the view -----------------------------------------------------------------------------

def _brief():
    return {"act_today": [_act("stop_breach", "AAA"), _ro("SNOW", 1)],
            "review_list": [_rev("TRIM_TO_TARGET", "SNOW", 2, reason_key="weak_large")]}


def test_cover_map_is_the_same_with_and_without_the_collapse():
    v = act_today_view(_brief(), False, None, {}, MARGIN)
    raw_active = v["active"] + v["collapsed"]
    raw_view = {**v, "active": raw_active}
    assert asc.view_sell_cover(v) == asc.view_sell_cover(raw_view)


def test_brief_act_today_is_untouched_by_the_view():
    brief = _brief()
    before = copy.deepcopy(brief)
    v = act_today_view(brief, False, None, {}, MARGIN)
    assert brief == before
    assert any(i.get("kind") == "risk_off_derisk" for i in brief["act_today"])
    assert v["n_active"] == 2


def test_offline_n_active_stays_none():
    v = act_today_view(None, False, None, {}, MARGIN)
    assert v["state"] == "offline" and v["n_active"] is None
    v2 = act_today_view(_brief(), True, None, {}, MARGIN)
    assert v2["n_active"] is None and v2["active"] == []


def test_partial_view_keeps_the_count():
    brief = {"act_today": [_ro("SNOW", 5)],
             "review_list": [_rev("TRIM_TO_TARGET", "SNOW", 1)]}
    v = act_today_view(brief, False, None, {}, MARGIN)
    assert v["n_active"] == 2 and v["collapsed"] == []


def test_normal_path_returns_an_empty_collapsed_list():
    v = act_today_view({"act_today": [_act("stop_breach", "AAA")], "review_list": []},
                       False, None, {}, MARGIN)
    assert v["collapsed"] == [] and v["n_active"] == 1


# -- module purity + gate + wiring -----------------------------------------------------

def test_module_is_pure_and_a_gate_file():
    src = (ROOT / "stock_analyzer" / "act_name_collapse.py").read_text(encoding="utf-8")
    roots = set()
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.Import):
            roots.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            roots.add((n.module or "").split(".")[0])
    assert not roots & {"streamlit", "requests", "yfinance", "supabase", "pandas"}
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    try:
        import pre_tool_checks as p
    finally:
        sys.path.pop(0)
    assert "stock_analyzer/act_name_collapse.py" in p._GATE_FILES


def _func(tree, name):
    return next(n for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == name)


def test_act_today_view_calls_collapse_before_n_active():
    tree = shared_tree(ROOT / "stock_analyzer" / "act_today_view.py")
    fn = _func(tree, "act_today_view")
    calls = [n for n in ast.walk(fn)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr == "collapse"]
    assigns = [n for n in ast.walk(fn)
               if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "n_active" for t in n.targets)]
    macro = [n for n in ast.walk(fn)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
             and n.func.id == "refresh_macro_card"]
    assert len(calls) == 1 and len(assigns) == 1 and macro
    assert calls[0].lineno < assigns[0].lineno
    assert calls[0].lineno > max(m.lineno for m in macro)


@pytest.mark.parametrize("renderer", ["_render_act_card", "_render_review_card"])
def test_both_card_renderers_read_the_rider_key(renderer):
    tree = shared_tree(ROOT / "app.py")
    fn = _func(tree, renderer)
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    seg = source_segment(src, fn)
    assert "act_name_collapse.RIDER_KEY" in seg
    assert "_safe_html(" in seg.split("act_name_collapse.RIDER_KEY", 1)[1][:600]


# -- consumers ---------------------------------------------------------------------------

def test_snapshot_row_carries_the_rider_on_the_host_only():
    from stock_analyzer import snapshot_context as sc
    v = act_today_view(_brief(), False, None, {}, MARGIN)
    fmt = lambda a: ("#fff", "TRIM", "trim SNOW")   # noqa: E731
    rows = sc.brief_calls_view(v, _brief(), fmt)["rows"]
    act = [r for r in rows if r["section"] == "act"]
    assert len(act) == 2                                  # AAA + the SNOW host: no second SNOW row
    snow = next(r for r in act if r["subject"] == "SNOW")
    assert "one sale, not two" in snow["why"]
    assert all("one sale, not two" not in r["why"] for r in act if r["subject"] != "SNOW")


def test_summary_row_reads_the_rider_key():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    assert "_sm_ro_rider = _it.get(act_name_collapse.RIDER_KEY)" in src


# -- the news note a folded risk-off card carried ---------------------------------------

NOTE = ("⚠ Also flagged on recent negative headlines (\"SNOW cuts $5 guide <b>x</b> **y**\")"
        " — already factored into this reduce; it isn't a separate 'hold'.")


def _ro_news(ticker="SNOW", shares=1, note=NOTE):
    return {**_ro(ticker, shares), "why": "market in risk-off  " + note,
            dbk.NEWS_FOLD_NOTE_KEY: note}


def test_news_note_moves_onto_the_host_raw():
    out = anc.collapse([_ro_news(), _rev("TRIM_TO_TARGET", "SNOW", 1)])
    host = out["active"][0]
    assert host[anc.RISK_OFF_NEWS_KEY] == NOTE          # stored raw; escaped at each sink
    assert "$5" in host[anc.RISK_OFF_NEWS_KEY] and "<b>" in host[anc.RISK_OFF_NEWS_KEY]
    assert NOTE not in host[anc.RIDER_KEY]
    assert "$" not in host[anc.RIDER_KEY]                # the rider text rules still hold


def test_news_note_not_duplicated_when_the_host_has_its_own_fold_note():
    host = {**_rev("TRIM_TO_TARGET", "SNOW", 1), dbk.NEWS_FOLD_NOTE_KEY: "other note"}
    out = anc.collapse([_ro_news(), host])
    assert anc.RISK_OFF_NEWS_KEY not in out["active"][0]
    assert anc.RIDER_KEY in out["active"][0]


def test_news_note_not_duplicated_when_the_host_why_already_has_the_text():
    host = {**_rev("TRIM_TO_TARGET", "SNOW", 1), "why": "w  " + NOTE}
    out = anc.collapse([_ro_news(), host])
    assert anc.RISK_OFF_NEWS_KEY not in out["active"][0]


def test_no_news_note_key_without_a_note_and_never_on_a_kept_card():
    out = anc.collapse([_ro(), _rev("TRIM_TO_TARGET", "SNOW", 1)])
    assert anc.RISK_OFF_NEWS_KEY not in out["active"][0]
    kept = anc.collapse([_ro_news(shares=5), _rev("TRIM_TO_TARGET", "SNOW", 1)])   # partial
    assert all(anc.RISK_OFF_NEWS_KEY not in i for i in kept["active"])


def test_reviewer_repro_critical_news_plus_risk_off_plus_review_trim():
    """act = [critical_news SNOW, risk_off SNOW 1], review = [TRIM_TO_TARGET SNOW 1]: the
    host in view["active"] carries the news note (it used to survive only on the dropped card)."""
    crit = {"kind": "critical_news", "ticker": "SNOW", "action": "Watch - Critical News",
            "directive": "Hold for now", "why": "2 headlines", "news_headline": "SNOW cuts guide",
            "news_compound": -0.6}
    brief = {"act_today": [crit, _ro("SNOW", 1)],
             "review_list": [_rev("TRIM_TO_TARGET", "SNOW", 1, reason_key="weak_large")]}
    v = act_today_view(brief, False, None, {}, MARGIN)
    assert v["n_active"] == 1
    host = v["active"][0]
    assert host["_source"] == "review" and anc.RIDER_KEY in host
    assert "recent negative headlines" in host[anc.RISK_OFF_NEWS_KEY]
    assert "recent negative headlines" in v["collapsed"][0][dbk.NEWS_FOLD_NOTE_KEY]


def test_decision_bucket_fold_sets_the_structured_key():
    crit = {"kind": "critical_news", "ticker": "SNOW", "action": "Watch - Critical News",
            "directive": "Hold for now", "why": "w"}
    out = dbk.split_defensive([crit, _ro("SNOW", 1)], [])["act"]
    ro = next(i for i in out if i.get("kind") == "risk_off_derisk")
    assert ro[dbk.NEWS_FOLD_NOTE_KEY].startswith("⚠ Also flagged on recent negative headlines")
    assert ro[dbk.NEWS_FOLD_NOTE_KEY] in ro["why"]


def test_daily_briefing_fold_news_sets_the_structured_key(monkeypatch):
    from tests.test_held_news_coordination import _build, _news_watch
    brief = _build(monkeypatch, [], [_news_watch("AAA")])
    card = next(i for i in brief["act_today"] if i.get("ticker") == "AAA"
                and i.get("kind") == "risk_off_derisk")
    note = card[dbk.NEWS_FOLD_NOTE_KEY]
    assert "AAA recalls product" in note and note in card["why"]
    other = next(i for i in brief["act_today"] if i.get("ticker") == "BBB"
                 and i.get("kind") == "risk_off_derisk")
    assert dbk.NEWS_FOLD_NOTE_KEY not in other


def test_news_note_key_name_is_one_constant_never_retyped():
    # Each key is spelled once, at its definition (decision_bucket / act_name_collapse);
    # every other site reads the constant.
    _defs = {'NEWS_FOLD_NOTE_KEY = "news_fold_note"', 'RISK_OFF_NEWS_KEY = "risk_off_news_note"'}
    for rel in ("stock_analyzer/daily_briefing.py", "stock_analyzer/act_name_collapse.py",
                "stock_analyzer/snapshot_context.py", "app.py",
                "stock_analyzer/decision_bucket.py"):
        src = (ROOT / rel).read_text(encoding="utf-8")
        for d in _defs:
            src = src.replace(d, "")
        assert '"news_fold_note"' not in src and '"risk_off_news_note"' not in src, rel


def test_snapshot_row_carries_the_news_note_cleaned():
    from stock_analyzer import snapshot_context as sc
    brief = {"act_today": [{"kind": "critical_news", "ticker": "SNOW", "directive": "Hold",
                            "why": "w", "news_headline": "h", "news_compound": -0.6},
                           _ro("SNOW", 1)],
             "review_list": [_rev("TRIM_TO_TARGET", "SNOW", 1)]}
    v = act_today_view(brief, False, None, {}, MARGIN)
    rows = sc.brief_calls_view(v, brief, lambda a: ("#fff", "TRIM", "trim SNOW"))["rows"]
    snow = next(r for r in rows if r["section"] == "act")
    assert "recent negative headlines" in snow["why"] and "**" not in snow["why"]


@pytest.mark.parametrize("renderer", ["_render_act_card", "_render_review_card"])
def test_both_card_renderers_read_the_news_note_key_through_safe_text(renderer):
    tree = shared_tree(ROOT / "app.py")
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    seg = source_segment(src, _func(tree, renderer))
    assert "act_name_collapse.RISK_OFF_NEWS_KEY" in seg
    assert "_safe_text(_ro_news)" in seg


def test_summary_row_reads_the_news_note_key_through_safe_text():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    assert "_sm_ro_news = _it.get(act_name_collapse.RISK_OFF_NEWS_KEY)" in src
    assert "{_safe_text(_sm_ro_news)}" in src

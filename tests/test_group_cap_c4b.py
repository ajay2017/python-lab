"""ClusterWeightUncapped C4b: the trend-held "Also held" line and the round-1 / round-2 carries.

(docs/plans/cluster-weight-b-c.md section 5 "Greyed trend-held cards", section 9 "Also held"
string, section 11 test 12.)

* `group_cap_surfaces.annotate_trend_held` writes a display-only `group_also_held` line on the greyed
  trend-held cards the group cap would hold once the trend lifts, and never touches the ledgered
  records (G-37 / G-37g stay unconfounded, test 12).
* `entry_day_view.held_card_view` carries it as `group_line`; app.py renders it escaped.
* The "trim withheld" framing is gone (the app never trims a correlated pair since C4a).
* `read_from_cache(..., missing_why=...)` lets Home word its own unread reason.

No app.py import: AST / text only.
"""
from __future__ import annotations

import ast
import copy
import pathlib

import pytest

from stock_analyzer import (
    cluster_watch,
    entry_day_view,
    gate_ledger,
    group_cap as gc,
    group_cap_surfaces as gcs,
    pair_add_gate,
    util,
)
from stock_analyzer.constants import CORR_DANGER_PAIRS_THRESHOLD, GROUP_CEILING
from tests._ast_cache import shared_tree, source_segment
from tests.test_entry_hold_c4b import TODAY
from tests.test_daily_briefing import _etf_candidate
from tests.test_group_cap import _book, _cand_like, _closes, _entry, _fill, _read as _gc_read, _rets
from tests.test_group_cap_c2a import _ant_like_df, _brief, _firm_read, _ledger_rows
from tests.test_trend_hold_a1 import HOLD_S

ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP_PY = ROOT / "app.py"
CAP = GROUP_CEILING
PREFIX = "Also held when the trend lifts: "
UNREAD_LINE = PREFIX + "the group check didn't complete."


def _add_card(t="ANT"):
    return {"ticker": t, "score": 80, "signal": "Buy", "sector": "Tech", "asset_type": "stock"}


def _pick_card(t="NEW"):
    return {"ticker": t, "price": 10.0, "composite_score": 70, "score": 66, "sector": "Tech",
            "asset_type": "stock"}


def _grow(picks=(), adds=()):
    return {
        "tone": "bull", "entry_hold": {"check": "trend"}, "trend_hold": {"state": "hold"},
        "new_picks": [], "add_positions": [],
        "trend_held_picks": [{"ticker": p.get("ticker")} for p in picks],
        "trend_held_adds": [{"ticker": a.get("ticker")} for a in adds],
        "trend_held_other": [{"ticker": "OVR", "held_from": "overflow_picks"}],
        "trend_held_pick_cards": list(picks), "trend_held_add_cards": list(adds),
        "group_held_picks": [], "group_held_adds": [], "group_held_other": [],
    }


# ═════════════════ 1. annotate_trend_held ═══════════════════════════════════════════════
def test_a_firm_held_add_card_carries_the_exact_would_be_hold():
    r, _ = _firm_read()
    out = gcs.annotate_trend_held(_grow(adds=[_add_card("ANT")]), r, {})
    card = out["trend_held_add_cards"][0]
    assert card["group_also_held"] == (
        PREFIX + f"ANT is in a correlated group (ANT, CRWD) at {CAP:.1f}% of your book, "
        f"at or above your {CAP:g}% group cap.")


def test_a_pick_card_linked_to_an_over_cap_group_carries_the_pick_clause():
    r, _ = _firm_read()
    out = gcs.annotate_trend_held(_grow(picks=[_pick_card("NEW")]), r, {"NEW": _cand_like([0])})
    line = out["trend_held_pick_cards"][0]["group_also_held"]
    assert line.startswith(PREFIX + "NEW moves with ")
    assert f"at or above your {CAP:g}% group cap." in line
    assert "Not buying today" not in line


def test_candidate_lookup_is_case_insensitive_like_hold_overflow():
    r, _ = _firm_read()
    out = gcs.annotate_trend_held(_grow(picks=[_pick_card("NEW")]), r, {"new": _cand_like([0])})
    assert out["trend_held_pick_cards"][0]["group_also_held"].startswith(PREFIX + "NEW moves with ")


def test_a_clear_card_is_copied_unchanged_with_no_key():
    r, _ = _firm_read()
    clear_add = _add_card("SNDK")                 # a held singleton, under the cap
    clear_pick = _pick_card("FREE")
    free = _entry(_closes(_rets(77, 200)))        # an unlinked candidate
    out = gcs.annotate_trend_held(_grow(picks=[clear_pick], adds=[clear_add]), r, {"FREE": free})
    assert "group_also_held" not in out["trend_held_add_cards"][0]
    assert "group_also_held" not in out["trend_held_pick_cards"][0]
    assert out["trend_held_add_cards"][0] == clear_add
    assert out["trend_held_pick_cards"][0] == clear_pick


def test_an_unmeasured_holding_gives_the_no_decision_clause():
    data = _book([["ANT", "CRWD"], ["SNDK"], ["Y"]], short={"Y": 10})
    r = _gc_read(data, _fill(data, {"ANT": 10.0, "CRWD": 10.0, "SNDK": 20.0}))
    assert r["unmeasured"]
    out = gcs.annotate_trend_held(_grow(adds=[_add_card("ANT")]), r, {})
    line = out["trend_held_add_cards"][0]["group_also_held"]
    assert line.startswith(PREFIX + "ANT's group could reach your ")
    assert "No add decision" not in line


def test_an_add_not_in_the_read_is_decided_as_an_add():
    r, _ = _firm_read()
    out = gcs.annotate_trend_held(_grow(adds=[_add_card("ZZZ")]), r, {})
    assert out["trend_held_add_cards"][0]["group_also_held"] == (
        PREFIX + "ZZZ's group could reach your 35% group cap, because the group check "
        "didn't include ZZZ.")


def test_an_unread_read_gives_the_unread_clause():
    out = gcs.annotate_trend_held(_grow(picks=[_pick_card()], adds=[_add_card()]),
                                  {"state": "unread", "reason": "price data didn't load"}, {})
    for k in ("trend_held_pick_cards", "trend_held_add_cards"):
        assert out[k][0]["group_also_held"] == (
            PREFIX + "the group check couldn't run (price data didn't load).")


def test_not_applicable_read_is_clear():
    g = _grow(picks=[_pick_card()], adds=[_add_card()])
    out = gcs.annotate_trend_held(g, {"state": "not_applicable"}, {})
    assert out == g


def test_read_none_returns_the_grow_untouched():
    g = _grow(picks=[_pick_card()], adds=[_add_card()])
    assert gcs.annotate_trend_held(g, None, {}) is g


def test_non_dict_grow_is_returned_as_given():
    for bad in (None, [], "x", 5):
        assert gcs.annotate_trend_held(bad, {"state": "unread"}, {}) is bad


def test_never_mutates_the_grow_or_its_cards():
    r, _ = _firm_read()
    g = _grow(picks=[_pick_card("NEW")], adds=[_add_card("ANT")])
    before = copy.deepcopy(g)
    cands = {"NEW": _cand_like([0])}
    out = gcs.annotate_trend_held(g, r, cands)
    assert g == before
    assert out is not g
    assert out["trend_held_add_cards"][0] is not g["trend_held_add_cards"][0]
    assert "group_also_held" in out["trend_held_add_cards"][0]


def test_only_the_two_card_lists_change_and_no_gate_id_is_written():
    r, _ = _firm_read()
    g = _grow(picks=[_pick_card("NEW")], adds=[_add_card("ANT")])
    out = gcs.annotate_trend_held(g, r, {"NEW": _cand_like([0])})
    for k in set(g) - {"trend_held_pick_cards", "trend_held_add_cards"}:
        assert out[k] == g[k], k
    for k in ("trend_held_pick_cards", "trend_held_add_cards"):
        assert out[k][0].get("gate_id") is None
        assert set(out[k][0]) - set(g[k][0]) == {"group_also_held"}


def test_a_missing_or_non_list_card_bucket_is_left_alone():
    r, _ = _firm_read()
    g = {"tone": "bull", "trend_held_pick_cards": None}
    out = gcs.annotate_trend_held(g, r, {})
    assert out == g and "trend_held_add_cards" not in out


def test_a_non_dict_card_is_kept_as_is():
    r, _ = _firm_read()
    g = _grow(adds=[_add_card("ANT")])
    g["trend_held_add_cards"].append("junk")
    out = gcs.annotate_trend_held(g, r, {})
    assert out["trend_held_add_cards"][1] == "junk"


def test_a_card_without_a_ticker_reads_as_a_hold_never_clear():
    r, _ = _firm_read()
    g = _grow(adds=[{"score": 80}])
    out = gcs.annotate_trend_held(g, r, {})
    assert out["trend_held_add_cards"][0]["group_also_held"].startswith(PREFIX)


def test_an_exception_for_one_card_gives_the_didnt_complete_line(monkeypatch):
    r, _ = _firm_read()
    real = gc.decide

    def boom(read, ticker, *, held, candidate=None):
        if ticker == "ANT":
            raise RuntimeError("x")
        return real(read, ticker, held=held, candidate=candidate)
    monkeypatch.setattr(gc, "decide", boom)
    g = _grow(adds=[_add_card("ANT"), _add_card("SNDK")])
    out = gcs.annotate_trend_held(g, r, {})
    assert out["trend_held_add_cards"][0]["group_also_held"] == UNREAD_LINE
    assert "group_also_held" not in out["trend_held_add_cards"][1]


def test_an_exception_around_the_whole_pass_marks_every_card_held(monkeypatch):
    r, _ = _firm_read()

    def boom(_c):
        raise RuntimeError("x")
    monkeypatch.setattr(gcs, "_norm_map", boom)
    g = _grow(picks=[_pick_card()], adds=[_add_card("SNDK")])
    out = gcs.annotate_trend_held(g, r, {})
    assert out["trend_held_pick_cards"][0]["group_also_held"] == UNREAD_LINE
    assert out["trend_held_add_cards"][0]["group_also_held"] == UNREAD_LINE
    assert "group_also_held" not in g["trend_held_add_cards"][0]


def test_text_has_no_forbidden_words_or_dollar():
    r, _ = _firm_read()
    g = _grow(picks=[_pick_card("NEW")], adds=[_add_card("ANT"), _add_card("ZZZ")])
    out = gcs.annotate_trend_held(g, r, {"NEW": _cand_like([0])})
    lines = [c["group_also_held"] for k in ("trend_held_pick_cards", "trend_held_add_cards")
             for c in out[k] if "group_also_held" in c]
    assert lines
    for t in lines:
        low = t.lower()
        assert "$" not in t
        for w in ("awareness", "informational", "consider", " may ", "your call", "judgment"):
            assert w not in low, (w, t)


# ═════════════════ 1b. test 12: the measurement populations are unconfounded ═════════════
def test_the_ledgered_trend_records_are_identical_with_and_without_a_holding_read():
    etf = _etf_candidate("SPY", df=_ant_like_df())
    r, _ = _firm_read()
    runs = {}
    for name, gr in (("none", None), ("firm", r), ("unread", {"state": "unread", "reason": "x"})):
        g = _brief(etf, group_read=gr, trend_state=HOLD_S)["grow_today"]
        assert isinstance(g["entry_hold"], dict)
        runs[name] = g
    base = runs["none"]
    for name in ("firm", "unread"):
        g = runs[name]
        for k in ("trend_held_picks", "trend_held_adds", "trend_held_other", "entry_hold",
                  "new_picks", "add_positions"):
            assert g[k] == base[k], (name, k)
        assert g["group_held_picks"] == [] and g["group_held_adds"] == [] \
            and g["group_held_other"] == []
        assert (gate_ledger.build_suppression_rows(g, rec_date=TODAY, source="app", tone="bull")
                == gate_ledger.build_suppression_rows(base, rec_date=TODAY, source="app", tone="bull"))
    assert "group_also_held" not in str(base["trend_held_pick_cards"])
    spy = [c for c in runs["firm"]["trend_held_pick_cards"] if c.get("ticker") == "SPY"]
    assert spy and spy[0]["group_also_held"].startswith(PREFIX)
    assert any(x["gate_id"] == "G-37g" for x in _ledger_rows(base))
    assert not [x for x in _ledger_rows(runs["firm"]) if x["gate_id"] == "G-39g"]


# ═════════════════ 1c. held_card_view carries group_line ════════════════════════════════
def test_held_card_view_returns_group_line_when_present_and_none_when_absent():
    item = dict(_add_card("ANT"), group_also_held=PREFIX + "ANT is in a group.")
    v = entry_day_view.held_card_view(item, "add", HOLD_S)
    assert v["group_line"] == PREFIX + "ANT is in a group."
    assert entry_day_view.held_card_view(_add_card("ANT"), "add", HOLD_S)["group_line"] is None
    p = entry_day_view.held_card_view(dict(_pick_card(), group_also_held="L"), "pick", HOLD_S)
    assert p["group_line"] == "L"


def test_held_card_view_error_fallback_carries_group_line_none():
    v = entry_day_view.held_card_view("not a card", "add", HOLD_S)
    assert "group_line" in v and v["group_line"] is None
    assert entry_day_view.held_card_view(_add_card(), "bogus-kind", HOLD_S)["group_line"] is None


def test_held_card_view_docstring_lists_the_key():
    assert "group_line" in entry_day_view.held_card_view.__doc__


# ═════════════════ 1d / 1e / 1b-wiring: app.py and daily_briefing text / AST ═════════════
def _app():
    return shared_tree(_APP_PY), _APP_PY.read_text(encoding="utf-8-sig")


def test_render_reads_group_line_through_safe_text():
    tree, src = _app()
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
              and n.name == "_render_grow_trend_held")
    seg = source_segment(src, fn)
    assert "_hc_v['group_line']" in seg
    line = next(ln for ln in seg.splitlines() if "group_line" in ln and "_safe_text" in ln)
    assert "_hc_str(_hc_v['group_line'])" in line
    # the group line sits after the one-liner line and before the thesis line
    assert seg.index("_hc_v['one_liner']") < seg.index("_hc_v['group_line']") < seg.index("_hc_v['thesis']")


def test_the_briefing_calls_annotate_after_hold_overflow_inside_the_group_read_block():
    src = (ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8-sig")
    i = src.index("if group_read is not None:")
    block = src[i:i + 900]
    a = block.index("group_cap_surfaces.hold_overflow(")
    b = block.index("group_cap_surfaces.annotate_trend_held(grow, group_read, _group_cands)")
    assert a < b
    assert src.count("annotate_trend_held(") == 1


def test_synth_schema_version_is_73_and_keeps_the_c4b_note_as_was_72():
    # 72 -> 73 by RiskOffRepeatsAfterLog C1: the C4b note is now the "was 72" link.
    _, src = _app()
    line = next(ln for ln in src.splitlines() if ln.lstrip().startswith("_SYNTH_SCHEMA_VER = "))
    assert line.strip().startswith("_SYNTH_SCHEMA_VER = 76  # bumped: ")
    assert ("; was 72: ClusterWeightUncapped C4b: trend-held Grow Today cards "
            "carry group_also_held") in line
    assert "; was 71: ClusterWeightUncapped C2a: " in line


# ═════════════════ 2a. the trim-withheld framing ════════════════════════════════════════
def test_signals_subheader_says_sample_too_thin():
    _, src = _app()
    # C4c: widened to the unconfirmed sample (sample_unknown), matching pair_add_gate's clause
    assert 'st.subheader("Correlated pairs — sample too thin or unconfirmed")' in src
    assert "Correlated pairs — trim withheld" not in src


def test_pair_trim_withheld_note_final_sentences():
    rec = {"type": "PAIR_RISK_WITHHELD", "t1": "AAA", "t2": "BBB", "corr": 0.9,
           "withheld_reason": "thin_sample", "n_obs": 20, "min_obs": 30}
    note = util.pair_trim_withheld_note(rec)
    assert note == ("AAA and BBB look highly correlated, but the correlation rests on only 20 "
                    "shared daily returns, needs 30. No trim on this pair: Grow Today pauses adds "
                    "on both names while the pair is flagged.")
    assert "noisy" not in note and "recommended" not in note
    other = util.pair_trim_withheld_note(dict(rec, withheld_reason="unconfirmed"))
    assert other.startswith("AAA and BBB look highly correlated, but the size of the correlation "
                            "sample couldn't be confirmed. No trim on this pair: ")


def test_pair_add_gate_withheld_clause_and_length():
    def partner(name):
        return {"partner": name, "corr": 0.9, "trim_call": "withheld"}
    entry = {"ticker": "NVDA", "partners": [partner("AMD"), partner("AVGO"), partner("MU")]}
    text = pair_add_gate.describe_reason(entry)
    assert "no trim on this pair (sample too thin or unconfirmed)" in text
    assert "trim call is withheld" not in text
    assert len(text) <= pair_add_gate._MAX_REASON_LEN
    # three partners still fit with their clauses intact (no truncation of the closing sentence)
    assert text.endswith("This pause adds no recommendation of its own.")
    assert text.count("no trim on this pair (sample too thin or unconfirmed)") == 3


def test_home_g26_banner_text():
    _, src = _app()
    assert "Correlated pairs — trim withheld" not in src
    assert "No trim is being recommended by this gate." not in src
    assert "trimming the weaker name does not lift it on its own" not in src
    # C4c round 2: the banner lists several pairs, so the call is plural
    assert 'f"Adds stay paused while each pair stays at or above {CORR_DANGER_PAIRS_THRESHOLD:.2f} "' in src
    assert '"and you hold both of its names. No trim on these pairs."' in src


# ═════════════════ 2b. the danger pair line grammar ═════════════════════════════════════
def test_danger_pair_line_exact():
    # C4c: the line states today's add decision per name (full matrix in test_group_cap_c4c.py)
    d = CORR_DANGER_PAIRS_THRESHOLD
    view = {"state": "ok", "cluster": {}, "pair": {
        "AAA": {"partners": [{"partner": "BBB", "corr": 0.9}], "sample": "trusted"},
        "BBB": {"partners": [{"partner": "AAA", "corr": 0.9}], "sample": "trusted"}}}
    assert cluster_watch.pair_line("AAA", "BBB", view) == (
        "No trim on this pair: the app sells on stops, Sell calls and caps, not on correlation alone. "
        f"Adds on AAA and BBB are paused while the pair stays at or above {d:.2f} and you hold both. "
        "Buys into their group follow the group cap on 🏠 Home.")


# ═════════════════ 2c. Home's own unread wording ════════════════════════════════════════
def test_read_from_cache_missing_why_default_and_override():
    from stock_analyzer import budget_view
    default = gcs.read_from_cache(None, TODAY, 7)
    assert default == {"state": "unread", "reason": budget_view.HOME_NOT_LOADED_WHY}
    own = gcs.read_from_cache(None, TODAY, 7, missing_why="the group check didn't complete this run")
    assert own == {"state": "unread", "reason": "the group check didn't complete this run"}
    for bad in ("", None):
        assert gcs.read_from_cache(None, TODAY, 7, missing_why=bad) == default


def test_missing_why_never_replaces_a_good_cache_read():
    r, _ = _firm_read()
    e = gcs.cache_entry(r, day=TODAY, epoch=7, built_at="t")
    assert gcs.read_from_cache(e, TODAY, 7, missing_why="x") is r


def test_only_the_home_line_call_passes_missing_why():
    tree, _ = _app()
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute) and n.func.attr == "read_from_cache"
             and isinstance(n.func.value, ast.Name) and n.func.value.id == "group_cap_surfaces"]
    with_why = [c for c in calls if any(k.arg == "missing_why" for k in c.keywords)]
    assert len(with_why) == 1
    kw = next(k for k in with_why[0].keywords if k.arg == "missing_why")
    assert ast.unparse(kw.value) == "\"the group check didn't complete this run\""
    assert len(calls) >= 4

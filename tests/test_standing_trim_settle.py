"""R4 C2 (docs/plans/r4-sell-cards.md C2): one sell ask per name on 🔧 Tune-up and
🔗 Risk Analysis.

Covers the pure module `standing_trim_settle` (the beta card vs the single-name ceiling
card on the same holding; the Risk Analysis beta line against today's Act Today sell
cover) and the app.py wiring pins. No threshold literal: every size here is a share count
chosen for the case, not a policy value."""
import ast
import copy
import sys
from pathlib import Path

import pytest

from tests._ast_cache import shared_tree

from stock_analyzer import act_sell_cover as asc
from stock_analyzer import standing_trim_settle as sts
from stock_analyzer import tuneup_cover as tc

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------------ fixtures

def _beta(subject="AAA", trim_shares=5, tickers=("AAA", "BBB")):
    return {"type": "beta", "priority": "HIGH", "title": "Portfolio Beta 1.8",
            "problem": "p", "recommendation": "Sell 50% of AAA", "tickers": list(tickers),
            "subject": subject, "trim_shares": trim_shares}


def _sn(subject="AAA", trim_shares=8):
    return {"type": "single_name_concentration", "priority": "HIGH", "title": "AAA is big",
            "problem": "p", "recommendation": "trim", "tickers": [subject],
            "subject": subject, "trim_shares": trim_shares}


def _sharpe():
    return {"type": "sharpe", "priority": "HIGH", "title": "Sharpe", "problem": "p",
            "recommendation": "trim 40-50%", "tickers": ["TSLA"]}


def _vol():
    return {"type": "volatility", "priority": "HIGH", "title": "Vol", "problem": "p",
            "recommendation": "add a diversifier", "tickers": ["AAA"]}


def _types(res):
    return [c["type"] for c in res["cards"]]


# ------------------------------------------------------- settle_same_name: sizes

def test_beta_5_vs_ceiling_8_keeps_the_ceiling_card_and_notes_the_beta_drop():
    res = sts.settle_same_name([_beta(trim_shares=5), _sn(trim_shares=8)])
    assert _types(res) == ["single_name_concentration"]
    assert len(res["notes"]) == 1
    assert "beta" in res["notes"][0].lower() and "AAA" in res["notes"][0]


def test_beta_8_vs_ceiling_5_keeps_the_beta_card_and_notes_the_ceiling_drop():
    res = sts.settle_same_name([_sn(trim_shares=5), _beta(trim_shares=8)])
    assert _types(res) == ["beta"]
    assert len(res["notes"]) == 1
    assert "size-limit" in res["notes"][0] and "AAA" in res["notes"][0]


def test_a_tie_keeps_the_ceiling_card():
    res = sts.settle_same_name([_beta(trim_shares=6), _sn(trim_shares=6)])
    assert _types(res) == ["single_name_concentration"]
    assert len(res["notes"]) == 1


def test_card_order_does_not_change_the_choice():
    a = sts.settle_same_name([_beta(trim_shares=5), _sn(trim_shares=8)])
    b = sts.settle_same_name([_sn(trim_shares=8), _beta(trim_shares=5)])
    assert _types(a) == _types(b) == ["single_name_concentration"]


def test_an_unknown_size_keeps_both_cards_each_with_the_line():
    for beta_need, sn_need in ((None, 8), (5, None), (None, None)):
        res = sts.settle_same_name([_beta(trim_shares=beta_need), _sn(trim_shares=sn_need)])
        assert _types(res) == ["beta", "single_name_concentration"]
        assert res["notes"] == []
        for c in res["cards"]:
            assert "not a second sale on top of the other" in c["same_name_note"]
            assert "AAA" in c["same_name_note"]


def test_an_invalid_size_counts_as_unknown():
    for bad in (True, "5", 1.5, float("nan"), -1):
        res = sts.settle_same_name([_beta(trim_shares=bad), _sn(trim_shares=8)])
        assert _types(res) == ["beta", "single_name_concentration"], bad


def test_a_zero_size_card_is_covered_and_dropped_with_a_note():
    res = sts.settle_same_name([_beta(trim_shares=0), _sn(trim_shares=8)])
    assert _types(res) == ["single_name_concentration"] and len(res["notes"]) == 1
    res = sts.settle_same_name([_beta(trim_shares=5), _sn(trim_shares=0)])
    assert _types(res) == ["beta"] and len(res["notes"]) == 1


def test_a_zero_size_card_is_dropped_even_when_the_other_size_is_unknown():
    res = sts.settle_same_name([_beta(trim_shares=0), _sn(trim_shares=None)])
    assert _types(res) == ["single_name_concentration"] and len(res["notes"]) == 1


def test_both_zero_keeps_the_ceiling_card():
    res = sts.settle_same_name([_beta(trim_shares=0), _sn(trim_shares=0)])
    assert _types(res) == ["single_name_concentration"] and len(res["notes"]) == 1


def test_notes_and_lines_carry_no_share_count_no_dollar_no_bold():
    outs = [sts.settle_same_name([_beta(trim_shares=5), _sn(trim_shares=8)]),
            sts.settle_same_name([_beta(trim_shares=8), _sn(trim_shares=5)]),
            sts.settle_same_name([_beta(trim_shares=0), _sn(trim_shares=5)])]
    texts = [n for r in outs for n in r["notes"]]
    unk = sts.settle_same_name([_beta(trim_shares=None), _sn(trim_shares=8)])
    texts += [c["same_name_note"] for c in unk["cards"]]
    assert texts
    for t in texts:
        assert "$" not in t and "**" not in t
        assert not any(ch.isdigit() for ch in t), t


# ------------------------------------------------- settle_same_name: untouched

def test_different_subjects_are_untouched():
    cards = [_beta(subject="AAA", trim_shares=5), _sn(subject="BBB", trim_shares=8)]
    res = sts.settle_same_name(cards)
    assert res["cards"] == cards and res["notes"] == []


def test_subject_match_is_case_insensitive():
    res = sts.settle_same_name([_beta(subject="aaa", trim_shares=5), _sn(subject="AAA", trim_shares=8)])
    assert _types(res) == ["single_name_concentration"]


def test_sharpe_and_volatility_cards_keep_their_order():
    cards = [_sharpe(), _beta(trim_shares=5), _vol(), _sn(trim_shares=8)]
    res = sts.settle_same_name(cards)
    assert _types(res) == ["sharpe", "volatility", "single_name_concentration"]


def test_lone_beta_or_lone_single_name_card_is_untouched():
    for cards in ([_beta()], [_sn()], [_beta(subject=None)], []):
        res = sts.settle_same_name(cards)
        assert res["cards"] == cards and res["notes"] == []


def test_inputs_are_not_mutated():
    cards = [_beta(trim_shares=None), _sn(trim_shares=8), _sharpe()]
    before = copy.deepcopy(cards)
    sts.settle_same_name(cards)
    assert cards == before
    cards = [_beta(trim_shares=5), _sn(trim_shares=8)]
    before = copy.deepcopy(cards)
    sts.settle_same_name(cards)
    assert cards == before


def test_malformed_input_never_raises_and_passes_through():
    assert sts.settle_same_name(None) == {"cards": [], "notes": []}
    weird = [None, "x", 3, {"type": "beta"}, {"type": "single_name_concentration"}]
    res = sts.settle_same_name(weird)
    assert res["cards"] == weird and res["notes"] == []


# ------------------------------------------------------------ rec_subject_need

def test_rec_subject_need_on_the_real_risk_advisor_shapes():
    beta_rec = {"type": "beta", "trim_shares": 7,
                "root_tickers": [{"ticker": "ZZZ", "value": 2.0, "weight": 10, "label": "x"}],
                "beta_levers": {"target": 1.0, "trim": {"ticker": "aaa", "sell_fraction": 0.5}}}
    assert sts.rec_subject_need(beta_rec) == ("AAA", 7)   # beta_levers.trim.ticker, not root_tickers[0]
    sn_rec = {"type": "single_name_concentration", "trim_shares": 4,
              "root_tickers": [{"ticker": "bbb", "value": 30, "weight": 30, "label": "x"}]}
    assert sts.rec_subject_need(sn_rec) == ("BBB", 4)
    assert sts.rec_subject_need({**sn_rec, "trim_shares": 0}) == ("BBB", 0)


def test_rec_subject_need_reads_a_tuneup_card_through_its_subject():
    assert sts.rec_subject_need(_beta(subject="aaa", trim_shares=5)) == ("AAA", 5)
    assert sts.rec_subject_need(_sn(subject="bbb", trim_shares=2)) == ("BBB", 2)


def test_rec_subject_need_unknown_size_keeps_the_subject():
    assert sts.rec_subject_need(_beta(trim_shares=None)) == ("AAA", None)
    assert sts.rec_subject_need({"type": "beta", "trim_shares": 2.5,
                                 "beta_levers": {"trim": {"ticker": "AAA"}}}) == ("AAA", None)


def test_rec_subject_need_malformed_is_none_none():
    for bad in (None, "x", 3, [], {}, {"type": "sharpe", "trim_shares": 3},
                {"type": "beta", "trim_shares": 3, "beta_levers": {"target": 1, "trim": None}},
                {"type": "beta", "trim_shares": 3, "beta_levers": None},
                {"type": "beta", "trim_shares": 3, "beta_levers": {"trim": {"ticker": ""}}},
                {"type": "single_name_concentration", "trim_shares": 3, "root_tickers": []},
                {"type": "single_name_concentration", "trim_shares": 3, "root_tickers": [{}]},
                {"type": "single_name_concentration", "trim_shares": 3, "root_tickers": None}):
        assert sts.rec_subject_need(bad) == (None, None), bad


# ----------------------------------------------- same_name_annotations (Risk Analysis)

def _raw_beta(ticker="AAA", trim_shares=5):
    return {"type": "beta", "priority": "HIGH", "trim_shares": trim_shares,
            "root_tickers": [{"ticker": "ZZZ"}],
            "beta_levers": {"target": 1.0, "trim": {"ticker": ticker}}}


def _raw_sn(ticker="AAA", trim_shares=8):
    return {"type": "single_name_concentration", "priority": "HIGH",
            "trim_shares": trim_shares, "root_tickers": [{"ticker": ticker}]}


def test_annotations_mark_the_card_that_would_be_dropped_and_never_drop():
    recs = [_raw_beta(trim_shares=5), _raw_sn(trim_shares=8), _sharpe()]
    before = copy.deepcopy(recs)
    ann = sts.same_name_annotations(recs)
    assert list(ann) == [0]                       # the smaller beta card
    assert recs == before
    ann = sts.same_name_annotations([_raw_sn(trim_shares=5), _raw_beta(trim_shares=8)])
    assert list(ann) == [0]                       # the smaller ceiling card (index 0 here)
    ann = sts.same_name_annotations([_raw_beta(trim_shares=6), _raw_sn(trim_shares=6)])
    assert list(ann) == [0]                       # a tie: the beta card is the one annotated


def test_annotations_unknown_size_marks_both_cards():
    ann = sts.same_name_annotations([_raw_beta(trim_shares=None), _raw_sn(trim_shares=8)])
    assert sorted(ann) == [0, 1]
    for t in ann.values():
        assert "not a second sale on top of the other" in t


def test_annotations_different_subjects_or_lone_cards_say_nothing():
    assert sts.same_name_annotations([_raw_beta("AAA"), _raw_sn("BBB")]) == {}
    assert sts.same_name_annotations([_raw_beta()]) == {}
    assert sts.same_name_annotations([]) == {}
    assert sts.same_name_annotations(None) == {}
    assert sts.same_name_annotations([None, "x", {}]) == {}


def test_annotations_say_one_sale_not_two_and_carry_no_digit_dollar_or_bold():
    anns = [sts.same_name_annotations([_raw_beta(trim_shares=5), _raw_sn(trim_shares=8)]),
            sts.same_name_annotations([_raw_beta(trim_shares=8), _raw_sn(trim_shares=5)]),
            sts.same_name_annotations([_raw_beta(trim_shares=0), _raw_sn(trim_shares=5)]),
            sts.same_name_annotations([_raw_beta(trim_shares=None), _raw_sn(trim_shares=5)])]
    texts = [t for a in anns for t in a.values()]
    assert len(texts) == 5
    for t in texts:
        assert "AAA" in t and "$" not in t and "**" not in t
        assert not any(ch.isdigit() for ch in t), t
    assert "one sale, not two" in anns[0][0] and "follow the larger one" in anns[0][0]
    assert "returns" not in anns[0][0]            # the card is still shown: it does not "return"


def test_annotations_use_the_same_decision_as_the_home_settle():
    for b, c in ((5, 8), (8, 5), (6, 6), (0, 3), (3, 0), (None, 3), (3, None), (None, None), (0, 0)):
        settled = sts.settle_same_name([_beta(trim_shares=b), _sn(trim_shares=c)])
        ann = sts.same_name_annotations([_raw_beta(trim_shares=b), _raw_sn(trim_shares=c)])
        if len(settled["cards"]) == 2:
            assert sorted(ann) == [0, 1], (b, c)
        else:
            dropped = 0 if settled["cards"][0]["type"] == "single_name_concentration" else 1
            assert list(ann) == [dropped], (b, c)


# ------------------------------------------------------ risk_analysis_beta_line

def _cover(exit_=False, shares=None):
    return {"AAA": {"exit": exit_, "shares": shares}}


def test_beta_line_covered_says_follow_the_act_call():
    line = sts.risk_analysis_beta_line("AAA", _cover(shares=10), 5)
    assert line["state"] == "brief_owns" and line["tier"] == "info"
    assert "AAA" in line["text"] and "Act Today" in line["text"]
    assert "beta is still high" in line["text"]
    line = sts.risk_analysis_beta_line("aaa", _cover(exit_=True), 50)
    assert line["state"] == "brief_owns"


def test_beta_line_need_zero_is_covered():
    assert sts.risk_analysis_beta_line("AAA", _cover(shares=1), 0)["state"] == "brief_owns"


def test_beta_line_partial_and_unknown_use_the_shared_cover_note():
    p = sts.risk_analysis_beta_line("AAA", _cover(shares=3), 5)
    assert p == {"state": "partial", "tier": "info",
                 "text": asc.cover_note(asc.STATE_PARTIAL, "AAA", "beta trim", tail=tc._BETA_AFTER)}
    u = sts.risk_analysis_beta_line("AAA", _cover(shares=None), 5)
    assert u == {"state": "unknown", "tier": "info",
                 "text": asc.cover_note(asc.STATE_UNKNOWN, "AAA", "beta trim", tail=tc._BETA_AFTER)}
    u = sts.risk_analysis_beta_line("AAA", _cover(shares=3), None)
    assert u["state"] == "unknown"


def test_beta_line_view_none_is_unverified():
    line = sts.risk_analysis_beta_line("AAA", None, 5)
    assert line["state"] == "unverified" and line["tier"] == "caption"
    assert "AAA" in line["text"]


def test_beta_line_name_not_sold_says_nothing():
    for cover in ({}, {"BBB": {"exit": True, "shares": None}}):
        assert sts.risk_analysis_beta_line("AAA", cover, 5) == {"state": "show", "tier": None, "text": None}


def test_beta_line_texts_carry_no_dollar_or_bold():
    for cover, need in ((_cover(shares=10), 5), (_cover(shares=3), 5), (_cover(), 5), (None, 5)):
        t = sts.risk_analysis_beta_line("AAA", cover, need)["text"]
        assert "$" not in t and "**" not in t


# ------------------------------------------------------------- _BETA_AFTER text

def test_beta_after_says_it_shows_again_only_if_beta_is_still_high():
    assert tc._BETA_AFTER.endswith("shows again only if beta is still high after it.")
    assert "re-checked against your new book's beta" in tc._BETA_AFTER


# ------------------------------------------------------------------- module/gate

def test_module_is_pure_and_a_gate_file():
    src = (ROOT / "stock_analyzer" / "standing_trim_settle.py").read_text(encoding="utf-8")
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
    assert "stock_analyzer/standing_trim_settle.py" in p._GATE_FILES


# ------------------------------------------------------------ app.py wiring pins

def _app():
    tree = shared_tree(ROOT / "app.py")
    return (ROOT / "app.py").read_text(encoding="utf-8"), tree


def _calls(tree, owner, fn):
    return [n for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == fn and isinstance(n.func.value, ast.Name)
            and n.func.value.id == owner]


def test_home_calls_settle_same_name_after_reconcile_trim_drivers_and_renders_notes():
    src, tree = _app()
    assert "from stock_analyzer import standing_trim_settle" in src
    settle = _calls(tree, "standing_trim_settle", "settle_same_name")
    drivers = _calls(tree, "tuneup_cover", "reconcile_trim_drivers")
    assert len(settle) == 1 and len(drivers) == 1
    assert settle[0].lineno > drivers[0].lineno
    assert "for _tud_s in _db_tuneup_same_name_notes:" in src
    assert "st.caption(_tud_s)" in src
    # the card renders its own same-name line (the both-unknown case), escaped
    assert "_safe_html(_tu['same_name_note'])" in src


def test_risk_analysis_beta_card_no_longer_calls_the_beta_line():
    # A4 C1 (TuneupSellNotDecided): Tune-up never sells, so the beta card makes no sale for
    # `risk_analysis_beta_line` to cross-check. The pure function stays (its own tests above);
    # the page no longer calls it, and the card's decision comes from `tuneup_decision`.
    src, tree = _app()
    assert _calls(tree, "standing_trim_settle", "risk_analysis_beta_line") == []
    assert "risk_analysis_beta_line(" not in src


def test_risk_analysis_beta_card_reads_the_verified_act_today_view():
    # A4 C1 guard 6: the card's decision reads the VERIFIED Act Today view through
    # `_verified_act_today_read` (the cover map has no risk-off names).
    src, _ = _app()
    i = src.index("def _ra_beta_card_view(rec, gross_book):")
    window = src[i:i + 2500]
    assert "_verified_act_today_read()" in window
    assert "_ra_beta_decision(" in window and "tuneup_decision.beta_card_view(" in window
    # A4 C2: the decision itself moved into `_ra_beta_decision` (shared with the OK-beta caption)
    j = src.index("def _ra_beta_decision(rec, read):")
    assert "tuneup_decision.decide(" in src[j:i]


# ---------------------------------------------- R4 C2 review fixes: wiring pins

def _ra_loop_src(src):
    start = src.index("for _rec_i, _rec in enumerate(_sorted_recs):")
    # A4 C1: the leverage block that used to end this region is gone; the same-name caption and
    # the broker line sit before the two columns, so the region ends there.
    end = src.index("_left, _right = st.columns([1, 1])", start)
    return src[start:end]


def _ra_for_node(tree):
    loops = [n for n in ast.walk(tree) if isinstance(n, ast.For)
             and isinstance(n.iter, ast.Call) and isinstance(n.iter.func, ast.Name)
             and n.iter.func.id == "enumerate" and n.iter.args
             and isinstance(n.iter.args[0], ast.Name) and n.iter.args[0].id == "_sorted_recs"]
    assert len(loops) == 1
    return loops[0]


def test_risk_analysis_beta_card_has_one_act_today_check_not_the_old_reduce_exit_one():
    src, tree = _app()
    loop = _ra_for_node(tree)
    consts = [n.value for n in ast.walk(loop) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    names = {n.id for n in ast.walk(loop) if isinstance(n, ast.Name)}
    # B1: the raw, unsized `_reduce_calls` box is gone (comments may still mention it);
    # the sized cover line is the only Act Today check on the beta card.
    assert not any("_reduce_calls" in c for c in consts)
    assert not any("the SAME action" in c for c in consts)
    assert not {n for n in names if n.startswith(("_bl_deferred", "_bl_reduce_"))}
    assert "the SAME action" not in src
    # A4 C1: the beta card has no Act Today sale check (it makes no sale) and no leverage
    # side-effect block (the trim it described is gone)
    assert not any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                   and n.func.attr == "risk_analysis_beta_line" for n in ast.walk(loop))
    assert "_bl_trim" not in names and "leverage_side_effect" not in names


def test_risk_analysis_annotates_same_name_cards_and_never_drops_one():
    src, tree = _app()
    calls = _calls(tree, "standing_trim_settle", "same_name_annotations")
    assert len(calls) == 1
    region = _ra_loop_src(src)
    assert "_ra_same_name.get(_rec_i)" in region
    assert "st.caption(_ra_sn_note)" in region
    # A4 C1: the annotations read the beta-stripped list (the beta card makes no sale to pair)
    flat = " ".join(src.split())
    strip_form = "same_name_annotations( tuneup_decision.strip_beta_sale(_sorted_recs))"
    assert strip_form in flat and "same_name_annotations(_sorted_recs)" not in flat
    # annotate only: Risk Analysis never calls the dropping settle
    assert len(_calls(tree, "standing_trim_settle", "settle_same_name")) == 1   # Home's only
    sorted_at = src.index("_sorted_recs = sorted(")
    assert src.index("same_name_annotations(\n                tuneup_decision.strip_beta_sale(_sorted_recs))") > sorted_at


def test_home_tuneup_is_reassigned_from_the_settle_before_its_two_readers():
    _, tree = _app()
    settle = _calls(tree, "standing_trim_settle", "settle_same_name")[0]
    assign = [n for n in ast.walk(tree) if isinstance(n, ast.Assign)
              and any(isinstance(t, ast.Name) and t.id == "_db_tuneup" for t in n.targets)
              and isinstance(n.value, ast.Subscript)
              and isinstance(n.value.value, ast.Name) and n.value.value.id == "_db_tuneup_sn"]
    assert len(assign) == 1 and assign[0].lineno > settle.lineno
    count = [n for n in ast.walk(tree) if isinstance(n, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == "_tuneup_n" for t in n.targets)]
    loop = [n for n in ast.walk(tree) if isinstance(n, ast.For)
            and isinstance(n.target, ast.Name) and n.target.id == "_tu"
            and isinstance(n.iter, ast.Name) and n.iter.id == "_db_tuneup"]
    assert count and loop
    assert all(assign[0].lineno < c.lineno for c in count)
    assert all(assign[0].lineno < l.lineno for l in loop)

"""W1 C2: sell-card wording only (batch W1, owner-approved 2026-12-18).

SubShareBetaTrimOvershoot, TuneupAdviceLiterals, BetaTrimBoughtTodayWording,
RiskOffCoverUnknownWording + SameNameNoteWording (a), (b), TuneupBesideConditionalNote.
No decision changes: every test pins a sentence, or pins that a state / size did NOT change.
"""
import json
from pathlib import Path

import pytest

from stock_analyzer import act_sell_cover as asc
from stock_analyzer import held_trim_owner as hto
from stock_analyzer import risk_advisor
from stock_analyzer import standing_trim_settle as sts
from stock_analyzer import tuneup_cover as tc
from stock_analyzer.constants import (
    DRAWDOWN_CONTRIB_MAX,
    SHARPE_DRAG_MIN_WEIGHT_PCT,
    SHARPE_DRAG_RELATIVE_MAX,
)
from tests.conftest import find_rec, make_risk_advisor_inputs
from tests.test_beta_trim_pick import _bought_today, _rec, _row as _pick_row
from tests.test_beta_trim_size_parity import GRID, _PV, _beta_rec, _row

pytestmark = pytest.mark.fast


# -- SubShareBetaTrimOvershoot ------------------------------------------------------------

@pytest.mark.parametrize("case", ["sub_share_position_known_shares", "shares_unknown_sub_share"])
def test_a_sub_share_capped_trim_says_so_and_drops_trimming_further_when_already_at_target(case):
    rec = _beta_rec(case)
    txt = rec["recommendation"]
    assert rec["trim_shares"] == 0
    assert "under one whole share" in txt
    assert "Trimming further" not in txt                       # shown beta is already <= the 1.3 target
    new_beta = rec["beta_levers"]["trim"]["new_beta_after"]
    assert new_beta <= rec["beta_levers"]["target"]
    assert rec["beta_levers"]["trim"]["reaches_target"] is False      # the sizing itself is unchanged


def test_a_sub_share_trim_still_above_target_keeps_trimming_further():
    rec = risk_advisor.build_risk_advisor_recommendations(
        *make_risk_advisor_inputs([_row(20000.0, 1)], beta=1.4, portfolio_value=_PV))
    rec = find_rec(rec, "beta")
    txt = rec["recommendation"]
    assert rec["trim_shares"] == 0 and "under one whole share" in txt
    assert rec["beta_levers"]["trim"]["new_beta_after"] > rec["beta_levers"]["target"]
    assert "Trimming further into **HIGH**" in txt


def test_a_whole_share_capped_trim_is_not_called_sub_share():
    txt = _beta_rec("one_share_over_the_cap")["recommendation"]
    assert "under one whole share" not in txt and "Trimming further" in txt
    assert "under one whole share" not in _beta_rec("no_price_capped_by_weight")["recommendation"]


def test_the_golden_sub_share_cases_are_pinned_to_the_new_text():
    golden = json.loads((Path(__file__).parent / "fixtures" / "beta_trim_parity_golden.json")
                        .read_text(encoding="utf-8"))
    for case in ("sub_share_position_known_shares", "shares_unknown_sub_share"):
        assert case in GRID
        assert "under one whole share" in golden[case]["recommendation"]
        assert "Trimming further" not in golden[case]["recommendation"]


# -- TuneupAdviceLiterals -----------------------------------------------------------------

def _advice_recs():
    return risk_advisor.build_risk_advisor_recommendations(*make_risk_advisor_inputs(
        [{"ticker": "AAA", "sharpe": -1.0, "weight": 20.0, "max_drawdown": -30.0, "var_95": -3.0}],
        sharpe=0.2, ann_volatility=40.0, max_drawdown=-30.0))


# A4 C2 (F-363): the sharpe / volatility / drawdown / tail cards state one decision, which is
# `risk_card_decision`'s (pinned in tests/test_risk_card_decision.py); the advisor's own advice
# fields are "" on them. These replace the TuneupAdviceLiterals pins on the removed text.

def test_the_metric_cards_carry_no_advice_text_from_the_advisor():
    recs = _advice_recs()
    for typ in ("sharpe", "volatility", "drawdown"):
        rec = find_rec(recs, typ)
        for field in ("recommendation", "expected_outcome", "institutional_lens"):
            assert rec[field] == "", (typ, field)


def test_the_metric_cards_drop_the_removed_literals_from_every_text_field():
    recs = _advice_recs()
    for typ in ("sharpe", "volatility", "drawdown"):
        rec = find_rec(recs, typ)
        txt = " ".join(str(rec[f]) for f in ("problem", "root_cause", "recommendation",
                                             "expected_outcome", "institutional_lens"))
        for gone in ("historically delivers", "panic-selling", "asymmetric math",
                     "justify their place", "usual lever", "consider tightening",
                     "semiconductor-heavy", "Review individual position drawdowns"):
            assert gone not in txt, (typ, gone)


def test_the_sharpe_root_cause_states_its_criterion_from_constants():
    txt = find_rec(_advice_recs(), "sharpe")["root_cause"]
    assert f"{SHARPE_DRAG_RELATIVE_MAX:g}×" in txt
    assert f"{SHARPE_DRAG_MIN_WEIGHT_PCT:.0f}%" in txt


def test_the_drawdown_root_cause_fallback_states_its_criterion_from_constants():
    recs = risk_advisor.build_risk_advisor_recommendations(*make_risk_advisor_inputs(
        [{"ticker": "AAA", "sharpe": 1.0, "weight": 20.0, "max_drawdown": -5.0, "var_95": -3.0}],
        sharpe=0.2, ann_volatility=40.0, max_drawdown=-30.0))
    assert (find_rec(recs, "drawdown")["root_cause"]
            == f"No holding's own 6-month max drawdown is deeper than "
               f"{abs(DRAWDOWN_CONTRIB_MAX):.0f}%.")


def test_the_tail_card_carries_no_root_cause_or_advice_text():
    recs = risk_advisor.build_risk_advisor_recommendations(*make_risk_advisor_inputs(
        [{"ticker": "AAA", "sharpe": 1.0, "weight": 20.0, "max_drawdown": -5.0, "var_95": -3.0}],
        sharpe=1.2, var_95_pct=-2.0, cvar_95_pct=-5.0))
    rec = find_rec(recs, "tail_risk")
    for field in ("root_cause", "recommendation", "expected_outcome", "institutional_lens"):
        assert rec[field] == "", field


# -- BetaTrimBoughtTodayWording -----------------------------------------------------------

def test_the_no_change_line_says_among_names_not_bought_today_and_keeps_the_add_line():
    rows = [_pick_row("JUSTABOVE", 1.39, 40.0), _pick_row("TOPE", 2.5, 12.0),
            _pick_row("LOWB", 1.0, 10.0)]
    rec = _rec(rows, 1.38, trades_df=_bought_today("TOPE"))
    txt = rec["recommendation"]
    assert [c["ticker"] for c in rec["beta_trim_excluded_recent"]] == ["TOPE"]
    assert "(the largest excess beta by weight among names not bought today)" in txt
    assert "**TOPE** ranks higher on that measure but was bought today" in txt
    assert "check back tomorrow" in txt
    assert txt.endswith("A cash-funded add of a lower-beta name is the lever that lowers it: "
                        "it dilutes the book rather than removing a source.")


def test_the_no_change_line_is_unchanged_when_nothing_was_skipped():
    rec = _rec([_pick_row("JUSTABOVE", 1.39, 40.0), _pick_row("LOWB", 1.0, 10.0)], 1.38)
    assert "(the largest excess beta by weight) moves" in rec["recommendation"]
    assert "bought today" not in rec["recommendation"]


def test_the_root_cause_clause_says_not_bought_today_only_when_a_name_was_skipped():
    rows = [_pick_row("LOWB", 1.20, 40.0), _pick_row("TOPE", 2.5, 12.0),
            _pick_row("NEXTE", 1.8, 8.0), _pick_row("A", 1.6, 20.0), _pick_row("B", 1.7, 15.0),
            _pick_row("C", 1.9, 3.0)]
    skipped = _rec(rows, 1.38, trades_df=_bought_today("TOPE"))["root_cause"]
    assert "among names not bought today that sit above your portfolio's beta." in skipped
    plain = _rec(rows, 1.38)["root_cause"]
    assert "bought today" not in plain


# -- RiskOffCoverUnknownWording + SameNameNoteWording (a) ----------------------------------

def _risk_off(ticker="AAA", **kw):
    return {"kind": "risk_off_derisk", "ticker": ticker, "directive": "x", **kw}


def test_a_risk_off_entry_carries_the_label_but_its_state_is_unchanged():
    entry = asc.item_covers(_risk_off(trim_shares=50))["AAA"]
    assert entry["risk_off"] is True and entry["exit"] is False and entry["shares"] is None
    assert asc.cover_state(entry, 3) == asc.STATE_UNKNOWN          # never a cover (owner Q2)
    assert asc.cover_state(entry, 0) == asc.STATE_COVERED
    assert asc.cover_state({"exit": False, "shares": None}, 3) == asc.STATE_UNKNOWN


def test_the_risk_off_label_survives_a_merge_only_while_every_countless_sell_is_risk_off():
    only = asc.sell_cover_summary([_risk_off(), _risk_off()], [])
    assert only["AAA"].get("risk_off") is True
    sized = asc.sell_cover_summary([_risk_off()], [
        {"icon": "x", "ticker": "AAA", "action": {"type": "TRIM_TO_TARGET", "trim_shares": 2}}])
    assert sized["AAA"] == {"exit": False, "shares": 2}
    mixed = asc.sell_cover_summary([_risk_off(), {"kind": "sell_signal", "ticker": "AAA",
                                                  "directive": "x"}], [])
    assert "risk_off" not in mixed["AAA"] and mixed["AAA"]["shares"] is None
    exit_ = asc.sell_cover_summary([_risk_off(), {"kind": "stop_breach", "ticker": "AAA",
                                                  "directive": "x"}], [])
    assert exit_["AAA"] == {"exit": True, "shares": None}


def test_the_risk_off_unknown_note_says_why_and_a_genuine_unknown_keeps_its_text():
    ro = {"exit": False, "shares": None, "risk_off": True}
    t = asc.cover_note(asc.STATE_UNKNOWN, "aaa", "beta trim", entry=ro)
    assert t.startswith("🏠 Today's Act Today de-risk trim on AAA "
                        "isn't counted against this beta trim. Do that first; ")
    assert "couldn't be compared" not in t
    plain = asc.cover_note(asc.STATE_UNKNOWN, "AAA", "row", entry={"exit": False, "shares": None})
    assert "couldn't be compared" in plain
    assert "couldn't be compared" in asc.cover_note(asc.STATE_UNKNOWN, "AAA", "row")
    for bad in ("$", "**", "<", ">"):
        assert bad not in t
    assert not any(ch.isdigit() for ch in t)                       # no share count (unmasked text)
    # a partial state never takes the risk-off wording
    assert "fewer shares" in asc.cover_note(asc.STATE_PARTIAL, "AAA", "row", entry=ro)


def test_every_caller_words_a_risk_off_cover_and_keeps_the_state():
    cover = asc.sell_cover_summary([_risk_off()], [])
    d = hto.tuneup_single_name_disposition("AAA", cover, {}, 19.0, 8, 100, 5)
    assert d["state"] == "unknown" and "de-risk trim on AAA" in d["text"]
    line = hto.risk_analysis_single_name_line("AAA", cover, {}, 19.0, 8, 100, 5)
    assert line["state"] == "unknown" and "de-risk trim on AAA" in line["text"]
    row = hto.rebalancer_trim_disposition("AAA", cover, True, {}, "x", 5)
    assert row["state"] == "unknown" and "de-risk trim on AAA" in row["text"]
    assert "this row" in row["text"]
    card = {"type": "single_name_concentration", "subject": "AAA", "trim_shares": 5}
    out = hto.reconcile_tuneup([card], {}, cover)["cards"][0]
    assert "de-risk trim on AAA" in out["act_cover_note"]
    deferred = {"AAA": {"text": "t", "card": card}}
    out = hto.reconcile_tuneup([], deferred, cover)["cards"][0]
    assert "de-risk trim on AAA" in out["act_cover_note"]
    beta = {"type": "beta", "subject": "AAA", "trim_shares": 5, "tickers": ["AAA"]}
    out = tc.reconcile_trim_drivers([beta], cover)["cards"][0]
    assert "de-risk trim on AAA" in out["act_cover_note"] and "beta trim" in out["act_cover_note"]
    ra = sts.risk_analysis_beta_line("AAA", cover, 5)
    assert ra["state"] == "unknown" and "de-risk trim on AAA" in ra["text"]
    # a genuinely unreadable size keeps the old text
    plain = {"AAA": {"exit": False, "shares": None}}
    assert "couldn't be compared" in hto.tuneup_single_name_disposition(
        "AAA", plain, {}, 19.0, 8, 100, 5)["text"]
    assert "couldn't be compared" in sts.risk_analysis_beta_line("AAA", plain, 5)["text"]


# -- SameNameNoteWording (b) --------------------------------------------------------------

def _raw_beta(trim_shares, subject="AAA"):
    return {"type": "beta", "subject": subject, "trim_shares": trim_shares}


def _raw_sn(trim_shares, subject="AAA"):
    return {"type": "single_name_concentration", "subject": subject, "trim_shares": trim_shares}


def test_a_zero_share_beta_card_says_it_sizes_no_trim_and_points_at_the_other_trim():
    ann = sts.same_name_annotations([_raw_beta(0), _raw_sn(5)])
    assert list(ann) == [0]
    t = ann[0]
    assert "sizes no trim on AAA today" in t and "one to follow" in t
    assert "one sale, not two" not in t and "follow the larger" not in t


def test_a_zero_share_ceiling_card_says_it_sizes_no_trim_and_points_at_the_beta_trim():
    ann = sts.same_name_annotations([_raw_sn(0), _raw_beta(5)])
    assert list(ann) == [0]
    t = ann[0]
    assert "single-name size-limit card sizes no trim on AAA today" in t
    assert "the beta card's trim is the one to follow" in t
    assert "one sale, not two" not in t


def test_both_zero_says_neither_sizes_a_trade_and_non_zero_pairs_keep_the_old_text():
    ann = sts.same_name_annotations([_raw_beta(0), _raw_sn(0)])
    assert list(ann) == [0] and "Neither" in ann[0] and "one sale, not two" not in ann[0]
    for b, c in ((5, 8), (8, 5), (6, 6)):
        for t in sts.same_name_annotations([_raw_beta(b), _raw_sn(c)]).values():
            assert "one sale, not two" in t and "follow the larger one" in t
    for t in (list(sts.same_name_annotations([_raw_beta(0), _raw_sn(5)]).values())
              + list(sts.same_name_annotations([_raw_sn(0), _raw_beta(5)]).values())):
        assert "$" not in t and "**" not in t and not any(ch.isdigit() for ch in t)


# -- TuneupBesideConditionalNote ----------------------------------------------------------

def _cond_item(ticker="AAA"):
    return {"kind": "deterioration_trim", "ticker": ticker, "directive": "x",
            "trim_shares": 2, "action": {"report_conditional": True}}


def test_conditional_trim_tickers_reads_only_the_maybe_items_of_a_live_view():
    view = {"state": "ok", "active": [_cond_item("aaa"), _risk_off("BBB")]}
    assert asc.conditional_trim_tickers(view) == frozenset({"AAA"})
    assert asc.conditional_trim_tickers({"state": "offline"}) is None
    assert asc.conditional_trim_tickers(None) is None
    assert asc.conditional_trim_tickers({"active": "junk"}) == frozenset()
    # it is still never a sale: the cover map does not carry it
    assert asc.view_sell_cover(view) == {"BBB": {"exit": False, "shares": None, "risk_off": True}}


def test_a_definite_ceiling_card_beside_a_conditional_trim_names_it_and_keeps_its_state():
    card = {"type": "single_name_concentration", "subject": "AAA", "trim_shares": 5}
    cond = frozenset({"AAA"})
    out = hto.reconcile_tuneup([card], {}, {}, conditional=cond)["cards"][0]
    assert "conditional trim on AAA" in out["act_cover_note"]
    assert "hasn't reported yet" in out["act_cover_note"] and "isn't counted" in out["act_cover_note"]
    assert "act_cover_note" not in card                                  # input not mutated
    # no conditional trim on the name / no set: the card is returned as it was
    assert hto.reconcile_tuneup([card], {}, {}, conditional=frozenset({"BBB"}))["cards"] == [card]
    assert hto.reconcile_tuneup([card], {}, {})["cards"] == [card]
    # beside a partial Act sale: both lines, the cover note first
    cover = {"AAA": {"exit": False, "shares": 2}}
    both = hto.reconcile_tuneup([card], {}, cover, conditional=cond)["cards"][0]["act_cover_note"]
    assert both.index("fewer shares") < both.index("conditional trim")
    # a covering Act sale still drops the card (the conditional line is not a cover)
    full = {"AAA": {"exit": True, "shares": None}}
    assert hto.reconcile_tuneup([card], {}, full, conditional=cond)["cards"] == []
    # a deferred card restored beside the conditional trim names it too
    dfd = {"AAA": {"text": "t", "card": card}}
    restored = hto.reconcile_tuneup([], dfd, {}, conditional=cond)["cards"][0]
    assert "conditional trim on AAA" in restored["act_cover_note"]


# -- SameNameNoteWording (b): Home's drop notes -------------------------------------------

def _dropped_notes(beta_need, sn_need):
    from tests.test_standing_trim_settle import _beta, _sn
    return sts.settle_same_name([_beta(trim_shares=beta_need), _sn(trim_shares=sn_need)])["notes"]


def test_a_zero_share_dropped_beta_card_says_it_sizes_no_trim():
    (note,) = _dropped_notes(0, 5)
    assert "beta card sizes no trim on AAA today" in note and "one to follow" in note
    assert "one sale, not two" not in note and "covered" not in note
    assert "returns if beta is still high" in note


def test_a_zero_share_dropped_ceiling_card_says_it_sizes_no_trim():
    (note,) = _dropped_notes(5, 0)
    assert "single-name size-limit card sizes no trim on AAA today" in note
    assert "beta card's trim is the one to follow" in note
    assert "one sale, not two" not in note and "returns if AAA is still over the limit" in note


def test_both_zero_drop_note_says_neither_sizes_a_trade():
    (note,) = _dropped_notes(0, 0)
    assert "Neither" in note and "one sale, not two" not in note


def test_non_zero_drop_notes_keep_the_covered_wording():
    (a,) = _dropped_notes(5, 8)               # beta is the smaller: dropped
    assert "covered by the single-name size-limit card: one sale, not two" in a
    (b,) = _dropped_notes(8, 5)               # ceiling is the smaller: dropped
    assert "covered by the beta card's larger trim: one sale, not two" in b
    for t in (a, b) + tuple(_dropped_notes(0, 5)) + tuple(_dropped_notes(5, 0)):
        assert "$" not in t and "**" not in t and not any(ch.isdigit() for ch in t)

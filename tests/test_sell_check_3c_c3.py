"""Sell-check batch 3C, chunk C3: 🔗 Risk Analysis and 📡 Signals while portfolio risk is
unmeasured (docs/plans/sell-check-unread-3c.md, "C3" + "Exact wording").

Pure decisions (`watchlist_offline.risk_dashboard_banner`, `risk_action_plan_view`,
`steady_card_caption`, `signals_sector_recs`) are tested for real; app.py is never imported,
so the wiring is pinned by AST / source. No network, no DB.
"""
from __future__ import annotations

import ast
import pathlib

import pytest

from stock_analyzer import risk_window, watchlist_offline as wo
from stock_analyzer import sector_trigger_text as stt
from tests._ast_cache import shared_tree, source_segment

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = (ROOT / "app.py").read_text(encoding="utf-8")

# `reason` / `n_returns` / `weight_pct` are the keys risk_window.book_returns emits
UNMEASURED = {"state": "unmeasured",
              "left_out": [{"ticker": "ANT", "reason": "short_history", "n_returns": 9,
                            "weight_pct": 14.2}],
              "unmeasured_pct": 14.2, "max_unmeasured_pct": 10.0}
FULL = {"state": "full", "left_out": [], "unmeasured_pct": 0.0, "max_unmeasured_pct": 10.0}

LAST_FAILED = " — the last computation attempt failed. Re-check after revisiting 🏠 Home."
OPEN_HOME = ". Open the 🏠 Home page once to load them, then re-check."
TODAY_HEAD = ("⚠ **Portfolio Risk Dashboard unavailable** — risk metrics "
              "(beta, volatility, Sharpe/Sortino, VaR, drawdown), the "
              "Market-Risk Posture gauge, Cross-Asset Pulse, and the Beta "
              "Contribution chart could not be computed this session")


def _sector(priority="HIGH", sector="Technology"):
    return {"type": "sector_concentration", "priority": priority, "sector": sector,
            "title": "t", "problem": "p", "recommendation": "r"}


def _single():
    return {"type": "single_name_concentration", "priority": "MEDIUM", "title": "t",
            "problem": "p", "recommendation": "r"}


def _unclassified():
    # exactly the keys concentration_recs.build gives it: no "institutional_lens"
    return {"priority": "LOW", "type": "unclassified_holdings", "title": "31.0% Unclassified",
            "problem": "**31.0%** has no sector.", "recommendation": "Needs a mapping."}


# ═════════════════════════ risk_dashboard_banner ═════════════════════════════════════
def test_banner_unmeasured_uses_the_coverage_note_and_hides_the_live_note():
    b = wo.risk_dashboard_banner("offline", UNMEASURED)
    note = risk_window.coverage_note(UNMEASURED)
    assert note.startswith("Portfolio risk can't be measured")
    assert b["show_live_note"] is False
    assert b["text"] == (
        "⚠ **Portfolio Risk Dashboard not shown** — " + note + " The risk metrics (beta, "
        "volatility, Sharpe/Sortino, VaR, drawdown), the Market-Risk Posture gauge, "
        "Cross-Asset Pulse and the Beta Contribution chart need the whole book measured, "
        "so they aren't shown while it can't be. Sector and single-name size checks don't "
        "need them and still run.")
    assert "last computation attempt failed" not in b["text"]


def test_banner_unmeasured_with_a_note_that_lacks_the_opener_says_the_generic_line(monkeypatch):
    # a coverage_note that does not open with "Portfolio risk can't be measured" (its generic
    # "measured without some holdings" fallback) would contradict the banner: it is dropped
    monkeypatch.setattr(wo.risk_window, "coverage_note",
                        lambda cov: "Portfolio risk was measured without some holdings.")
    b = wo.risk_dashboard_banner("offline", UNMEASURED)
    assert "— Portfolio risk can't be measured right now. The risk metrics" in b["text"]
    assert "measured without some holdings" not in b["text"]
    assert b["show_live_note"] is False
    monkeypatch.setattr(wo.risk_window, "coverage_note", lambda cov: None)
    assert "— Portfolio risk can't be measured right now. The risk metrics" in \
        wo.risk_dashboard_banner("offline", UNMEASURED)["text"]


def test_plan_note_with_a_note_that_lacks_the_opener_says_the_generic_line(monkeypatch):
    monkeypatch.setattr(wo.risk_window, "coverage_note",
                        lambda cov: "Portfolio risk was measured without some holdings.")
    v = wo.risk_action_plan_view(None, [_sector()], UNMEASURED)
    assert v["note"].startswith("Only the size-limit checks are shown: Portfolio risk can't "
                                "be measured right now. The beta, Sharpe")


def test_banner_failed_keeps_todays_wording_exactly():
    for cov in (None, FULL, {"state": "partial"}, "garbage"):
        b = wo.risk_dashboard_banner("offline", cov)
        assert b == {"text": TODAY_HEAD + LAST_FAILED, "show_live_note": True}


def test_banner_missing_keeps_todays_wording_exactly():
    for cov in (None, FULL):
        b = wo.risk_dashboard_banner("missing", cov)
        assert b == {"text": TODAY_HEAD + OPEN_HOME, "show_live_note": True}


def test_banner_never_raises_and_has_no_dollar_sign():
    for state in ("missing", "offline", "ready", None, 3):
        for cov in (None, FULL, UNMEASURED, [], "x", {"state": "unmeasured", "left_out": 5}):
            b = wo.risk_dashboard_banner(state, cov)
            assert set(b) == {"text", "show_live_note"} and "$" not in b["text"]


# ═════════════════════════ risk_action_plan_view ═════════════════════════════════════
def test_plan_full_list_is_unchanged_with_no_note():
    full = [_sector(), _single()]
    v = wo.risk_action_plan_view(full, [_sector()], UNMEASURED)
    assert v == {"recs": full, "note": None}
    assert v["recs"] is full


def test_plan_full_empty_list_stays_an_empty_list_with_no_note():
    assert wo.risk_action_plan_view([], [_sector()], FULL) == {"recs": [], "note": None}


def test_plan_partial_unmeasured_shows_the_size_limit_cards_and_the_reason():
    conc = [_sector(), _single()]
    v = wo.risk_action_plan_view(None, conc, UNMEASURED)
    assert v["recs"] is conc
    from stock_analyzer.concentration_recs import coverage_reason
    # RaPlanNoteDoubleColon: the coverage note's opener is dropped, one lead-in colon
    assert v["note"] == (
        "Only the size-limit checks are shown because portfolio risk can't be measured: "
        + coverage_reason(risk_window.coverage_note(UNMEASURED))
        + " The beta, Sharpe, volatility, drawdown and tail-risk cards need the whole book "
        "measured.")
    assert ": Portfolio risk can't be measured" not in v["note"]
    assert NO_CARD not in v["note"]      # there are cards, so no "no card" sentence


def test_plan_partial_build_failed_wording():
    conc = [_single()]
    for cov in (None, FULL):
        v = wo.risk_action_plan_view(None, conc, cov)
        assert v["recs"] is conc
        assert v["note"] == (
            "Only the size-limit checks are shown: the portfolio risk metrics couldn't be "
            "computed in 🏠 Home's last build. Revisit 🏠 Home to retry the beta, Sharpe, "
            "volatility, drawdown and tail-risk cards.")


def test_plan_note_never_prints_the_double_colon_for_any_unmeasured_note(monkeypatch):
    # RaPlanNoteDoubleColon: both real openers ("... measured:" and "... measured yet:")
    for note, reason in (
        ("Portfolio risk can't be measured: ANT (14.3% of the book: 9 days) leaves out x.",
         "ANT (14.3% of the book: 9 days) leaves out x."),
        ("Portfolio risk can't be measured yet: not enough price history across the book.",
         "not enough price history across the book."),
    ):
        monkeypatch.setattr(wo.risk_window, "coverage_note", lambda cov, _n=note: _n)
        v = wo.risk_action_plan_view(None, [_sector()], UNMEASURED)
        assert v["note"] == (
            "Only the size-limit checks are shown because portfolio risk can't be measured"
            f": {reason} The beta, Sharpe, volatility, drawdown and tail-risk cards need "
            "the whole book measured.")
        assert ": Portfolio risk can't be measured" not in v["note"]
        assert "measured:" not in v["note"].split(": ", 1)[1].split("(")[0]


def test_plan_dashboard_banner_keeps_its_em_dash_and_the_full_coverage_note():
    # the banner is deliberately unchanged: "— {coverage_note}", not the plan's lead-in
    b = wo.risk_dashboard_banner("offline", UNMEASURED)["text"]
    assert b.startswith("⚠ **Portfolio Risk Dashboard not shown** — "
                        + risk_window.coverage_note(UNMEASURED))


NO_CARD = (" The size-limit checks raised no sector trim or single-name card here. A large holding "
           "with a low score is flagged on 🏠 Home's Brief instead.")


def test_plan_without_a_sector_or_single_name_card_says_so_without_an_all_clear():
    # a large low-scored name gives conc == [] (concentration_recs drops it; the Brief's weak
    # large-position card handles it), so "nothing is over" would be a false negative
    assert wo.PLAN_NO_CARD_SENTENCE == NO_CARD
    for conc in ([], [_unclassified()]):
        for cov in (UNMEASURED, None):
            v = wo.risk_action_plan_view(None, conc, cov)
            assert v["recs"] == conc
            assert v["note"].startswith("Only the size-limit checks are shown")
            assert v["note"].endswith(NO_CARD)


def test_plan_note_never_claims_nothing_is_over_the_limit():
    for conc in ([], [_unclassified()], [_sector()], [_single()], None):
        for cov in (UNMEASURED, None, FULL):
            note = wo.risk_action_plan_view(None, conc, cov)["note"]
            assert "No sector is at" not in note and "no single name is at" not in note


def _ok_sector(sector="Technology"):
    # RiskAdvisorElevatedVsRoom: a checked book always carries its sector rec; the OK one is
    # "No Sector Trim", which is not a card for this sentence's purpose.
    return {"type": "sector_concentration", "priority": "OK", "sector": sector,
            "sector_band": "under_cap", "title": "t", "problem": "", "recommendation": "r"}


def test_plan_with_only_the_ok_sector_rec_still_says_no_card_and_renders():
    for conc in ([_ok_sector()], [_ok_sector(), _unclassified()]):
        v = wo.risk_action_plan_view(None, conc, UNMEASURED)
        assert v["recs"] == conc
        assert v["note"].endswith(NO_CARD)
    # a band (MEDIUM, at_cap) rec is a card: no sentence
    band = dict(_sector("MEDIUM"), sector_band="at_cap")
    assert NO_CARD not in wo.risk_action_plan_view(None, [band], UNMEASURED)["note"]
    assert NO_CARD not in wo.risk_action_plan_view(None, [_ok_sector(), _single()], None)["note"]


def test_plan_breach_present_never_says_the_no_card_sentence():
    for conc in ([_sector()], [_single()], [_unclassified(), _sector("MEDIUM")]):
        assert NO_CARD not in wo.risk_action_plan_view(None, conc, UNMEASURED)["note"]


def test_well_managed_help_constant_is_the_agreed_text():
    assert wo.PLAN_WELL_MANAGED_HELP_SIZE_ONLY == (
        "Size-limit checks only: beta, Sharpe, volatility, drawdown and tail risk weren't "
        "checked")


def test_plan_both_none_is_todays_unavailable_wording_with_no_recs():
    for cov in (None, UNMEASURED, FULL):
        v = wo.risk_action_plan_view(None, None, cov)
        assert v == {"recs": None, "note": (
            "⚠️ Risk Action Plan unavailable this session (couldn't compute portfolio risk "
            "metrics) — revisit 🏠 Home to rebuild the Brief.")}


def test_plan_view_never_raises_on_garbage_and_has_no_dollar_sign():
    for full in (None, [], [_sector()], "x", 5):
        for conc in (None, [], [_single()], "x", [None, 3], 7):
            for cov in (None, FULL, UNMEASURED, "x", {"state": "unmeasured", "left_out": 5}):
                v = wo.risk_action_plan_view(full, conc, cov)
                assert set(v) == {"recs", "note"}
                assert v["note"] is None or "$" not in v["note"]


# ═════════════════════════ steady_card_caption (the KeyError) ════════════════════════
def test_steady_caption_for_an_unclassified_rec_without_a_lens_does_not_raise():
    rec = _unclassified()
    assert "institutional_lens" not in rec
    cap = wo.steady_card_caption(rec)
    assert cap == "Needs a mapping."          # falls back to the rec's own recommendation


def test_steady_caption_prefers_the_lens_when_there_is_one():
    assert wo.steady_card_caption({"institutional_lens": "lens", "recommendation": "r"}) == "lens"


def test_steady_caption_is_none_when_there_is_nothing_to_show():
    for rec in ({}, {"institutional_lens": None}, {"institutional_lens": ""}, None, "x"):
        assert wo.steady_card_caption(rec) is None


def test_action_plan_steady_expander_reads_the_lens_with_the_pure_helper_not_a_subscript():
    tree = shared_tree(ROOT / "app.py")
    ra = [n for n in ast.walk(tree) if isinstance(n, ast.If)
          and "_ra_plan_recs" in ast.unparse(n.test)]
    assert ra, "the Risk Action Plan branch on _ra_plan_recs must exist"
    src = source_segment(_APP, ra[0])
    assert "steady_card_caption(_rec)" in src
    # no caption call may index the rec's lens: that raised KeyError on the unclassified rec
    for c in ast.walk(ra[0]):
        if isinstance(c, ast.Call) and getattr(c.func, "attr", None) == "caption":
            for a in c.args:
                assert not (isinstance(a, ast.Subscript) and isinstance(a.slice, ast.Constant)
                            and a.slice.value == "institutional_lens"), ast.unparse(c)


def test_no_caption_indexes_the_rec_lens_anywhere_in_app():
    assert 'st.caption(_rec["institutional_lens"])' not in _APP


# ═════════════════════════ signals_sector_recs ═══════════════════════════════════════
def test_signals_uses_the_full_list_when_it_exists_even_if_empty():
    assert wo.signals_sector_recs([], [_sector()]) == []
    full = [_sector("MEDIUM")]
    assert wo.signals_sector_recs(full, [_sector()]) is full


def test_signals_falls_back_to_the_concentration_list_when_full_is_none():
    conc = [_sector()]
    assert wo.signals_sector_recs(None, conc) is conc
    assert wo.signals_sector_recs(None, []) == []
    assert wo.signals_sector_recs(None, None) is None


def test_signals_card_while_unmeasured_follows_home_not_unchecked():
    rec = {"sector": "Technology", "current_pct": 37.0, "current_pct_raw": 37.0}
    hard = wo.signals_sector_recs(None, [_sector("HIGH", "Technology")])
    assert stt.card_state(rec, hard)["band"] == "trim"
    assert stt.card_state(rec, hard)["pointer"] == "See 🏠 Today's Brief"
    band = wo.signals_sector_recs(None, [dict(_sector("MEDIUM", "Technology"),
                                              sector_band="at_cap")])
    assert stt.card_state(rec, band) == {"band": "at_cap", "show_size": False, "pointer": None}
    nothing = wo.signals_sector_recs(None, [])
    assert stt.card_state(rec, nothing)["band"] == "unchecked"
    both_none = wo.signals_sector_recs(None, None)
    assert stt.card_state(rec, both_none)["band"] == "unchecked"


def test_at_cap_card_is_in_a_plan_that_shows_it():
    # The Signals at-cap card is never a dead end: the same conc list is the plan's recs.
    conc = [dict(_sector("MEDIUM", "Technology"), sector_band="at_cap")]
    assert wo.risk_action_plan_view(None, conc, UNMEASURED)["recs"] == conc


# ═════════════════════════ app.py wiring (AST / source) ══════════════════════════════
def _calls(tree, callee):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and getattr(n.func, "attr", getattr(n.func, "id", None)) == callee]


def test_signals_reads_the_concentration_cache_through_get_or_offline():
    tree = shared_tree(ROOT / "app.py")
    reads = [c for c in _calls(tree, "_get_or_offline")
             if len(c.args) == 2 and ast.unparse(c.args[0]) == "st.session_state"
             and isinstance(c.args[1], ast.Constant)
             and c.args[1].value == "_concentration_recs_cache"]
    # one Signals read (sector card) + one Risk Analysis read (the Action Plan) + Home's own
    assert len(reads) >= 2
    sig = [c for c in _calls(tree, "card_state")]
    assert len(sig) == 1
    assert ast.unparse(sig[0].args[1]) == "_sec_risk_recs"
    assign = [n for n in ast.walk(tree) if isinstance(n, ast.Assign)
              and any(isinstance(t, ast.Name) and t.id == "_sec_risk_recs" for t in n.targets)]
    assert len(assign) == 1
    val = ast.unparse(assign[0].value)
    assert "signals_sector_recs(" in val
    assert "_risk_advisor_recs_cache" in val and "_concentration_recs_cache" in val
    assert "_get_or_offline" in val


def test_action_plan_reads_the_concentration_cache_through_get_or_offline():
    tree = shared_tree(ROOT / "app.py")
    views = _calls(tree, "risk_action_plan_view")
    assert len(views) == 1
    args = [ast.unparse(a) for a in views[0].args]
    assert args[0] == "_risk_advisor_recs_raw"
    assert args[1] == "_get_or_offline(st.session_state, '_concentration_recs_cache')"


def test_banner_is_decided_by_the_module_and_its_text_rendered_as_a_warning():
    tree = shared_tree(ROOT / "app.py")
    banners = _calls(tree, "risk_dashboard_banner")
    assert len(banners) == 1
    assert ast.unparse(banners[0].args[0]) == "_coord_cache_state('_port_risk_cache')"
    assert "_ra_banner['text']" in _unparse_all_calls(tree, "warning")
    assert "_ra_banner['show_live_note']" in ast.unparse(tree)


def _unparse_all_calls(tree, callee):
    return " ".join(ast.unparse(c) for c in _calls(tree, callee))


def test_the_failed_wording_lives_only_in_the_module():
    assert "the last computation attempt failed" not in _APP
    mod = (ROOT / "stock_analyzer" / "watchlist_offline.py").read_text(encoding="utf-8")
    assert mod.count("the last computation attempt failed") == 1


def test_the_plan_unavailable_wording_lives_only_in_the_module():
    assert "Risk Action Plan unavailable this session" not in _APP


# ═════════════════════ plan card: unscored note, size-only mode (AST / source) ═══════════
def _plan_if():
    tree = shared_tree(ROOT / "app.py")
    ra = [n for n in ast.walk(tree) if isinstance(n, ast.If)
          and "_ra_plan_recs" in ast.unparse(n.test)]
    assert ra
    return ra[0]


def test_plan_card_renders_trim_unscored_note_as_a_str_guarded_caption():
    node = _plan_if()
    guards = [n for n in ast.walk(node) if isinstance(n, ast.If)
              and "sector_concentration" in ast.unparse(n.test)]
    assert guards, "the plan card must branch on the sector_concentration type"
    body = " ".join(ast.unparse(g) for g in guards)
    assert "_rec.get('trim_unscored_note')" in body
    assert "isinstance(_ra_tu_note, str)" in body
    assert "st.caption(_ra_tu_note)" in body
    # pinned to the plan block, not Home's _render_act_card
    assert "trim_unscored_note" in source_segment(_APP, node)


def test_plan_card_adds_no_constant_comparison_for_the_note():
    node = _plan_if()
    guards = [n for n in ast.walk(node) if isinstance(n, ast.If)
              and "sector_concentration" in ast.unparse(n.test)]
    assert guards
    for g in guards:
        for c in ast.walk(g):
            if isinstance(c, ast.Compare):
                assert not any(isinstance(x, ast.Name) and x.id.isupper() for x in ast.walk(c))


def test_beta_target_expander_is_skipped_in_size_limit_only_mode():
    node = _plan_if()
    exp = [n for n in ast.walk(node) if isinstance(n, ast.With)
           and "Why portfolio beta target" in ast.unparse(n.items[0])]
    assert len(exp) == 1
    parents = [n for n in ast.walk(node) if isinstance(n, ast.If)
               and any(exp[0] is d for d in ast.walk(n))
               and "_ra_plan['note']" in ast.unparse(n.test)]
    assert parents and ast.unparse(parents[-1].test) == "not _ra_plan['note']"


def test_well_managed_tile_help_is_picked_from_the_module_constant():
    node = _plan_if()
    metrics = [c for c in ast.walk(node) if isinstance(c, ast.Call)
               and getattr(c.func, "attr", None) == "metric"
               and c.args and isinstance(c.args[0], ast.Name)
               and c.args[0].id == "_ra_tile_ok"]   # A4 C2: label from plan_tile_labels()
    assert len(metrics) == 1
    help_src = ast.unparse([k for k in metrics[0].keywords if k.arg == "help"][0].value)
    assert help_src.startswith("watchlist_offline.PLAN_WELL_MANAGED_HELP_SIZE_ONLY if "
                               "_ra_plan['note'] else")

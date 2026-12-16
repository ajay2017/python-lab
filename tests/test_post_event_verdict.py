"""PostEventAuto C2 (docs/plans/post-event-auto.md): the Post-Event tab decision.

`stock_analyzer.post_event_verdict.decide` is the one place the tab decides
whether to name a Beat / In-Line / Missed outcome. Owner 2026-12-15 (option E):
FRED publishes the result, never the forecast, so a verdict exists only against a
consensus the owner types, only when FRED's actual is this release's period, and
never for FOMC. These tests pin the decision, the wording's stated basis, the
verbs of build_post_event_analysis (owner Q3), the `_SCENARIOS` texts, and the
app.py wiring. Band edges are read from constants.py, never hardcoded here.
"""
import ast
import re
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import constants as C
from tests._ast_cache import parse_file_cached
from stock_analyzer import post_event_verdict as pev
from stock_analyzer.macro_playbook import (
    _SCENARIOS,
    _SCENARIO_THRESHOLDS,
    build_post_event_analysis,
)

pytestmark = pytest.mark.fast

_REPO = Path(__file__).resolve().parent.parent

NFP, CPI, GDP, FOMC = ("Non-Farm Payrolls", "CPI Inflation",
                       "GDP Advance Estimate", "FOMC Rate Decision")
_BAND = {NFP: C.MACRO_POST_NFP_BAND_K, CPI: C.MACRO_POST_CPI_BAND_PP,
         GDP: C.MACRO_POST_GDP_BAND_PP}


def _ev(name=NFP, ev_date=date(2027, 1, 8), actual="NFP Chg: +64K",
        previous="NFP Chg: +60K", actual_period="Dec 2026",
        previous_period="Nov 2026", actual_note=None):
    return {"event": name, "date": ev_date, "actual": actual, "previous": previous,
            "actual_period": actual_period, "previous_period": previous_period,
            "actual_note": actual_note, "previous_note": None}


# ── 1/2. no consensus -> no verdict ───────────────────────────────────────────

def test_nfp_no_consensus_withholds_the_verdict():
    d = pev.decide(_ev(), None, is_today=True)
    assert d["scenario"] is None
    assert d["basis"] is None
    assert d["withheld"] == "no_consensus"
    assert d["show_consensus_input"] is True
    assert d["badge"] == ""
    assert d["selector_index"] is None
    assert d["show_regime_note"] is False
    assert "can't tell a beat from a miss" in d["basis_text"]


_ACTUALS = {
    NFP: ["NFP Chg: +64K", "NFP Chg: +250K", "NFP Chg: -12K", "NFP Chg: +185K"],
    CPI: ["CPI YoY: +3.91%", "CPI YoY: +2.45%", "CPI YoY: +0.00%"],
    GDP: ["GDP QoQ Ann.: -1.6%", "GDP QoQ Ann.: +2.8%", "GDP QoQ Ann.: +0.0%"],
}


@pytest.mark.parametrize("name", list(_ACTUALS))
@pytest.mark.parametrize("is_today", [True, False])
def test_invariant_no_consensus_never_a_scenario(name, is_today):
    exp = pev.expected_period(name, date(2027, 1, 28) if name == GDP else date(2027, 1, 13))
    for actual in _ACTUALS[name]:
        d = pev.decide(_ev(name, date(2027, 1, 28) if name == GDP else date(2027, 1, 13),
                           actual=actual, actual_period=exp), None, is_today)
        assert d["scenario"] is None and d["badge"] == "" and d["selector_index"] is None
        assert d["show_regime_note"] is False


@pytest.mark.parametrize("bad", ["n/a", "", "abc"])
def test_unparseable_consensus_is_no_consensus(bad):
    d = pev.decide(_ev(), bad, True)
    assert d["scenario"] is None and d["withheld"] == "no_consensus"


# ── 3. a typed consensus -> verdict, badge, band in the text ──────────────────

_REFS = [(NFP, 165.0, True, "NFP Chg: {:+.0f}K"),
         (CPI, 3.0, False, "CPI YoY: {:+.2f}%"),
         (GDP, 2.0, True, "GDP QoQ Ann.: {:+.2f}%")]


@pytest.mark.parametrize("name,ref,hib,fmt", _REFS)
def test_typed_consensus_edges_come_from_constants(name, ref, hib, fmt):
    band = _BAND[name]
    day = date(2027, 1, 28) if name == GDP else date(2027, 1, 13)
    exp = pev.expected_period(name, day)

    def run(actual_num):
        ev = _ev(name, day, actual=fmt.format(actual_num), actual_period=exp)
        return pev.decide(ev, ref, True)

    up, down = ref + band * 2, ref - band * 2
    better, worse = (up, down) if hib else (down, up)
    assert run(better)["scenario"] == "bull"
    assert run(better)["badge"] == "🟢 Beat"
    assert run(better)["selector_index"] == 0
    assert run(worse)["scenario"] == "bear"
    assert run(worse)["badge"] == "🔴 Missed"
    assert run(worse)["selector_index"] == 2
    mid = run(ref)
    assert mid["scenario"] == "base" and mid["badge"] == "⬜ In-Line"
    assert mid["selector_index"] == 1
    assert mid["basis"] == "consensus" and mid["withheld"] is None
    assert mid["show_regime_note"] is True
    # well inside the band is still in line, on both sides
    assert run(ref + band * 0.4)["scenario"] == "base"
    assert run(ref - band * 0.4)["scenario"] == "base"


def test_nfp_exact_band_edge_is_still_in_line():
    # classify uses strict > / <, so exactly the band away is In-Line (integers: no float noise)
    band = C.MACRO_POST_NFP_BAND_K
    for actual in (165 + band, 165 - band):
        ev = _ev(actual=f"NFP Chg: {actual:+d}K")
        assert pev.decide(ev, 165.0, True)["scenario"] == "base"
    for actual in (165 + band + 1, 165 - band - 1):
        ev = _ev(actual=f"NFP Chg: {actual:+d}K")
        assert pev.decide(ev, 165.0, True)["scenario"] in ("bull", "bear")


def test_cpi_lower_than_consensus_is_the_bull_case():
    ev = _ev(CPI, date(2027, 1, 13), actual="CPI YoY: +2.00%",
             actual_period="Dec 2026")
    d = pev.decide(ev, 3.0, False)
    assert d["scenario"] == "bull" and d["selector_index"] == 0


def test_verdict_text_states_the_band_from_the_constants():
    d = pev.decide(_ev(), 0.0, True)          # 64 vs 0, band 50 -> beat
    assert d["scenario"] == "bull"
    assert f"±{C.MACRO_POST_NFP_BAND_K:g}K" in d["basis_text"]
    assert "consensus you typed" in d["basis_text"]
    assert _SCENARIOS[NFP]["bull"]["label"] in d["basis_text"]
    cpi = pev.decide(_ev(CPI, date(2027, 1, 13), actual="CPI YoY: +3.00%",
                         actual_period="Dec 2026"), 3.0, False)
    assert f"±{C.MACRO_POST_CPI_BAND_PP:g} pp" in cpi["basis_text"]
    gdp = pev.decide(_ev(GDP, date(2027, 1, 28), actual="GDP QoQ Ann.: +2.0%",
                         actual_period="Q4 2026"), 2.0, False)
    assert f"±{C.MACRO_POST_GDP_BAND_PP:g} pp" in gdp["basis_text"]


def test_band_text_formats_without_trailing_zeros():
    assert pev.band_text(NFP) == f"{C.MACRO_POST_NFP_BAND_K:g}K"
    assert pev.band_text(CPI) == "0.05 pp"
    assert pev.band_text(GDP) == "0.3 pp"
    assert pev.band_text(FOMC) is None


# ── 4. FOMC is never classified ───────────────────────────────────────────────

@pytest.mark.parametrize("consensus", [None, 0.0, 3.5, 4.25, "4.5"])
@pytest.mark.parametrize("actual", [None, "Fed Funds Rate: 4.33%", "Fed Funds Rate: 3.64%"])
def test_fomc_never_decides(consensus, actual):
    ev = _ev(FOMC, date(2026, 12, 9), actual=actual, previous="Fed Funds Rate: 3.88%",
             actual_period="Nov 2026")
    d = pev.decide(ev, consensus, True)
    assert d["scenario"] is None
    assert d["withheld"] == "fomc_unsupported"
    assert d["show_consensus_input"] is False
    assert d["change_line"] is None
    assert d["badge"] == "" and d["show_regime_note"] is False
    assert "monthly average" in d["basis_text"]


# ── 5. expected_period + period mismatch ──────────────────────────────────────

@pytest.mark.parametrize("name,day,want", [
    (NFP, date(2027, 1, 8), "Dec 2026"),
    (CPI, date(2027, 1, 13), "Dec 2026"),
    (NFP, date(2026, 12, 4), "Nov 2026"),
    (CPI, date(2026, 12, 10), "Nov 2026"),
    ("PPI Producer Prices", date(2027, 2, 12), "Jan 2027"),
    ("Retail Sales", date(2026, 3, 17), "Feb 2026"),
    (GDP, date(2027, 1, 28), "Q4 2026"),
    (GDP, date(2026, 2, 20), "Q4 2025"),
    (GDP, date(2026, 4, 29), "Q1 2026"),
    (GDP, date(2026, 7, 30), "Q2 2026"),
    (GDP, date(2026, 10, 29), "Q3 2026"),
    (FOMC, date(2026, 12, 9), None),
    ("Not A Real Event", date(2026, 12, 9), None),
])
def test_expected_period(name, day, want):
    assert pev.expected_period(name, day) == want


def test_expected_period_matches_the_calendar_period_format():
    from stock_analyzer import fred_periods as fp
    assert pev.expected_period(NFP, date(2027, 1, 8)) == fp.format_period(date(2026, 12, 1))
    assert pev.expected_period(GDP, date(2027, 1, 28)) == fp.format_period(date(2026, 10, 1), 3)


def test_period_mismatch_withholds_even_with_a_typed_consensus():
    # FRED still shows the previous month (Nov) on the day the Dec report lands.
    ev = _ev(actual="NFP Chg: +60K", actual_period="Nov 2026", previous="NFP Chg: +228K",
             previous_period="Oct 2026")
    d = pev.decide(ev, 150.0, True)
    assert d["scenario"] is None
    assert d["withheld"] == "period_mismatch"
    assert d["change_line"] is None
    assert d["badge"] == "" and d["selector_index"] is None
    assert "Nov 2026" in d["basis_text"] and "Dec 2026" in d["basis_text"]
    assert d["show_consensus_input"] is True


def test_unknown_actual_period_fails_closed():
    # A reading with no period on it can't be matched to this release.
    d = pev.decide(_ev(actual_period=None), 0.0, True)
    assert d["scenario"] is None and d["withheld"] == "period_mismatch"
    assert d["change_line"] is None
    assert "no period on it" in d["basis_text"] and "Dec 2026" in d["basis_text"]


# ── 6. the no-actual branches ─────────────────────────────────────────────────

def test_not_computable_when_fred_has_a_note():
    ev = _ev(CPI, date(2026, 11, 10), actual=None, actual_period="Oct 2026",
             actual_note="no 12-month figure: FRED has no Oct 2025 value")
    d = pev.decide(ev, 3.0, True)         # even with a typed consensus
    assert d["scenario"] is None and d["withheld"] == "not_computable"
    assert d["change_line"] is None and d["badge"] == ""
    assert d["show_consensus_input"] is True


def test_no_actual_today_vs_other_day():
    ev = _ev(actual=None, actual_period=None)
    today = pev.decide(ev, None, True)
    other = pev.decide(ev, None, False)
    assert today["withheld"] == "no_actual_today" and "Refresh calendar" in today["basis_text"]
    assert other["withheld"] == "no_actual" and "Refresh calendar" not in other["basis_text"]
    assert today["scenario"] is None and other["scenario"] is None


# ── 7. change line ────────────────────────────────────────────────────────────

def test_change_line_cpi_down():
    ev = _ev(CPI, date(2027, 1, 13), actual="CPI YoY: +3.91%", previous="CPI YoY: +4.00%",
             actual_period="Dec 2026", previous_period="Nov 2026")
    line = pev.decide(ev, None, True)["change_line"]
    assert line.startswith("CPI YoY +3.91% (Dec 2026) vs +4.00% (Nov 2026): down 0.09 pp.")
    assert "not with the forecast" in line and "month before" in line


def test_change_line_up_and_nfp_as_revised():
    line = pev.decide(_ev(), None, True)["change_line"]
    assert "NFP Chg +64K (Dec 2026)" in line
    assert "+60K" in line and "previous month as revised" in line
    assert "up 4K" in line


def test_change_line_unchanged():
    ev = _ev(CPI, date(2027, 1, 13), actual="CPI YoY: +3.91%", previous="CPI YoY: +3.91%",
             actual_period="Dec 2026", previous_period="Nov 2026")
    assert "unchanged" in pev.decide(ev, None, True)["change_line"]


def test_change_line_gdp_uses_quarters():
    ev = _ev(GDP, date(2027, 1, 28), actual="GDP QoQ Ann.: +2.80%",
             previous="GDP QoQ Ann.: +4.30%", actual_period="Q4 2026",
             previous_period="Q3 2026")
    line = pev.decide(ev, None, True)["change_line"]
    assert "(Q4 2026)" in line and "(Q3 2026)" in line
    assert "down 1.50 pp" in line and "quarter before" in line


def test_change_line_needs_previous_and_periods():
    assert pev.decide(_ev(previous=None), None, True)["change_line"] is None
    assert pev.decide(_ev(previous_period=None), None, True)["change_line"] is None
    assert pev.decide(_ev(previous="NFP Chg: n/a"), None, True)["change_line"] is None


def test_change_line_present_alongside_a_verdict():
    d = pev.decide(_ev(), 0.0, True)
    assert d["scenario"] == "bull" and d["change_line"]


# ── 8. build_post_event_analysis: tiers, verbs (owner Q3) ─────────────────────

def _row(ticker="XYZ", sector="Financials", weight=5.0, score=60.0,
         signal="Hold", mval=5000.0):
    return {"Ticker": ticker, "Sector": sector, "Weight (%)": weight, "Score": score,
            "Signal": signal, "P&L (%)": 0.0, "Shares": 100, "Price": 50.0,
            "Market Value": mval}


def _analysis(rows, scenario):
    ev = {"event": NFP, "date": date(2027, 1, 8)}
    return build_post_event_analysis(ev, pd.DataFrame(rows), 100_000.0, scenario)


def _action(rows, scenario):
    return _analysis(rows, scenario)["positions"][0]


_FAKE = "Fake Event"


@pytest.fixture
def fake_event(monkeypatch):
    """A scenario table with one sector per tier edge, so each edge is exact."""
    from stock_analyzer import macro_playbook as mp
    d = 0.01
    bull = {"PROT_EDGE": 0.0, "TAIL_EDGE": C.MACRO_OPP_BULL_MOVE,
            "TAIL_JUST_UNDER": C.MACRO_OPP_BULL_MOVE - d,
            "MENTION_EDGE": C.MACRO_TAILWIND_MENTION_MOVE,
            "MENTION_JUST_UNDER": C.MACRO_TAILWIND_MENTION_MOVE - d}
    bear = {"PROT_EDGE": -C.MACRO_PROTECT_BEAR_MOVE,
            "PROT_JUST_UNDER": -(C.MACRO_PROTECT_BEAR_MOVE - d),
            "WATCH_EDGE": -C.MACRO_WATCH_BEAR_MOVE,
            "WATCH_JUST_UNDER": -(C.MACRO_WATCH_BEAR_MOVE - d)}
    base = {k: 0.0 for k in set(bull) | set(bear)}
    mk = lambda lbl, mv: {"label": lbl, "icon": "x", "condition": "", "market_pct": 0.0,
                          "notes": "", "sector_moves": mv}
    monkeypatch.setitem(mp._SCENARIOS, _FAKE, {"bull": mk("b", bull), "base": mk("m", base),
                                               "bear": mk("r", bear)})
    return _FAKE


def _fake(rows, scenario):
    ev = {"event": _FAKE, "date": date(2027, 1, 8)}
    res = build_post_event_analysis(ev, pd.DataFrame(rows), 100_000.0, scenario)
    return {p["sector"]: p for p in res["positions"]}


def test_post_event_tiers_reuse_the_pre_event_constants():
    # owner 2026-12-15: each verb means the same on both tabs
    assert C.MACRO_OPP_BULL_MOVE == 1.5 and C.MACRO_OPP_SCORE == 68.0
    assert C.MACRO_PROTECT_BEAR_MOVE == 1.5 and C.MACRO_WATCH_MED_WEIGHT == 8.0
    assert C.MACRO_WATCH_BEAR_MOVE == 1.0 and C.MACRO_TAILWIND_MENTION_MOVE == 1.0
    for gone in ("MACRO_POST_TAILWIND_MOVE", "MACRO_POST_HOLD_TAILWIND_MOVE",
                 "MACRO_POST_PROTECT_BEAR_MOVE", "MACRO_POST_PROTECT_WEIGHT",
                 "MACRO_POST_WATCH_BEAR_MOVE", "MACRO_PRE_RULE_BEAR_MOVE",
                 "MACRO_PRE_RULE_BULL_MOVE"):
        assert not hasattr(C, gone), gone


def test_protect_edge_exact_move_and_weight(fake_event):
    w = C.MACRO_WATCH_MED_WEIGHT
    r = lambda sector, weight: _row(ticker=sector, sector=sector, weight=weight)
    out = _fake([r("PROT_EDGE", w), r("PROT_JUST_UNDER", w)], "bear")
    assert out["PROT_EDGE"]["action"] == "PROTECT"          # exactly -1.5, weight exactly 8.0
    assert out["PROT_JUST_UNDER"]["action"] == "WATCH"      # -1.49 falls to WATCH
    below = _fake([r("PROT_EDGE", w - 0.1)], "bear")
    assert below["PROT_EDGE"]["action"] == "WATCH"          # weight just under


def test_tailwind_edge_exact_move_score_and_signal(fake_event):
    s = C.MACRO_OPP_SCORE
    r = lambda sector, score, sig="Buy": _row(ticker=sector, sector=sector, score=score, signal=sig)
    out = _fake([r("TAIL_EDGE", s), r("TAIL_JUST_UNDER", s)], "bull")
    assert out["TAIL_EDGE"]["action"] == "TAILWIND"         # exactly 1.5, score exactly 68
    assert out["TAIL_JUST_UNDER"]["action"] == "HOLD"       # 1.49 is only a mention
    assert _fake([r("TAIL_EDGE", s - 0.1)], "bull")["TAIL_EDGE"]["action"] == "HOLD"
    assert _fake([r("TAIL_EDGE", s, "Hold")], "bull")["TAIL_EDGE"]["action"] == "HOLD"
    assert _fake([r("TAIL_EDGE", s, "Strong Buy")], "bull")["TAIL_EDGE"]["action"] == "TAILWIND"


def test_hold_tailwind_and_watch_edges(fake_event):
    r = lambda sector: _row(ticker=sector, sector=sector, weight=1.0, score=10.0)
    bull = _fake([r("MENTION_EDGE"), r("MENTION_JUST_UNDER")], "bull")
    assert "Positive sector tailwind" in bull["MENTION_EDGE"]["action_detail"]
    assert "Limited direct sector exposure" in bull["MENTION_JUST_UNDER"]["action_detail"]
    bear = _fake([r("WATCH_EDGE"), r("WATCH_JUST_UNDER")], "bear")
    assert bear["WATCH_EDGE"]["action"] == "WATCH"          # exactly -1.0
    assert bear["WATCH_JUST_UNDER"]["action"] == "HOLD"     # -0.99


def test_pre_event_rule_lines_use_the_shared_constants(fake_event):
    from stock_analyzer.macro_playbook import _post_event_rules
    row = _row(sector="WATCH_EDGE")
    # strict "<": a bear move of exactly minus MACRO_WATCH_BEAR_MOVE gives no "If miss" line
    assert "If r" not in _post_event_rules(row, _FAKE)
    row = _row(sector="MENTION_EDGE")
    assert "If b" not in _post_event_rules(row, _FAKE)      # strict ">": exactly 1.0 is no line


def test_no_add_action_and_no_trim_or_stop_instructions_anywhere():
    sectors = ["Financials", "EV & Auto", "Consumer Tech", "AI & Data", "Healthcare",
               "Clean Energy", "Cybersecurity", "Defense", "Energy", "Semiconductors"]
    rows = [_row(ticker=f"T{i}", sector=s, weight=w, score=sc, signal=sg)
            for i, s in enumerate(sectors)
            for w, sc, sg in [(10.0, 75.0, "Buy"), (2.0, 40.0, "Hold")]]
    for name in (NFP, CPI, GDP):
        for scen in ("bull", "base", "bear"):
            res = build_post_event_analysis({"event": name, "date": date(2027, 1, 8)},
                                            pd.DataFrame(rows), 100_000.0, scen)
            for p in res["positions"]:
                assert p["action"] != "ADD"
                d = p["action_detail"]
                for bad in ("25–50%", "Tighten", "trail your stop", "30-min candle"):
                    assert bad not in d, (name, scen, p["ticker"], d)


def test_verbs_point_to_the_checks_that_own_them():
    t = _action([_row(sector="EV & Auto", score=75.0, signal="Buy")], "bull")
    assert t["action"] == "TAILWIND"
    assert "+2.0%" in t["action_detail"] and "📈 Analysis" in t["action_detail"]
    h = _action([_row(sector="Financials", score=40.0, signal="Hold")], "bull")
    assert h["action"] == "HOLD"
    assert h["action_detail"] == "Positive sector tailwind (+2.5%). No change from this release."
    p = _action([_row(weight=10.0)], "bear")
    assert p["action"] == "PROTECT"
    assert "🏠 Act Today" in p["action_detail"] and "thesis" in p["action_detail"]
    w = _action([_row(sector="AI & Data", weight=2.0)], "bear")
    assert w["action"] == "WATCH"
    assert "🏠 Act Today" in w["action_detail"] and "follow-through selling" in w["action_detail"]


# ── 9. _SCENARIOS texts ───────────────────────────────────────────────────────

def test_nfp_texts_carry_no_165_baseline():
    for scen in _SCENARIOS[NFP].values():
        assert "165" not in scen["label"] and "165" not in scen["condition"]
    assert _SCENARIOS[NFP]["base"]["label"] == "In-Line"


def test_condition_texts_carry_the_band_constants():
    for name, fmt in ((NFP, f"{C.MACRO_POST_NFP_BAND_K:g}K"),
                      (CPI, f"{C.MACRO_POST_CPI_BAND_PP:g} pp"),
                      (GDP, f"{C.MACRO_POST_GDP_BAND_PP:g} pp")):
        for key in ("bull", "base", "bear"):
            assert fmt in _SCENARIOS[name][key]["condition"], (name, key)
    nfp = [_SCENARIOS[NFP][k]["condition"] for k in ("bull", "base", "bear")]
    nb = f"{C.MACRO_POST_NFP_BAND_K:g}K"
    assert f"beat the consensus by more than {nb}" in nfp[0]
    assert f"within ±{nb} of the consensus" in nfp[1]
    assert f"miss the consensus by more than {nb}" in nfp[2]
    cpi = [_SCENARIOS[CPI][k]["condition"] for k in ("bull", "base", "bear")]
    assert "below the consensus" in cpi[0] and "above the consensus" in cpi[2]
    assert "Core CPI" not in " ".join(cpi)


def test_thresholds_and_conditions_agree():
    for name in (NFP, CPI, GDP):
        assert _SCENARIO_THRESHOLDS[name]["beat"] == _BAND[name]


# ── 10. app.py wiring (render-only; both ends) ────────────────────────────────

def _app_src():
    return (_REPO / "app.py").read_text(encoding="utf-8")


def _post_tab_src():
    src = _app_src()
    a = src.index("TAB 3 — POST-EVENT RESULTS")
    b = src.index("PAGE — USER GUIDE", a)
    return src[a:b]


def test_post_event_tab_calls_decide_and_not_the_old_chain():
    tab = _post_tab_src()
    assert "post_event_verdict.decide(" in tab
    for gone in ("implied_base", "_is_baseline", "classify_scenario", "_MC_THRESHOLDS",
                 "_mc_parse_number", "_det_note", "Scenario auto-detected"):
        assert gone not in tab, gone


def test_app_no_longer_imports_the_classifier_helpers():
    tree = parse_file_cached(_REPO / "app.py")
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "stock_analyzer.macro_playbook":
            imported |= {a.asname or a.name for a in node.names}
    assert "classify_scenario" not in imported
    assert "_MC_THRESHOLDS" not in imported
    assert "_mc_parse_number" not in imported
    # and the verdict module is imported
    assert re.search(r"from stock_analyzer import[^\n]*post_event_verdict|"
                     r"from stock_analyzer\.post_event_verdict import|"
                     r"import stock_analyzer\.post_event_verdict", _app_src())


def test_post_event_tab_labels_and_tailwind_rendering():
    tab = _post_tab_src()
    assert "Model's typical market move for this outcome" in tab
    assert "Scenario model impact (not today's actual move)" in tab
    assert "Expected broad market move" not in tab
    assert "Estimated portfolio impact" not in tab
    assert '"TAILWIND"' in tab and '"ADD"' not in tab
    assert "select (or auto-detect)" not in tab


def test_post_event_tab_gates_regime_note_and_consensus_input_on_decide():
    tab = _post_tab_src()
    assert 'show_consensus_input' in tab
    assert 'show_regime_note' in tab
    assert 'selector_index' in tab
    assert "change_line" in tab


def test_empty_state_names_only_events_that_reach_the_tab():
    tab = _post_tab_src()
    i = tab.index("No recently-released HIGH-impact events")
    seg = tab[i:tab.index("icon=", i)]
    assert "PPI" not in seg and "Retail" not in seg
    assert "NFP" in seg and "CPI" in seg and "FOMC" in seg and "GDP" in seg


# ── selector_state: a changed verdict / cleared forecast restarts the selector ─

def test_selector_state_is_the_verdict_or_manual():
    for ref, want in ((0.0, "bull"), (64.0, "base"), (200.0, "bear")):
        d = pev.decide(_ev(), ref, True)
        assert d["scenario"] == want and d["selector_state"] == want
    withheld = [
        pev.decide(_ev(), None, True),                                           # no_consensus
        pev.decide(_ev(FOMC, date(2026, 12, 9), actual="Fed Funds Rate: 3.64%",
                       actual_period="Nov 2026"), 3.5, True),                    # fomc_unsupported
        pev.decide(_ev(actual=None, actual_period=None, actual_note="x"), 0.0, True),  # not_computable
        pev.decide(_ev(actual=None, actual_period=None), 0.0, True),             # no_actual_today
        pev.decide(_ev(actual=None, actual_period=None), 0.0, False),            # no_actual
        pev.decide(_ev(actual_period="Nov 2026"), 0.0, True),                    # period_mismatch
        pev.decide(_ev(actual_period=None), 0.0, True),                          # unknown period
    ]
    assert {d["withheld"] for d in withheld} == {
        "no_consensus", "fomc_unsupported", "not_computable", "no_actual_today",
        "no_actual", "period_mismatch"}
    assert all(d["selector_state"] == "manual" for d in withheld)


def test_both_outcome_selectors_use_the_selector_state_key():
    tab = _post_tab_src()
    assert "f\"_sc_sel_{_sc_key}_{_pev['selector_state']}\"" in tab
    assert tab.count("key=_sc_sel_key,") == 2
    assert 'key=f"_sc_sel_{_sc_key}"' not in tab
    # both selectbox calls are the ones carrying that key
    for title in ('"Override if needed:"', '"What was the outcome?"'):
        i = tab.index(title)
        assert "key=_sc_sel_key," in tab[i:i + 200], title


def test_tailwind_icon_is_not_the_analysis_page_icon():
    tab = _post_tab_src()
    i = tab.index("_post_action_icons = {")
    block = tab[i:tab.index("}", i)]
    assert '"TAILWIND": "🌤️"' in block and "📈" not in block

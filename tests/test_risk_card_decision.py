"""A4 C2 part (i): stock_analyzer/risk_card_decision.py, the pure gate module behind the
Sharpe / drawdown / volatility / tail-risk cards, the ok_* captions, the 🔗 Risk Analysis
banner, the metric tiles and the tooltips (docs: the A4 C2 spec; owner 2026-12-21).

Pins: the state matrix over the Act Today cover, the hold line, the OK captions (incl. the
exact-ELEVATED beta overlap), the banner, BOUNDARY AGREEMENT with `risk_advisor` (the banner
line and the tile label flip at exactly the points the card predicates flip), the tooltips
carry the formatted constants, and a phrase guard over every produced text.
"""
import ast
import importlib.util
import inspect
import re
from pathlib import Path

import pytest

from stock_analyzer import risk_card_decision as rcd
from stock_analyzer import severity
from stock_analyzer import stale_withhold as sw
from stock_analyzer import tuneup_decision as td
from stock_analyzer.act_today_view import act_today_view
from stock_analyzer.constants import (
    PORTFOLIO_BETA_CEILING,
    PORTFOLIO_BETA_ELEVATED,
    PORTFOLIO_DRAWDOWN_ACTION_MAX,
    PORTFOLIO_DRAWDOWN_HIGH_MAX,
    PORTFOLIO_DRAWDOWN_OK_MIN,
    PORTFOLIO_VOL_HIGH_PCT,
    PORTFOLIO_VOL_MEDIUM_PCT,
    RISK_OFF_TREND_MA,
    RISK_OFF_VIX_LEVEL,
    SHARPE_HIGH_RISK_MAX,
    SHARPE_MEDIUM_RISK_MAX,
    SHARPE_STRONG_MIN,
    STOP_RECOVERY_MARGIN_PCT,
    TAIL_RATIO_ACTION_MIN,
    TAIL_RATIO_HIGH_MIN,
    TICKER_BETA_CRITICAL,
)
from stock_analyzer.risk_advisor import build_risk_advisor_recommendations
from tests.conftest import find_rec, make_risk_advisor_inputs

pytestmark = pytest.mark.fast

# the gate script lives in scripts/, not the package: loaded by path (tests/test_check_antipatterns.py)
_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_antipatterns.py"
_spec = importlib.util.spec_from_file_location("check_antipatterns", _SCRIPT)
_ca = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_ca)

_EPS = 1e-9
_ONE_ROW = [{"ticker": "AAA", "weight": 20.0, "market_value": 20_000.0, "beta": 1.0}]
_EXIT = {"exit": True, "shares": None}
_SALE = {"exit": False, "shares": None}


def _recs(**overrides):
    return build_risk_advisor_recommendations(*make_risk_advisor_inputs(_ONE_ROW, **overrides))


def _hot(recs, rtype):
    r = find_rec(recs, rtype)
    return r is not None and r.get("priority") in ("HIGH", "MEDIUM")


def _view(*act):
    brief = {"act_today": list(act), "review_list": []}
    return act_today_view(brief, False, None, {}, STOP_RECOVERY_MARGIN_PCT)


def _ro(ticker="SNDK"):
    return {"kind": "risk_off_derisk", "ticker": ticker, "directive": "x", "why": "w",
            "trim_shares": 1}


# -- one wording source ---------------------------------------------------------------

def test_unread_text_is_the_tuneup_wording():
    assert td.decide(None, unread="changed")["text"] == sw.text("changed", noun="beta")


def test_unread_text_names_the_metric():
    assert sw.text("changed", noun="Sharpe").startswith("No Sharpe decision: ")
    assert sw.text("changed", noun="drawdown").endswith("🔄 Refresh from Home.")


def test_beta_error_text_is_the_tuneup_wording():
    assert rcd.UNCHECKED_BETA_TEXT == td.UNCHECKED_ERROR_TEXT


def test_module_imports_neither_risk_advisor_nor_streamlit():
    tree = ast.parse(inspect.getsource(rcd))
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            mods.add(n.module or "")
            mods |= {f"{n.module}.{a.name}" for a in n.names}
    assert not [m for m in mods if "risk_advisor" in m or "streamlit" in m]


# -- card_names -----------------------------------------------------------------------

def test_card_names_from_home_card_tickers():
    assert rcd.card_names({"tickers": ["aaa", "BBB", "aaa", " ccc "]}) == ("AAA", "BBB", "CCC")


def test_card_names_from_rec_root_tickers():
    item = {"root_tickers": [{"ticker": "snd"}, {"ticker": "OKTA"}, {"ticker": "SND"}]}
    assert rcd.card_names(item) == ("SND", "OKTA")


@pytest.mark.parametrize("bad", [None, 3, "x", [], {}, {"tickers": "ABC"},
                                 {"tickers": [None, 3, ""]},
                                 {"root_tickers": "x"}, {"root_tickers": [None, {"ticker": 5}]}])
def test_card_names_bad_input_is_empty(bad):
    assert rcd.card_names(bad) == ()


# -- sharpe / drawdown state matrix ---------------------------------------------------

@pytest.mark.parametrize("rtype,noun", [("sharpe", "Sharpe"), ("drawdown", "drawdown")])
def test_unread_wins_before_the_cover(rtype, noun):
    d = rcd.decide_card(rtype, ("AAA",), None, unread=True)
    assert (d["state"], d["reason"]) == ("unread", "stale")
    assert d["text"] == sw.text("changed", noun=noun)
    assert d["hold_line"] is None


@pytest.mark.parametrize("rtype,noun", [("sharpe", "Sharpe"), ("drawdown", "drawdown")])
def test_cover_none_is_unchecked_view_never_no_sale(rtype, noun):
    d = rcd.decide_card(rtype, ("AAA", "BBB"), None)
    assert (d["state"], d["reason"]) == ("unchecked", "view")
    assert d["text"] == (f"No {noun} decision today: 🏠 Act Today couldn't be built, so its "
                         "sales of AAA and BBB couldn't be checked.")
    assert d["hold_line"] is None
    d0 = rcd.decide_card(rtype, (), None)
    assert d0["text"] == (f"No {noun} decision today: 🏠 Act Today couldn't be built, so "
                          "today's sales couldn't be checked.")


@pytest.mark.parametrize("rtype,noun", [("sharpe", "Sharpe"), ("drawdown", "drawdown")])
@pytest.mark.parametrize("bad", ["x", 3, [1], ("a",)])
def test_non_dict_cover_is_unchecked_error(rtype, noun, bad):
    d = rcd.decide_card(rtype, ("AAA",), bad)
    assert (d["state"], d["reason"]) == ("unchecked", "error")
    assert d["text"] == f"No {noun} decision today: this check couldn't run."


def test_raising_input_is_unchecked_error():
    class Boom(dict):
        def __contains__(self, k):
            raise RuntimeError("x")

        def items(self):
            raise RuntimeError("x")

    d = rcd.decide_card("sharpe", ("AAA",), Boom({"AAA": _EXIT}))
    assert (d["state"], d["reason"]) == ("unchecked", "error")


def test_unknown_rtype_never_raises():
    d = rcd.decide_card("nonsense", ("AAA",), {})
    assert d["state"] == "unchecked"
    d2 = rcd.decide_card(None, None, {})
    assert d2["state"] == "unchecked"


SHARPE_LEAD = "No Sharpe sale today: a low Sharpe sells nothing on its own."
DD_LEAD = "No drawdown sale today: a portfolio drawdown sells nothing on its own."


def test_sharpe_exit_sale_and_rest():
    cover = {"AAA": _EXIT, "BBB": _SALE}
    d = rcd.decide_card("sharpe", ("AAA", "BBB", "CCC"), cover)
    assert (d["state"], d["reason"]) == ("act_sells", "act")
    assert d["text"] == (SHARPE_LEAD + " 🏠 Act Today exits AAA and sells BBB today; "
                         "it sells none of CCC.")


def test_sharpe_only_exit_only_sale_no_rest():
    only_e = rcd.decide_card("sharpe", ("AAA", "BBB"), {"AAA": _EXIT})
    assert only_e["text"] == SHARPE_LEAD + " 🏠 Act Today exits AAA today; it sells none of BBB."
    only_s = rcd.decide_card("sharpe", ("AAA",), {"AAA": _SALE})
    assert only_s["text"] == SHARPE_LEAD + " 🏠 Act Today sells AAA today."
    both = rcd.decide_card("sharpe", ("A", "B", "C"), {"A": _EXIT, "B": _SALE, "C": _SALE})
    assert both["text"] == SHARPE_LEAD + " 🏠 Act Today exits A and sells B and C today."


def test_drawdown_matrix_uses_its_own_lead():
    d = rcd.decide_card("drawdown", ("AAA", "BBB"), {"BBB": _SALE})
    assert d["text"] == DD_LEAD + " 🏠 Act Today sells BBB today; it sells none of AAA."
    assert d["state"] == "act_sells"
    assert d["hold_line"] is None


def test_no_sale_states():
    d = rcd.decide_card("sharpe", ("AAA", "BBB", "CCC"), {})
    assert (d["state"], d["reason"]) == ("no_sale", "none")
    assert d["text"] == SHARPE_LEAD + " 🏠 Act Today sells none of AAA, BBB and CCC today."
    dd = rcd.decide_card("drawdown", ("AAA",), {"ZZZ": _EXIT})
    assert dd["text"] == DD_LEAD + " 🏠 Act Today sells none of AAA today."
    # no names -> the lead alone
    assert rcd.decide_card("sharpe", (), {})["text"] == SHARPE_LEAD
    assert rcd.decide_card("drawdown", (), {"AAA": _EXIT})["text"] == DD_LEAD


def test_cover_lookup_is_case_insensitive_and_odd_entry_reads_sold():
    d = rcd.decide_card("sharpe", ("AAA", "BBB"), {"aaa": _EXIT, "BBB": "weird"})
    assert d["text"].endswith("🏠 Act Today exits AAA and sells BBB today.")


# -- hold line ------------------------------------------------------------------------

def test_hold_line_only_for_sharpe_in_act_sells_and_no_sale():
    hold = "Adds held: 📈 Grow Today adds nothing to AAA and BBB while this card names them."
    assert rcd.decide_card("sharpe", ("AAA", "BBB"), {"AAA": _EXIT})["hold_line"] == hold
    assert rcd.decide_card("sharpe", ("AAA", "BBB"), {})["hold_line"] == hold
    assert rcd.decide_card("sharpe", (), {})["hold_line"] is None
    assert rcd.decide_card("sharpe", ("AAA",), None)["hold_line"] is None
    assert rcd.decide_card("sharpe", ("AAA",), "bad")["hold_line"] is None
    assert rcd.decide_card("sharpe", ("AAA",), {}, unread=True)["hold_line"] is None
    for rt in ("drawdown", "volatility", "tail_risk"):
        assert rcd.decide_card(rt, ("AAA",), {"AAA": _EXIT})["hold_line"] is None
        assert rcd.decide_card(rt, ("AAA",), {})["hold_line"] is None


# -- volatility / tail ----------------------------------------------------------------

VOL = ("No volatility trade today: neither 📈 Grow Today (the app's buys) nor 🏠 Act Today "
       "(its sales) has a rule on portfolio volatility.")
TAIL = ("No tail-risk trade today: neither 📈 Grow Today (the app's buys) nor 🏠 Act Today "
        "(its sales) has a rule on the CVaR / VaR ratio.")


@pytest.mark.parametrize("rtype,text", [("volatility", VOL), ("tail_risk", TAIL)])
def test_volatility_and_tail_ignore_cover_and_unread(rtype, text):
    outs = [rcd.decide_card(rtype, ("AAA",), c, unread=u)
            for c in (None, {}, {"AAA": _EXIT}, "bad") for u in (False, True)]
    assert all(o["text"] == text and o["state"] == "no_rule" for o in outs)
    assert all(o["hold_line"] is None for o in outs)


# -- decide_cards ---------------------------------------------------------------------

def test_decide_cards_first_hot_item_per_type():
    items = [
        {"type": "sharpe", "priority": "OK", "root_tickers": [{"ticker": "NO"}]},
        {"type": "sharpe", "priority": "HIGH", "root_tickers": [{"ticker": "aaa"}]},
        {"type": "sharpe", "priority": "MEDIUM", "root_tickers": [{"ticker": "bbb"}]},
        {"type": "drawdown", "priority": "MEDIUM", "tickers": ["ccc"]},
        {"type": "volatility", "priority": "MEDIUM"},
        {"type": "tail_risk", "priority": "HIGH"},
        {"type": "beta", "priority": "HIGH"},
        {"type": "concentration", "priority": "HIGH"},
        "junk", None,
    ]
    out = rcd.decide_cards(items, {"AAA": _EXIT})
    assert set(out) == {"sharpe", "drawdown", "volatility", "tail_risk"}
    assert out["sharpe"]["names"] == ("AAA",)
    assert out["sharpe"]["state"] == "act_sells"
    assert out["drawdown"]["names"] == ("CCC",)
    assert out["volatility"]["state"] == out["tail_risk"]["state"] == "no_rule"


def test_decide_cards_unread_and_bad_input():
    items = [{"type": "sharpe", "priority": "HIGH"}, {"type": "drawdown", "priority": "HIGH"}]
    out = rcd.decide_cards(items, None, unread=True)
    assert out["sharpe"]["state"] == out["drawdown"]["state"] == "unread"
    assert rcd.decide_cards(None, {}) == {}
    assert rcd.decide_cards("x", {}) == {}


# -- OK captions ----------------------------------------------------------------------

def test_ok_beta_caption_uses_the_beta_decision():
    cap = rcd.ok_caption({"type": "ok_beta"}, beta_decision={"state": "no_trim", "text": "DEC."})
    assert cap == (f"Portfolio beta is at or below the {PORTFOLIO_BETA_ELEVATED:.1f} target, so "
                   "📈 Grow Today holds no adds for beta. DEC.")


@pytest.mark.parametrize("bad", [None, {}, {"text": 5}, {"text": ""}, "x", 3])
def test_ok_beta_caption_malformed_decision_reads_unchecked(bad):
    cap = rcd.ok_caption({"type": "ok_beta"}, beta_decision=bad)
    assert cap.endswith(td.UNCHECKED_ERROR_TEXT)
    assert cap.startswith("Portfolio beta is at or below")


def test_ok_beta_at_exactly_elevated_carries_a_risk_off_trim_not_no_trim():
    # risk_advisor emits ok_beta (not a MEDIUM beta card) at exactly the target, while the
    # risk-off trim arms at the same beta: both can be true, and the caption must say so.
    recs = _recs(beta=PORTFOLIO_BETA_ELEVATED)
    assert find_rec(recs, "ok_beta") is not None
    assert not _hot(recs, "beta")
    view = _view(_ro("SNDK"))
    dec = td.decide(view)
    cap = rcd.ok_caption(find_rec(recs, "ok_beta"), beta_decision=dec)
    assert td.RISK_OFF_TEXT.split("{")[0] in cap
    assert td.NO_TRIM_TEXT not in cap


def test_ok_sharpe_and_ok_drawdown_captions():
    assert rcd.ok_caption({"type": "ok_sharpe"}) == (
        f"No Sharpe hold: portfolio Sharpe is at or above {SHARPE_STRONG_MIN:.1f}, so "
        "📈 Grow Today holds no adds for Sharpe.")
    assert rcd.ok_caption({"type": "ok_drawdown"}) == (
        f"No drawdown sale: the 6-month max drawdown is shallower than "
        f"{abs(PORTFOLIO_DRAWDOWN_OK_MIN):.0f}%.")


@pytest.mark.parametrize("rec", [{"type": "beta"}, {"type": "sharpe"}, {"type": "ok_other"},
                                 {}, None, "x", 3])
def test_ok_caption_other_recs_are_none(rec):
    assert rcd.ok_caption(rec) is None


# -- banner ---------------------------------------------------------------------------

_ALL = {"beta": 1.0, "ann_volatility": 10.0, "sharpe": 1.0, "max_drawdown": -5.0,
        "var_95_pct": -2.0, "cvar_95_pct": -2.5}


def _pr(**kw):
    return {**_ALL, **kw}


def test_unmeasured_metrics():
    assert rcd.unmeasured_metrics(_ALL) == []
    assert rcd.unmeasured_metrics(None) == ["beta", "volatility", "Sharpe", "drawdown",
                                            "tail risk"]
    assert rcd.unmeasured_metrics({}) == ["beta", "volatility", "Sharpe", "drawdown",
                                          "tail risk"]
    assert rcd.unmeasured_metrics(_pr(beta=None)) == ["beta"]
    assert rcd.unmeasured_metrics(_pr(var_95_pct=None)) == ["tail risk"]
    assert rcd.unmeasured_metrics(_pr(cvar_95_pct=float("nan"))) == ["tail risk"]
    assert rcd.unmeasured_metrics(_pr(sharpe=None, max_drawdown=None)) == ["Sharpe", "drawdown"]
    assert rcd.unmeasured_metrics("bad") == ["beta", "volatility", "Sharpe", "drawdown",
                                             "tail risk"]


def test_banner_recs_none_is_no_decision():
    for recs in (None, "x", 3):
        b = rcd.banner_view(recs, {}, beta_view=None, port_risk=_ALL)
        assert b["tone"] == "info"
        assert b["text"] == ("No risk-metric decision: the risk cards couldn't be built from "
                             "🏠 Home's last check (📋 Action Plan says why).")


def test_banner_success_only_when_nothing_fires_and_everything_measured():
    b = rcd.banner_view([{"type": "ok_beta", "priority": "OK", "title": "t"}], {},
                        beta_view=None, port_risk=_ALL)
    assert b == {"tone": "success", "text": "✅ No risk-metric decision today: no beta, Sharpe, "
                                            "volatility, drawdown or tail-risk card fires."}


@pytest.mark.parametrize("missing", ["beta", "ann_volatility", "sharpe", "max_drawdown",
                                     "var_95_pct", "cvar_95_pct"])
def test_a_missing_metric_never_yields_the_green_check(missing):
    b = rcd.banner_view([], {}, beta_view=None, port_risk=_pr(**{missing: None}))
    assert b["tone"] == "info"
    assert "✅" not in b["text"]
    assert "couldn't be measured, so there is no decision on" in b["text"]


def test_banner_none_port_risk_names_all_five():
    b = rcd.banner_view([], {}, beta_view=None, port_risk=None)
    assert b["tone"] == "info"
    assert b["text"] == ("No risk-metric card fires on what was measured; beta, volatility, "
                         "Sharpe, drawdown and tail risk couldn't be measured, so there is no "
                         "decision on them.")


def test_banner_single_unmeasured_reads_it():
    b = rcd.banner_view([], {}, beta_view=None, port_risk=_pr(var_95_pct=None))
    assert b["text"] == ("No risk-metric card fires on what was measured; tail risk couldn't be "
                         "measured, so there is no decision on it.")


def test_banner_lines_order_and_content():
    recs = [
        {"type": "concentration", "priority": "HIGH", "title": "CONC"},
        {"type": "tail_risk", "priority": "MEDIUM", "title": "T-tail"},
        {"type": "beta", "priority": "HIGH", "title": "T-beta"},
        {"type": "ok_sharpe", "priority": "OK", "title": "OK-sh"},
        {"type": "sharpe", "priority": "MEDIUM", "title": "T-sh"},
        {"type": "drawdown", "priority": "OK", "title": "T-dd-ok"},
        {"type": "volatility", "priority": "HIGH", "title": "T-vol"},
        {"type": "drawdown", "priority": "HIGH", "title": "T-dd"},
    ]
    decisions = rcd.decide_cards(
        [{**r, "root_tickers": [{"ticker": "AAA"}]} for r in recs], {"AAA": _EXIT})
    bv = {"decision": "BD", "hold_line": "HL", "called_line": "CL"}
    b = rcd.banner_view(recs, decisions, beta_view=bv, port_risk=_pr())
    assert b["tone"] == "warning"
    lines = b["text"].split("\n")
    assert lines[0] == "⚠️ Risk flags and today's decisions:"
    body = lines[1:]
    assert [ln.split(":")[0] for ln in body] == [
        "- T-tail", "- T-beta", "- T-sh", "- T-vol", "- T-dd"]
    assert body[0] == f"- T-tail: {decisions['tail_risk']['text']}"
    assert body[1] == "- T-beta: BD HL CL"
    assert body[2] == f"- T-sh: {decisions['sharpe']['text']} {decisions['sharpe']['hold_line']}"
    assert body[4] == f"- T-dd: {decisions['drawdown']['text']}"   # no hold line


def test_banner_beta_unread_line_and_partial_view():
    recs = [{"type": "beta", "priority": "MEDIUM", "title": "T-beta"}]
    rec = {"type": "beta", "priority": "MEDIUM", "root_tickers": []}
    dec = td.decide(None, unread=True)
    bv = td.beta_card_view(rec, dec)
    b = rcd.banner_view(recs, {}, beta_view=bv, port_risk=_pr())
    assert b["text"].split("\n")[1] == f"- T-beta: {sw.text('changed', noun='beta')}"
    # no hold / called line when absent
    b2 = rcd.banner_view(recs, {}, beta_view={"decision": "BD"}, port_risk=_pr())
    assert b2["text"].split("\n")[1] == "- T-beta: BD"


@pytest.mark.parametrize("bad", [None, {}, {"text": 5}, {"text": ""}, "x", 3])
def test_banner_malformed_volatility_and_tail_decision_falls_back_to_the_rule_text(bad):
    recs = [{"type": "volatility", "priority": "HIGH", "title": "V"},
            {"type": "tail_risk", "priority": "MEDIUM", "title": "T"}]
    b = rcd.banner_view(recs, {"volatility": bad, "tail_risk": bad}, beta_view=None,
                        port_risk=_pr())
    body = b["text"].split("\n")[1:]
    assert body == [f"- V: {rcd.VOLATILITY_TEXT}", f"- T: {rcd.TAIL_TEXT}"]


def test_banner_missing_decision_reads_this_check_couldnt_run():
    recs = [{"type": "beta", "priority": "HIGH", "title": "B"},
            {"type": "sharpe", "priority": "HIGH", "title": "S"},
            {"type": "volatility", "priority": "HIGH", "title": "V"},
            {"type": "drawdown", "priority": "HIGH", "title": "D"},
            {"type": "tail_risk", "priority": "HIGH", "title": "T"}]
    for bv in (None, {}, {"decision": 5}, "x"):
        b = rcd.banner_view(recs, None, beta_view=bv, port_risk=_pr())
        body = b["text"].split("\n")[1:]
        assert body[0] == f"- B: {td.UNCHECKED_ERROR_TEXT}"
        assert body[1] == "- S: No Sharpe decision today: this check couldn't run."
        assert body[2] == f"- V: {rcd.VOLATILITY_TEXT}"      # N3: no rule, whatever the decision
        assert body[3] == "- D: No drawdown decision today: this check couldn't run."
        assert body[4] == f"- T: {rcd.TAIL_TEXT}"


def test_banner_lines_plus_unmeasured_appends_last_line():
    recs = [{"type": "sharpe", "priority": "HIGH", "title": "S"}]
    dec = rcd.decide_cards(recs, {})
    b = rcd.banner_view(recs, dec, beta_view=None, port_risk=_pr(beta=None))
    assert b["tone"] == "warning"
    # B2: with card lines the last line must NOT claim "no card fires"
    assert b["text"].split("\n")[-1] == (
        "beta couldn't be measured, so there is no decision on it.")
    assert "No risk-metric card fires" not in b["text"]
    two = rcd.banner_view(recs, dec, beta_view=None, port_risk=_pr(beta=None, sharpe=None))
    assert two["text"].split("\n")[-1] == (
        "beta and Sharpe couldn't be measured, so there is no decision on them.")
    assert b["text"].split("\n")[1].startswith("- S: ")
    # Review note 2: a blank line separates the last bullet from the sentence (else markdown
    # glues it onto the bullet as a lazy continuation).
    assert "\n\nbeta couldn't be measured" in b["text"]


def test_banner_never_raises_on_garbage():
    for recs in ([None, 3, "x", {"type": "beta"}, {"type": "beta", "priority": "HIGH"}],):
        b = rcd.banner_view(recs, "bad", beta_view=3, port_risk="bad")
        assert b["tone"] in ("info", "warning", "success")
        assert isinstance(b["text"], str)


# -- boundary agreement with risk_advisor ---------------------------------------------

def _beta_view_for(recs):
    rec = td.find_beta_rec(recs)
    return td.beta_card_view(rec, td.decide(None)) if rec else None


def _banner_has(recs, port_risk, rtype):
    cover = {}
    decisions = rcd.decide_cards(recs, cover)
    b = rcd.banner_view(recs, decisions, beta_view=_beta_view_for(recs), port_risk=port_risk)
    title = find_rec(recs, rtype)["title"] if find_rec(recs, rtype) else None
    return title is not None and f"- {title}:" in b["text"]


_E, _C = PORTFOLIO_BETA_ELEVATED, PORTFOLIO_BETA_CEILING


@pytest.mark.parametrize("beta", [_E, _E + _EPS, _C, _C + _EPS, _E - 0.2, _C + 0.4])
def test_beta_boundaries_agree(beta):
    recs = _recs(beta=beta)
    port_risk = make_risk_advisor_inputs(_ONE_ROW, beta=beta)[2]
    fires = _hot(recs, "beta")
    assert fires == (beta > _E)
    assert _banner_has(recs, port_risk, "beta") == fires
    label, color = rcd.beta_tile(beta)
    assert label.startswith("Above") == fires
    assert (color == "inverse") == (beta > _C)
    if fires:
        assert (find_rec(recs, "beta")["priority"] == "HIGH") == (beta > _C)


@pytest.mark.parametrize("vol", [PORTFOLIO_VOL_MEDIUM_PCT, PORTFOLIO_VOL_MEDIUM_PCT + _EPS,
                                 PORTFOLIO_VOL_HIGH_PCT, PORTFOLIO_VOL_HIGH_PCT + _EPS, 10.0])
def test_volatility_boundaries_agree(vol):
    recs = _recs(ann_volatility=vol)
    port_risk = make_risk_advisor_inputs(_ONE_ROW, ann_volatility=vol)[2]
    fires = _hot(recs, "volatility")
    assert fires == (vol > PORTFOLIO_VOL_MEDIUM_PCT)
    assert _banner_has(recs, port_risk, "volatility") == fires
    label, color = rcd.vol_tile(vol)
    assert label.startswith("Above") == fires
    assert color == "off"


@pytest.mark.parametrize("sh", [SHARPE_HIGH_RISK_MAX, SHARPE_HIGH_RISK_MAX - _EPS,
                                SHARPE_MEDIUM_RISK_MAX, SHARPE_MEDIUM_RISK_MAX - _EPS,
                                SHARPE_STRONG_MIN, SHARPE_STRONG_MIN - _EPS, -0.5])
def test_sharpe_boundaries_agree(sh):
    recs = _recs(sharpe=sh)
    port_risk = make_risk_advisor_inputs(_ONE_ROW, sharpe=sh)[2]
    fires = _hot(recs, "sharpe")
    assert fires == (sh < SHARPE_MEDIUM_RISK_MAX)
    assert _banner_has(recs, port_risk, "sharpe") == fires
    label, color = rcd.sharpe_tile(sh)
    assert label.startswith("Below") == fires
    assert (color == "inverse") == fires
    ok = find_rec(recs, "ok_sharpe") is not None
    assert ok == (sh >= SHARPE_STRONG_MIN)
    assert (color == "normal") == ok
    if not fires and not ok:
        assert color == "off"


@pytest.mark.parametrize("dd", [PORTFOLIO_DRAWDOWN_OK_MIN, PORTFOLIO_DRAWDOWN_OK_MIN + _EPS,
                                PORTFOLIO_DRAWDOWN_ACTION_MAX, PORTFOLIO_DRAWDOWN_ACTION_MAX - _EPS,
                                PORTFOLIO_DRAWDOWN_HIGH_MAX, PORTFOLIO_DRAWDOWN_HIGH_MAX - _EPS,
                                -15.0, -2.0])
def test_drawdown_boundaries_agree(dd):
    recs = _recs(max_drawdown=dd)
    port_risk = make_risk_advisor_inputs(_ONE_ROW, max_drawdown=dd)[2]
    fires = _hot(recs, "drawdown")
    assert fires == (dd < PORTFOLIO_DRAWDOWN_ACTION_MAX)
    assert _banner_has(recs, port_risk, "drawdown") == fires
    label, color = rcd.dd_tile(dd)
    assert label.startswith("Below") == fires
    assert label.startswith("Shallower") == (find_rec(recs, "ok_drawdown") is not None)
    assert color == "off"
    if fires:
        assert label.startswith(f"Below {PORTFOLIO_DRAWDOWN_HIGH_MAX:g}%") == (
            find_rec(recs, "drawdown")["priority"] == "HIGH")


@pytest.mark.parametrize("ratio", [TAIL_RATIO_ACTION_MIN, TAIL_RATIO_ACTION_MIN + 0.01,
                                   TAIL_RATIO_HIGH_MIN, TAIL_RATIO_HIGH_MIN + 0.01, 1.2])
def test_tail_boundaries_agree(ratio):
    var = -10.0
    recs = _recs(var_95_pct=var, cvar_95_pct=var * ratio)
    port_risk = make_risk_advisor_inputs(_ONE_ROW, var_95_pct=var, cvar_95_pct=var * ratio)[2]
    fires = _hot(recs, "tail_risk")
    assert fires == (abs(var * ratio) / abs(var) > TAIL_RATIO_ACTION_MIN)   # risk_advisor's operator
    assert _banner_has(recs, port_risk, "tail_risk") == fires


def test_pinned_card_edges_in_risk_advisor():
    # the card predicates the tiles mirror: strict > / < at every edge.
    assert not _hot(_recs(beta=_E), "beta") and _hot(_recs(beta=_E + _EPS), "beta")
    assert not _hot(_recs(ann_volatility=PORTFOLIO_VOL_MEDIUM_PCT), "volatility")
    assert not _hot(_recs(sharpe=SHARPE_MEDIUM_RISK_MAX), "sharpe")
    assert not _hot(_recs(max_drawdown=PORTFOLIO_DRAWDOWN_ACTION_MAX), "drawdown")


# -- tiles ----------------------------------------------------------------------------

def test_tile_labels_exact():
    assert rcd.beta_tile(_C + 0.5) == (f"Above the {_C:.1f} ceiling", "inverse")
    assert rcd.beta_tile((_E + _C) / 2) == (f"Above the {_E:.1f} target", "off")
    assert rcd.beta_tile(0.5) == (f"At or below the {_E:.1f} target", "off")
    assert rcd.vol_tile(PORTFOLIO_VOL_HIGH_PCT + 1) == (f"Above {PORTFOLIO_VOL_HIGH_PCT:g}%", "off")
    assert rcd.vol_tile(PORTFOLIO_VOL_MEDIUM_PCT + 1) == (f"Above {PORTFOLIO_VOL_MEDIUM_PCT:g}%", "off")
    assert rcd.vol_tile(1.0) == (f"At or below {PORTFOLIO_VOL_MEDIUM_PCT:g}%", "off")
    assert rcd.sharpe_tile(0.0) == (f"Below {SHARPE_HIGH_RISK_MAX:.1f}", "inverse")
    assert rcd.sharpe_tile(SHARPE_HIGH_RISK_MAX) == (f"Below {SHARPE_MEDIUM_RISK_MAX:.1f}", "inverse")
    assert rcd.sharpe_tile(SHARPE_STRONG_MIN) == (f"{SHARPE_STRONG_MIN:.1f} or above", "normal")
    assert rcd.sharpe_tile(SHARPE_MEDIUM_RISK_MAX) == (
        f"{SHARPE_MEDIUM_RISK_MAX:.1f} to {SHARPE_STRONG_MIN:.1f}", "off")
    assert rcd.dd_tile(PORTFOLIO_DRAWDOWN_HIGH_MAX - 1)[0] == f"Below {PORTFOLIO_DRAWDOWN_HIGH_MAX:g}%"
    assert rcd.dd_tile(PORTFOLIO_DRAWDOWN_ACTION_MAX - 1)[0] == f"Below {PORTFOLIO_DRAWDOWN_ACTION_MAX:g}%"
    assert rcd.dd_tile(PORTFOLIO_DRAWDOWN_OK_MIN + 1)[0] == (
        f"Shallower than {PORTFOLIO_DRAWDOWN_OK_MIN:g}%")
    assert rcd.dd_tile(PORTFOLIO_DRAWDOWN_OK_MIN)[0] == (
        f"Between {PORTFOLIO_DRAWDOWN_ACTION_MAX:g}% and {PORTFOLIO_DRAWDOWN_OK_MIN:g}%")


@pytest.mark.parametrize("fn", [rcd.beta_tile, rcd.vol_tile, rcd.sharpe_tile, rcd.dd_tile])
@pytest.mark.parametrize("bad", [None, float("nan"), "x", True])
def test_tiles_none_for_unmeasured(fn, bad):
    assert fn(bad) is None


def test_tile_labels_never_lead_with_a_sign():
    # st.metric reads a leading "-" / "+" as a down / up arrow
    for v in (PORTFOLIO_DRAWDOWN_HIGH_MAX - 1, PORTFOLIO_DRAWDOWN_ACTION_MAX - 1, -15.0, -2.0):
        assert rcd.dd_tile(v)[0][0] not in "+-−"


def test_plan_tile_labels_and_badge_colour():
    hi, el, wm = rcd.plan_tile_labels()
    w, s = severity.style(severity.WATCH), severity.style(severity.STEADY)
    assert hi == f"{w['icon']} High" and el == f"{w['icon']} Elevated"
    assert wm == f"{s['icon']} Well Managed"
    assert "🔴" not in hi + el + wm
    assert rcd.ROOT_BADGE_COLOUR == w["color"]


# -- tooltips -------------------------------------------------------------------------

_TIPS = {
    "beta": rcd.PORTFOLIO_BETA_TIP, "vol": rcd.PORTFOLIO_VOL_TIP,
    "cvar": rcd.PORTFOLIO_CVAR_TIP, "dd": rcd.PORTFOLIO_MAX_DD_TIP,
    "sharpe": rcd.PORTFOLIO_SHARPE_TIP, "sortino": rcd.PORTFOLIO_SORTINO_TIP,
}
_BANNED_TIP_LITERALS = ("≤ 1.2", "> 1.5", "1.3–1.8", "~15%", "20–35%", "1.2× VaR", "2.0× VaR",
                        "Professional risk managers", "review position sizing and stop discipline")


def test_tooltips_carry_the_formatted_constants():
    b = rcd.PORTFOLIO_BETA_TIP
    for s in (f"{_E:.1f}", f"{_C:.1f}", f"{TICKER_BETA_CRITICAL:.1f}", str(RISK_OFF_TREND_MA),
              f"{RISK_OFF_VIX_LEVEL:g}", "risk-off trim", "📈 Grow Today", "🏠 Act Today",
              "a different calculation from the \"×\" multiplier on 🏠 Home's fragility gauge"):
        assert s in b, s
    v = rcd.PORTFOLIO_VOL_TIP
    assert f"{PORTFOLIO_VOL_MEDIUM_PCT:g}%" in v and f"{PORTFOLIO_VOL_HIGH_PCT:g}%" in v
    c = rcd.PORTFOLIO_CVAR_TIP
    assert f"{TAIL_RATIO_ACTION_MIN:.1f}" in c and f"{TAIL_RATIO_HIGH_MIN:.1f}" in c
    d = rcd.PORTFOLIO_MAX_DD_TIP
    for k in (PORTFOLIO_DRAWDOWN_OK_MIN, PORTFOLIO_DRAWDOWN_ACTION_MAX, PORTFOLIO_DRAWDOWN_HIGH_MAX):
        assert f"{k:g}%" in d
    hi = abs(PORTFOLIO_DRAWDOWN_HIGH_MAX)
    assert f"+{hi / (1 - hi / 100):.0f}%" in d
    assert "A portfolio drawdown sells nothing on its own." in d
    assert "held stop" not in d.lower()
    s = rcd.PORTFOLIO_SHARPE_TIP
    for k in (SHARPE_HIGH_RISK_MAX, SHARPE_MEDIUM_RISK_MAX, SHARPE_STRONG_MIN):
        assert f"{k:.1f}" in s
    assert "A low Sharpe sells nothing on its own." in s
    assert "No app decision reads it." in rcd.PORTFOLIO_SORTINO_TIP


@pytest.mark.parametrize("name", sorted(_TIPS))
def test_tooltips_have_no_banned_literals(name):
    t = _TIPS[name]
    assert t.strip()
    for lit in _BANNED_TIP_LITERALS:
        assert lit not in t, lit


# -- phrase guard over every produced text --------------------------------------------

def _all_texts() -> list[str]:
    out = [sw.text("changed", noun=n) for n in ("beta", "Sharpe", "drawdown")]
    out += list(_TIPS.values())
    out += [rcd.UNCHECKED_BETA_TEXT]
    out += [t for t in rcd.plan_tile_labels()]
    names = ("AAA", "BBB", "CCC")
    for rt in rcd.METRIC_TYPES:
        for cover in (None, {}, "bad", {"AAA": _EXIT}, {"AAA": _EXIT, "BBB": _SALE},
                      {"BBB": _SALE}):
            for unread in (False, True):
                for nm in (names, ()):
                    for cond in (None, {"AAA"}, {"CCC", "aaa"}):
                        d = rcd.decide_card(rt, nm, cover, unread=unread, conditional=cond)
                        out.append(d["text"])
                        if d["hold_line"]:
                            out.append(d["hold_line"])
    for rt in ("ok_beta", "ok_sharpe", "ok_drawdown"):
        out.append(rcd.ok_caption({"type": rt}, beta_decision={"text": td.NO_TRIM_TEXT}))
        out.append(rcd.ok_caption({"type": rt}))
    for pr in (None, _ALL, _pr(beta=None)):
        for recs in (None, [], [{"type": "sharpe", "priority": "HIGH", "title": "Sharpe 0.30"},
                                {"type": "tail_risk", "priority": "HIGH", "title": "Fat Tail"}]):
            out.append(rcd.banner_view(recs, rcd.decide_cards(recs, {}), beta_view=None,
                                       port_risk=pr)["text"])
    for v in (0.5, 1.35, 1.5, 12.0, 27.0, 40.0, 0.3, 0.6, 0.9, 1.2, -5.0, -15.0, -25.0, -40.0):
        for fn in (rcd.beta_tile, rcd.vol_tile, rcd.sharpe_tile, rcd.dd_tile):
            r = fn(v)
            if r:
                out.append(r[0])
    return out


_BANNED_PATTERNS = (r"\$", r"\*\*", r"\d+ sh", r"consider", r"Sell ", r"Trim ", r"Buy ")
_BANNED_RANGES = ("5–8%", "1.3–1.4", "0.2–0.3", "5–10%", "0.15–0.30", "8–10%")


def test_phrase_guard_over_every_text():
    texts = _all_texts()
    assert len(texts) > 100
    for t in texts:
        assert isinstance(t, str) and t.strip()
        for pat in _BANNED_PATTERNS:
            assert not re.search(pat, t, flags=re.IGNORECASE if pat == "consider" else 0), (pat, t)
        for lit in _BANNED_RANGES:
            assert lit not in t, (lit, t)
        low = t.lower()
        for phrase in _ca._DISCLAIMER_PHRASES:
            assert phrase not in low, (phrase, t)


def test_every_decision_text_states_a_decision_or_no_decision():
    for rt in rcd.METRIC_TYPES:
        for cover in (None, {}, "bad", {"AAA": _EXIT}):
            t = rcd.decide_card(rt, ("AAA",), cover)["text"]
            assert t.startswith("No "), t


def test_no_text_prints_a_nan():
    for t in _all_texts():
        assert "nan" not in t.lower().split()


# -- B1: a report-day MAYBE trim is not "sells none" -----------------------------------

COND = "has a conditional trim on {t} (it applies only if the company hasn't reported yet)"


@pytest.mark.parametrize("rtype", ["sharpe", "drawdown"])
def test_conditional_trim_never_reads_sells_none(rtype):
    d = rcd.decide_card(rtype, ("AAA",), {}, conditional={"AAA"})
    assert "sells none of AAA" not in d["text"]
    assert "conditional trim on AAA" in d["text"]
    assert (d["state"], d["reason"]) == ("act_sells", "act")
    lead = SHARPE_LEAD if rtype == "sharpe" else DD_LEAD
    assert d["text"] == f"{lead} 🏠 Act Today {COND.format(t='AAA')}."


def test_conditional_mixed_exit_conditional_and_rest():
    d = rcd.decide_card("sharpe", ("EEE", "CCC", "RRR"), {"EEE": _EXIT}, conditional=["ccc"])
    assert d["text"] == (SHARPE_LEAD + " 🏠 Act Today exits EEE and " + COND.format(t="CCC")
                         + "; it sells none of RRR.")


def test_conditional_all_clauses_join_with_commas_and_last_and():
    d = rcd.decide_card("sharpe", ("EEE", "SSS", "CCC"), {"EEE": _EXIT, "SSS": _SALE},
                        conditional={"CCC"})
    assert d["text"] == (SHARPE_LEAD + " 🏠 Act Today exits EEE, sells SSS and "
                         + COND.format(t="CCC") + ".")


def test_a_cover_entry_wins_over_conditional():
    d = rcd.decide_card("sharpe", ("AAA",), {"AAA": _SALE}, conditional={"AAA"})
    assert d["text"] == SHARPE_LEAD + " 🏠 Act Today sells AAA today."
    assert "conditional" not in d["text"]


def test_conditional_names_outside_the_card_are_ignored():
    d = rcd.decide_card("sharpe", ("AAA",), {}, conditional={"ZZZ"})
    assert d["state"] == "no_sale"
    assert d["text"] == SHARPE_LEAD + " 🏠 Act Today sells none of AAA today."


@pytest.mark.parametrize("cond", [None, 3, 4.5, object(), [], (), set(), frozenset()])
def test_conditional_none_or_non_iterable_is_exactly_the_old_behaviour(cond):
    for rt in ("sharpe", "drawdown"):
        for cover in (None, {}, {"AAA": _EXIT}, {"AAA": _SALE}, "bad"):
            for names in (("AAA", "BBB"), ()):
                old = rcd.decide_card(rt, names, cover)
                assert rcd.decide_card(rt, names, cover, conditional=cond) == old


def test_conditional_does_not_change_unchecked_unread_or_no_rule_states():
    assert rcd.decide_card("sharpe", ("AAA",), None, conditional={"AAA"})["state"] == "unchecked"
    assert rcd.decide_card("sharpe", ("AAA",), {}, unread=True,
                           conditional={"AAA"})["state"] == "unread"
    assert rcd.decide_card("volatility", ("AAA",), {}, conditional={"AAA"})["text"] == VOL


def test_conditional_hold_line_rules_unchanged():
    d = rcd.decide_card("sharpe", ("AAA", "BBB"), {}, conditional={"AAA"})
    assert d["hold_line"] == ("Adds held: 📈 Grow Today adds nothing to AAA and BBB while this "
                              "card names them.")
    assert rcd.decide_card("drawdown", ("AAA",), {}, conditional={"AAA"})["hold_line"] is None


def test_decide_cards_passes_conditional_through():
    items = [{"type": "sharpe", "priority": "HIGH", "root_tickers": [{"ticker": "aaa"}]}]
    out = rcd.decide_cards(items, {}, conditional={"AAA"})
    assert "conditional trim on AAA" in out["sharpe"]["text"]
    assert rcd.decide_cards(items, {}) == rcd.decide_cards(items, {}, conditional=None)


# -- B3: no drawdown text claims every holding has a held stop --------------------------

def test_no_drawdown_text_claims_a_held_stop():
    texts = [rcd.DRAWDOWN_LEAD, rcd.OK_DRAWDOWN_TEXT, rcd.PORTFOLIO_MAX_DD_TIP]
    for cover in (None, {}, {"AAA": _EXIT}, {"AAA": _SALE}):
        texts.append(rcd.decide_card("drawdown", ("AAA", "BBB"), cover)["text"])
    for t in texts:
        assert "held stop" not in t.lower(), t


# -- N1: the unread flag fails toward unread --------------------------------------------

@pytest.mark.parametrize("flag", [True, 1, "yes", "False", [1], object()])
def test_unread_truthy_non_false_reads_unread(flag):
    assert rcd.decide_card("sharpe", ("AAA",), {}, unread=flag)["state"] == "unread"


@pytest.mark.parametrize("flag", [False, None])
def test_unread_false_or_none_is_not_unread(flag):
    assert rcd.decide_card("sharpe", ("AAA",), {}, unread=flag)["state"] != "unread"


def test_unread_numpy_bool():
    np = pytest.importorskip("numpy")
    assert rcd.decide_card("sharpe", ("AAA",), {}, unread=np.bool_(True))["state"] == "unread"
    assert rcd.decide_card("sharpe", ("AAA",), {}, unread=np.bool_(False))["state"] != "unread"


def test_unread_flag_that_raises_reads_unread():
    class Boom:
        def __bool__(self):
            raise RuntimeError("x")

    assert rcd.decide_card("drawdown", ("AAA",), {}, unread=Boom())["state"] == "unread"
    assert rcd.decide_card("drawdown", ("AAA",), {}, unread=Boom())["text"] == sw.text(
        "changed", noun="drawdown")


# -- N2: the unread beta decision stands alone on the OK caption ------------------------

def test_ok_beta_caption_unread_decision_is_the_text_alone():
    dec = td.decide(None, unread=True)
    assert dec["state"] == "unread"
    assert rcd.ok_caption({"type": "ok_beta"}, beta_decision=dec) == sw.text("changed", noun="beta")


def test_ok_beta_caption_other_states_keep_the_lead():
    cap = rcd.ok_caption({"type": "ok_beta"}, beta_decision={"state": "no_trim", "text": "T."})
    assert cap.startswith("Portfolio beta is at or below the") and cap.endswith(" T.")


# -- N4: Sharpe values read with one decimal everywhere ---------------------------------

def test_sharpe_values_use_one_decimal_everywhere():
    assert rcd.sharpe_tile(0.0)[0] == "Below 0.4"
    assert rcd.sharpe_tile(0.5)[0] == "Below 0.8"
    assert rcd.sharpe_tile(0.9)[0] == "0.8 to 1.0"
    assert rcd.sharpe_tile(1.2)[0] == "1.0 or above"
    assert "at or above 1.0," in rcd.OK_SHARPE_TEXT
    for k in ("0.4", "0.8", "1.0"):
        assert k in rcd.PORTFOLIO_SHARPE_TIP


def test_two_conditional_names_read_plural():
    d = rcd.decide_card("sharpe", ["AAA", "BBB"], {}, conditional={"AAA", "BBB"})
    assert "has conditional trims on AAA and BBB (each applies only if that company" in d["text"]
    assert "sells none of" not in d["text"]

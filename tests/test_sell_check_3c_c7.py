"""Sell-check batch 3C, chunk C7 (spec docs/plans/sell-check-unread-3c.md).

RegimeDisplayTidy (1): `regime_read.posture_icon` / `posture_color` make the Market-Risk
Posture read "?" / grey (never a sunny Steady on a green gauge) when the market regime is
only partly known or not measured; Summary and Risk Analysis share the one decision.
ForwardSimRegimePartial: the forward simulator's risk-off overlay says "unknown", not
"would not arm", when a regime leg (VIX, or an S&P 500 history long enough for the
200-day check) couldn't be read and the other leg doesn't trip.

app.py is never imported: its wiring is pinned by source / AST. No network, no DB.
"""
from __future__ import annotations

import ast
import pathlib

import pandas as pd
import pytest

from stock_analyzer import exit_advisor, forward_sim, regime_read
from tests._ast_cache import parse_file_cached

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP_SRC = (ROOT / "app.py").read_text(encoding="utf-8")

_GREY = "#9ca3af"
_MA = exit_advisor.RISK_OFF_TREND_MA
_VIX = exit_advisor.RISK_OFF_VIX_LEVEL


def _posture(score, state="measured", emoji="E"):
    return {"score": score, "emoji": emoji, "regime_state": state}


# ══════════════════════════ posture_icon ═════════════════════════════════════════════
def test_icon_measured_score_zero_is_the_sun_override():
    assert regime_read.posture_icon(_posture(0, emoji="🛡️")) == "☀️"


@pytest.mark.parametrize("score", [1, 2, 3])
def test_icon_measured_other_scores_use_the_postures_own_emoji(score):
    assert regime_read.posture_icon(_posture(score, emoji="X")) == "X"


@pytest.mark.parametrize("state", ["partial", "not_measured", "weird", None, ""])
@pytest.mark.parametrize("score", [0, 1, 2, 3])
def test_icon_unmeasured_states_read_as_unknown(state, score):
    assert regime_read.posture_icon(_posture(score, state=state)) == "❔"


@pytest.mark.parametrize("bad", [None, "x", 3, [], ("a",)])
def test_icon_non_dict_is_unknown_and_never_raises(bad):
    assert regime_read.posture_icon(bad) == "❔"


def test_icon_missing_state_key_is_unknown():
    assert regime_read.posture_icon({"score": 0, "emoji": "E"}) == "❔"


@pytest.mark.parametrize("emoji", [None, 5, ""])
def test_icon_measured_with_a_bad_emoji_falls_back_to_unknown(emoji):
    p = {"score": 2, "regime_state": "measured", "emoji": emoji}
    assert regime_read.posture_icon(p) == "❔"   # a blank icon would be worse than "?"
    assert regime_read.posture_icon({"score": 2, "regime_state": "measured"}) == "❔"


def test_icon_on_real_postures():
    for state, want_zero in (("measured", "☀️"), ("partial", "❔"), ("not_measured", "❔")):
        p = exit_advisor.market_risk_posture(
            {"severity": "calm"}, risk_off=False, regime_state=state)
        assert p["score"] == 0
        assert regime_read.posture_icon(p) == want_zero
    p2 = exit_advisor.market_risk_posture(
        {"severity": "fragile"}, risk_off=True, regime_state="measured")
    assert regime_read.posture_icon(p2) == p2["emoji"]


# ══════════════════════════ posture_color ════════════════════════════════════════════
@pytest.mark.parametrize("score,want", [
    (0, "#22c55e"), (1, "#22c55e"), (2, "#f59e0b"), (3, "#ef4444"),
])
def test_color_measured_map_is_exact(score, want):
    assert regime_read.posture_color(_posture(score)) == want


@pytest.mark.parametrize("state", ["partial", "not_measured", "weird", None])
def test_color_unmeasured_is_grey(state):
    for score in (0, 1, 2, 3):
        assert regime_read.posture_color(_posture(score, state=state)) == _GREY


@pytest.mark.parametrize("bad", [None, "x", 3, [], {}])
def test_color_non_dict_or_empty_is_grey(bad):
    assert regime_read.posture_color(bad) == _GREY


@pytest.mark.parametrize("score", [-1, 4, None, "2", 1.5, True])
def test_color_score_outside_zero_to_three_is_grey(score):
    p = {"score": score, "regime_state": "measured", "emoji": "E"}
    # bool True == 1 as a dict key; it is not a real score, so it must not read green.
    assert regime_read.posture_color(p) == _GREY


def test_color_on_real_postures():
    got = {}
    for state in ("measured", "partial", "not_measured"):
        p = exit_advisor.market_risk_posture(
            {"severity": "calm"}, risk_off=False, regime_state=state)
        got[state] = regime_read.posture_color(p)
    assert got == {"measured": "#22c55e", "partial": _GREY, "not_measured": _GREY}


# ══════════════════════════ forward_sim ══════════════════════════════════════════════
def _frame(closes):
    close = pd.Series([float(c) for c in closes])
    return pd.DataFrame({"Close": close, "SMA_50": close.rolling(50).mean()})


def _flat(n, level=100.0):
    return _frame([level] * n)


def _port():
    return pd.DataFrame([{
        "Ticker": "AAA", "Sector": "Semiconductors", "Shares": 10.0,
        "Avg Cost": 50.0, "Price": 100.0, "Market Value": 1000.0,
        "P&L ($)": 500.0, "P&L (%)": 100.0, "Weight (%)": 100.0, "Stop": 80.0,
    }])


def _held():
    return {"AAA": {"df": _flat(80), "atr": 1.0, "position_age_days": 400,
                    "material_add_age_days": None, "risk_metrics": {"beta": 1.0}}}


def _scn(spy_move):
    return {"id": "t", "label": "t", "spy_move": float(spy_move), "sector_key": None}


def _sim(spy_move, *, spy_n, vix, frag="fragile"):
    spy = None if spy_n is None else _flat(spy_n)
    return forward_sim.simulate(
        _scn(spy_move), _port(), _held(), spy_trend_df=spy, vix_level=vix,
        fragility={"severity": frag}, portfolio_beta=1.0,
    )


def test_vix_unread_and_trend_not_tripping_is_unknown_not_would_not_arm():
    out = _sim(5.0, spy_n=250, vix=None)          # shocked S&P ends ABOVE its average
    ro = out["risk_off"]
    assert ro["available"] is True and ro["armed"] is False
    assert ro["regime_unread"] == ["vix"]
    text = forward_sim.risk_off_unknown_text(ro)
    assert text is not None
    assert text == (
        "🛡️ Risk-off overlay: **unknown** — VIX couldn't be read this session, and a VIX "
        f"reading of {_VIX:g} or more would trip the regime leg on its own, so whether it would arm "
        "in this scenario is unknown (not “it would not”). "
        f"The shocked S&P 500 is not below its {_MA}-day average."
    )


def test_short_sp500_history_with_calm_vix_is_unknown_with_short_history_lead():
    out = _sim(5.0, spy_n=_MA - 50, vix=15.0)     # frame exists but shorter than the MA
    ro = out["risk_off"]
    assert ro["available"] is True and ro["armed"] is False
    assert ro["regime_unread"] == ["trend"]
    assert ro["regime_unread_why"] == "short_history"
    assert forward_sim.risk_off_unknown_text(ro) == (
        "🛡️ Risk-off overlay: **unknown** — the S&P 500's history was too short for the "
        f"{_MA}-day check this session, so whether it would arm in this scenario is "
        f"unknown (not “it would not”). Today's VIX is below {_VIX:g}."
    )


def test_trend_unread_without_short_history_uses_the_one_year_lead():
    ro = {"available": True, "armed": False, "regime_unread": ["trend"],
          "regime_unread_why": "no_data"}
    text = forward_sim.risk_off_unknown_text(ro)
    assert text.startswith(
        "🛡️ Risk-off overlay: **unknown** — the S&P 500's 1-year history couldn't be read "
        "this session, so")
    assert text.endswith(f"Today's VIX is below {_VIX:g}.")


def test_both_legs_unread_text_both_forms():
    short = forward_sim.risk_off_unknown_text({
        "available": True, "armed": False, "regime_unread": ["trend", "vix"],
        "regime_unread_why": "short_history"})
    assert short == (
        "🛡️ Risk-off overlay: **unknown** — neither VIX nor a long enough S&P 500 history "
        "could be read this session, so whether it would arm in this scenario is unknown "
        "(not “it would not”)."
    )
    other = forward_sim.risk_off_unknown_text({
        "available": True, "armed": False, "regime_unread": ["trend", "vix"],
        "regime_unread_why": "no_data"})
    assert other == (
        "🛡️ Risk-off overlay: **unknown** — neither VIX nor the S&P 500's 1-year history "
        "could be read this session, so whether it would arm in this scenario is unknown "
        "(not “it would not”)."
    )


def test_simulate_both_legs_unread_via_short_history_and_no_vix():
    out = _sim(5.0, spy_n=_MA - 50, vix=None)
    ro = out["risk_off"]
    assert sorted(ro["regime_unread"]) == ["trend", "vix"]
    assert forward_sim.risk_off_unknown_text(ro) is not None


def test_both_legs_read_and_calm_has_no_unknown_text():
    out = _sim(5.0, spy_n=250, vix=15.0)
    ro = out["risk_off"]
    assert ro["armed"] is False
    assert ro["regime_unread"] == []
    assert forward_sim.risk_off_unknown_text(ro) is None


def test_a_tripping_trend_with_vix_unread_is_armed_and_not_unknown():
    out = _sim(-20.0, spy_n=250, vix=None)
    ro = out["risk_off"]
    assert ro["armed"] is True
    assert ro["regime_unread"] == ["vix"]         # still recorded ...
    assert forward_sim.risk_off_unknown_text(ro) is None   # ... but an armed leg is known


def test_unavailable_overlay_keeps_its_own_branch():
    out = _sim(5.0, spy_n=None, vix=None)
    ro = out["risk_off"]
    assert ro["available"] is False
    assert forward_sim.risk_off_unknown_text(ro) is None


@pytest.mark.parametrize("bad", [
    None, "x", 3, [], {},
    {"available": True, "armed": False},                                   # key missing
    {"available": True, "armed": False, "regime_unread": None},
    {"available": True, "armed": False, "regime_unread": "vix"},
    {"available": True, "armed": False, "regime_unread": []},
    {"available": False, "armed": False, "regime_unread": ["vix"]},
    {"available": True, "armed": True, "regime_unread": ["vix"]},
])
def test_unknown_text_is_none_for_every_non_unknown_shape(bad):
    assert forward_sim.risk_off_unknown_text(bad) is None


def test_the_curly_quotes_match_the_existing_app_captions():
    assert "(not “it would not”)" in _APP_SRC
    for s in (
        forward_sim.risk_off_unknown_text(
            {"available": True, "armed": False, "regime_unread": ["vix"]}),
        forward_sim.risk_off_unknown_text(
            {"available": True, "armed": False, "regime_unread": ["trend"]}),
    ):
        assert "(not “it would not”)" in s


# ══════════════════════════ app.py wiring (source / AST) ═════════════════════════════
def _calls(attr_owner, attr):
    n = 0
    for node in ast.walk(parse_file_cached(ROOT / "app.py")):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == attr
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == attr_owner):
            n += 1
    return n


def test_app_calls_posture_icon_twice_and_posture_color_once():
    assert _calls("regime_read", "posture_icon") >= 2
    assert _calls("regime_read", "posture_color") == 1


def test_app_has_no_inline_sun_override_left():
    assert '"☀️" if' not in _APP_SRC


def test_app_has_no_inline_posture_color_map_left():
    assert '{0: "#22c55e", 1: "#22c55e"' not in _APP_SRC


def test_app_calls_risk_off_unknown_text():
    assert _calls("_fsim", "risk_off_unknown_text") == 1


def test_unknown_branch_comes_before_would_not_arm_in_the_overlay_chain():
    i_unknown = _APP_SRC.index("elif _fs_ro_unknown:")
    i_would_not = _APP_SRC.index("Risk-off overlay: would not arm in this scenario.")
    i_unavailable = _APP_SRC.index("if not _fs_ro[\"available\"]:")
    assert i_unavailable < i_unknown < i_would_not
    # and the decision input is computed before the chain starts
    assert _APP_SRC.index("_fs_ro_unknown = _fsim.risk_off_unknown_text(_fs_ro)") < i_unavailable

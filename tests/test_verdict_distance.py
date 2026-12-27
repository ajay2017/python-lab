"""A8 R1: ``verdict_distance.compute`` is the "What would change this signal?"
block moved out of app.py with no change in behaviour.

``_reference`` below is a literal transcription of app.py as of HEAD c753d8a9
(lines 32286-32333), adapted only to return the same dict, so any drift in the
module shows against it.
"""
from __future__ import annotations

import pathlib
import sys

import pytest

from stock_analyzer import constants as C
from stock_analyzer import verdict_distance as vd
from stock_analyzer.constants import (
    COMPOSITE_BUY,
    COMPOSITE_HOLD,
    COMPOSITE_SELL,
    COMPOSITE_STRONG_BUY,
    COMPOSITE_WEIGHTS,
)
from stock_analyzer.util import numeric_or

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_NAN = float("nan")


def _reference(r):
    _composite = numeric_or(r.get("total"), 0)
    _t_sc   = numeric_or(r.get("t_score"), 50)
    _bq_sc  = numeric_or(r.get("bq_score", r.get("f_score")), 50)
    _val_sc = numeric_or(r.get("val_score"), 50)
    _s_sc   = numeric_or(r.get("s_score"), 50)
    _verdict_ladder = [
        ("Strong Buy", COMPOSITE_STRONG_BUY),
        ("Buy",        COMPOSITE_BUY),
        ("Hold",       COMPOSITE_HOLD),
        ("Sell",       COMPOSITE_SELL),
    ]
    _current_tier = next(
        (i for i, (_, thr) in enumerate(_verdict_ladder) if _composite >= thr),
        len(_verdict_ladder),
    )
    # _pillars defined before downgrade block (downgrade reuses max-weight pillar)
    _pillars = [
        ("Technical",        _t_sc,   COMPOSITE_WEIGHTS["technical"]),
        ("Business Quality", _bq_sc,  COMPOSITE_WEIGHTS["business_quality"]),
        ("Valuation",        _val_sc, COMPOSITE_WEIGHTS["valuation"]),
        ("Sentiment",        _s_sc,   COMPOSITE_WEIGHTS["sentiment"]),
    ]
    _upgrade_info   = None
    _downgrade_info = None
    if _current_tier > 0:
        _up_label, _up_threshold = _verdict_ladder[_current_tier - 1]
        _gap_up = round(_up_threshold - _composite, 1)
        _pillar_triggers = []
        for _pname, _pscore, _pw in _pillars:
            _others = _composite - _pscore * _pw
            _needed = (_up_threshold - _others) / _pw
            _needed = round(_needed, 1)
            if 0 <= _needed <= 100 and _needed > _pscore:
                _pillar_triggers.append((_pname, _pscore, _needed, round(_needed - _pscore, 1)))
        _pillar_triggers.sort(key=lambda x: x[3])
        _upgrade_info = {"label": _up_label, "gap": _gap_up, "triggers": _pillar_triggers}
    if _current_tier < len(_verdict_ladder):
        _current_threshold = _verdict_ladder[_current_tier][1]
        _buffer            = round(_composite - _current_threshold, 1)
        _max_wt_pillar     = max(_pillars, key=lambda x: x[2])
        _downgrade_info = {
            "buffer":                _buffer,
            "current_threshold":     _current_threshold,
            "current_label":         _verdict_ladder[_current_tier][0],
            "most_impactful_pillar": _max_wt_pillar[0],
            "most_impactful_score":  _max_wt_pillar[1],
            "most_impactful_weight": _max_wt_pillar[2],
        }
    return {"composite": _composite, "upgrade": _upgrade_info, "downgrade": _downgrade_info}


_TOTALS = [None, _NAN, "x", -5, 0, 29.99, 30, 30.01, 43.99, 44, 44.01, 64.94, 64.95,
           64.99, 65, 65.01, 74.99, 75, 75.01, 100, 120]
_PILLARS = [
    (None, None, None, None),
    (0.0, 0.0, 0.0, 0.0),
    (49.9, 50, 99.9, 100),
    (100, 100, 100, 100),
    (0.0, 99.9, 50, 49.9),
    (99.9, 0.0, 100, 50),
    (50, 49.9, 0.0, 100),
    (100, 50, 49.9, 0.0),
]


def _row(total, pillars, bq_key="bq_score", with_val=True):
    t, bq, val, s = pillars
    r = {"total": total, "t_score": t, "s_score": s}
    r[bq_key] = bq
    if with_val:
        r["val_score"] = val
    return r


def _same(a, b):
    # repr first so a NaN output (never equal to itself) still compares.
    assert repr(a) == repr(b)
    assert a == b


@pytest.mark.parametrize("total", _TOTALS)
@pytest.mark.parametrize("pillars", _PILLARS)
def test_identity_with_head_block(total, pillars):
    r = _row(total, pillars)
    _same(vd.compute(r), _reference(r))


@pytest.mark.parametrize("total", _TOTALS)
@pytest.mark.parametrize("pillars", _PILLARS[:4])
def test_identity_f_score_fallback_and_missing_val(total, pillars):
    r = _row(total, pillars, bq_key="f_score", with_val=False)
    _same(vd.compute(r), _reference(r))
    r2 = dict(r)
    r2["bq_score"] = None  # key present: no f_score fallback, reads as 50
    _same(vd.compute(r2), _reference(r2))


def test_identity_empty_row():
    _same(vd.compute({}), _reference({}))


def _tiers(total):
    return vd.compute(_row(total, (50, 50, 50, 50)))


def test_strong_buy_boundary():
    out = _tiers(COMPOSITE_STRONG_BUY)
    assert out["upgrade"] is None
    assert out["downgrade"]["current_label"] == "Strong Buy"
    assert out["downgrade"]["buffer"] == 0.0
    assert out["downgrade"]["current_threshold"] == COMPOSITE_STRONG_BUY


def test_buy_boundary_and_just_below():
    out = _tiers(COMPOSITE_BUY)
    assert out["downgrade"]["current_label"] == "Buy"
    assert out["downgrade"]["buffer"] == 0.0
    assert out["upgrade"]["label"] == "Strong Buy"
    assert out["upgrade"]["gap"] == round(COMPOSITE_STRONG_BUY - COMPOSITE_BUY, 1)
    below = _tiers(COMPOSITE_BUY - 0.01)
    assert below["downgrade"]["current_label"] == "Hold"
    assert below["upgrade"]["label"] == "Buy"
    assert below["upgrade"]["gap"] == 0.0   # pins today's rounding of a 0.01 gap


def test_hold_boundary_and_just_below():
    out = _tiers(COMPOSITE_HOLD)
    assert out["downgrade"]["current_label"] == "Hold"
    assert out["downgrade"]["buffer"] == 0.0
    below = _tiers(COMPOSITE_HOLD - 0.01)
    assert below["downgrade"]["current_label"] == "Sell"
    assert below["upgrade"]["label"] == "Hold"
    assert below["upgrade"]["gap"] == 0.0


def test_sell_boundary_and_below():
    out = _tiers(COMPOSITE_SELL)
    assert out["downgrade"]["current_label"] == "Sell"
    assert out["downgrade"]["buffer"] == 0.0
    below = _tiers(COMPOSITE_SELL - 0.01)
    assert below["downgrade"] is None
    assert below["upgrade"]["label"] == "Sell"
    assert below["upgrade"]["gap"] == 0.0


def test_composite_is_the_numeric_read_of_total():
    assert vd.compute({"total": 61.5})["composite"] == 61.5
    assert vd.compute({"total": None})["composite"] == 0
    assert vd.compute({"total": "x"})["composite"] == 0


# ── trigger filter ───────────────────────────────────────────────────────────

def _triggers(total, t=50, bq=50, val=50, s=50):
    out = vd.compute({"total": total, "t_score": t, "bq_score": bq,
                      "val_score": val, "s_score": s})
    return out["upgrade"]["triggers"]


def test_needed_exactly_100_is_kept():
    total = COMPOSITE_BUY - 5
    w = COMPOSITE_WEIGHTS["technical"]
    t = 100 - (COMPOSITE_BUY - total) / w   # needed = 100.0 for Technical
    names = [x[0] for x in _triggers(total, t=t)]
    assert "Technical" in names
    tech = [x for x in _triggers(total, t=t) if x[0] == "Technical"][0]
    assert tech[2] == 100.0


def test_needed_above_100_is_dropped():
    names = [x[0] for x in _triggers(COMPOSITE_BUY - 5, t=100)]
    assert "Technical" not in names


def test_needed_below_zero_is_dropped():
    names = [x[0] for x in _triggers(COMPOSITE_BUY - 5, t=-100)]
    assert "Technical" not in names


def test_needed_equal_to_score_is_dropped():
    # a 0.01 gap divided by a weight of 0.25 / 0.35 / 0.30 rounds back to the
    # score at one decimal (needed == score, dropped); the 0.10 weight still shows 0.1
    names = [x[0] for x in _triggers(COMPOSITE_BUY - 0.01)]
    assert names == ["Sentiment"]


def test_trigger_tuple_shape_and_gain_order():
    trig = _triggers(COMPOSITE_BUY - 5, t=10, bq=40, val=20, s=30)
    assert all(len(x) == 4 for x in trig)
    gains = [x[3] for x in trig]
    assert gains == sorted(gains)
    for name, score, needed, gain in trig:
        assert gain == round(needed - score, 1)


def test_equal_gain_keeps_pillar_order(monkeypatch):
    monkeypatch.setattr(vd, "COMPOSITE_WEIGHTS",
                        {"technical": 0.25, "business_quality": 0.25,
                         "valuation": 0.25, "sentiment": 0.25})
    trig = _triggers(60, t=40, bq=40, val=40, s=40)
    assert [x[0] for x in trig] == ["Technical", "Business Quality", "Valuation", "Sentiment"]
    assert len({x[3] for x in trig}) == 1


# ── highest-weight pillar ────────────────────────────────────────────────────

def test_most_impactful_pillar_is_the_highest_weight():
    out = vd.compute({"total": COMPOSITE_BUY + 1, "t_score": 10, "bq_score": 77,
                      "val_score": 20, "s_score": 30})
    d = out["downgrade"]
    top = max(COMPOSITE_WEIGHTS, key=COMPOSITE_WEIGHTS.get)
    assert d["most_impactful_weight"] == COMPOSITE_WEIGHTS[top]
    assert d["most_impactful_pillar"] == "Business Quality"
    assert d["most_impactful_score"] == 77


def test_weight_tie_takes_the_first_pillar(monkeypatch):
    monkeypatch.setattr(vd, "COMPOSITE_WEIGHTS",
                        {"technical": 0.3, "business_quality": 0.3,
                         "valuation": 0.3, "sentiment": 0.1})
    d = vd.compute({"total": COMPOSITE_BUY + 1, "t_score": 10, "bq_score": 77,
                    "val_score": 20, "s_score": 30})["downgrade"]
    assert d["most_impactful_pillar"] == "Technical"


# ── a true zero is not a 50 ──────────────────────────────────────────────────

def test_zero_pillar_is_not_read_as_fifty():
    total = COMPOSITE_BUY - 5
    zero = vd.compute({"total": total, "t_score": 0.0, "bq_score": 50,
                       "val_score": 50, "s_score": 50})["upgrade"]["triggers"]
    absent = vd.compute({"total": total, "bq_score": 50,
                         "val_score": 50, "s_score": 50})["upgrade"]["triggers"]
    z = [x for x in zero if x[0] == "Technical"][0]
    a = [x for x in absent if x[0] == "Technical"][0]
    assert z[1] == 0.0 and a[1] == 50
    assert z[2] != a[2]


def test_most_impactful_zero_score_stays_zero():
    d = vd.compute({"total": COMPOSITE_BUY + 1, "bq_score": 0.0})["downgrade"]
    assert d["most_impactful_pillar"] == "Business Quality"
    assert d["most_impactful_score"] == 0.0


# ── the ladder moves with the constants ──────────────────────────────────────

def test_monkeypatched_buy_floor_moves_the_tier(monkeypatch):
    total = COMPOSITE_BUY + 1
    assert vd.compute({"total": total})["downgrade"]["current_label"] == "Buy"
    monkeypatch.setattr(vd, "COMPOSITE_BUY", COMPOSITE_BUY + 5)
    moved = vd.compute({"total": total})
    assert moved["downgrade"]["current_label"] == "Hold"
    assert moved["upgrade"]["label"] == "Buy"
    assert moved["upgrade"]["gap"] == 4.0


def test_module_uses_the_constants_module_values():
    assert vd.COMPOSITE_BUY is C.COMPOSITE_BUY
    assert vd.COMPOSITE_WEIGHTS is C.COMPOSITE_WEIGHTS


# ── wiring ───────────────────────────────────────────────────────────────────

def _app_text():
    return (_ROOT / "app.py").read_text(encoding="utf-8")


def test_app_calls_compute_exactly_once():
    assert _app_text().count("_verdict_distance.compute(r)") == 1


def test_app_has_no_inline_ladder_left():
    src = _app_text()
    assert "_verdict_ladder" not in src
    assert "_pillar_triggers" not in src


def test_app_render_still_reads_the_same_locals():
    src = _app_text()
    assert 'st.expander("📈 What would change this signal?"' in src
    assert src.count("_upgrade_info = _vd[") == 1
    assert src.count("_downgrade_info = _vd[") == 1
    assert src.count("_composite = _vd[") == 1
    assert "_upgrade_info['label']" in src
    assert "_downgrade_info['current_label']" in src
    assert "{_composite:.1f}" in src


def test_module_is_a_gate_file():
    sys.path.insert(0, str(_ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/verdict_distance.py" in p._GATE_FILES

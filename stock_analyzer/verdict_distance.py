"""How far a name is from the next verdict tier up and down (pure).

Moved out of ``app.py``'s "📈 What would change this signal?" block with no
change in behaviour (A8 ResearchReportPack R1), so the research report can read
the same tier distances the Analysis expander prints.

Pure display math: it reads the pillar scores already in ``r`` and changes no
scoring. ``numeric_or``, not ``or``: a pillar that genuinely scored 0.0 is the
most bearish reading there is, and ``or 50`` inverts it to neutral.
Load-bearing here: ``_others`` below subtracts ``_pscore * _pw`` from the REAL
composite, so a fabricated 50 corrupts the arithmetic, not just the label (see
``stock_analyzer.util.numeric_or``).

The ladder is built at call time from the module globals, so a patched
``COMPOSITE_*`` constant moves the tier.
"""
from __future__ import annotations

from stock_analyzer.constants import (
    COMPOSITE_BUY,
    COMPOSITE_HOLD,
    COMPOSITE_SELL,
    COMPOSITE_STRONG_BUY,
    COMPOSITE_WEIGHTS,
)
from stock_analyzer.util import numeric_or


def compute(r) -> dict:
    """``{"composite", "upgrade", "downgrade"}`` for one analysis row ``r``.

    ``upgrade`` is ``{"label", "gap", "triggers": [(pillar, score, needed,
    gain), ...]}`` (easiest lever first), or None at the top tier;
    ``downgrade`` is the six-key dict of the current tier's floor and the
    highest-weight pillar, or None below the lowest tier.
    """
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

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
    ADD_WINNER_MIN_GAP_PCT,
    COMPOSITE_BUY,
    COMPOSITE_HOLD,
    COMPOSITE_SELL,
    COMPOSITE_STRONG_BUY,
    COMPOSITE_WEIGHTS,
)
from stock_analyzer.util import finite_or_none, numeric_or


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


# ── A8 ResearchReportPack C1-a: the boundary helpers ─────────────────────────────────────────
# Pure display math for the report: how far a name's score is from the lines the app acts on. They
# read the constants at CALL time (module globals, so a patched value moves the result), never
# raise, and return None / [] for an unreadable score. A name you do NOT hold has one line (the
# Buy line, `buy_boundary`); a name you HOLD has three (`held_boundaries`: Grow Today's add line,
# Act Today's sell-signal trim line, and the earnings-window exit line). The words only state
# where the lines are and which app surface makes each call; none of them is a call of its own.


def buy_boundary(r, basis) -> "dict | None":
    """``{"score", "line", "pts", "above"}`` for a NOT-held name: its score against the Buy line.
    Scores arrive rounded to one decimal (``combined_score`` / ``etf_composite`` round), so "just
    below" / "at it" in the sentences only arise exactly at a line.
    ``basis`` "withheld" -> None (no verdict, so no line to measure); "etf" reads ``r["etf_total"]``,
    every other basis ``r["total"]``. An unreadable score (None, NaN, inf, bool, non-numeric)
    or a non-dict ``r`` -> None. Never raises."""
    try:
        if basis == "withheld" or not isinstance(r, dict):
            return None
        x = finite_or_none(r.get("etf_total" if basis == "etf" else "total"))
        if x is None:
            return None
        return {"score": x, "line": COMPOSITE_BUY, "pts": round(abs(x - COMPOSITE_BUY), 1),
                "above": x >= COMPOSITE_BUY}
    except Exception:
        return None


def held_boundaries(score, *, in_earnings_window) -> "dict | None":
    """The lines a HELD name's score sits against, or None for an unreadable ``score``.
    ``score`` is 🏠 Home's row Score (the number the add rule and the sell-signal trim read). Scores
    arrive rounded to one decimal (``combined_score`` / ``etf_composite`` round), so "just below" /
    "at it" in the sentences only arise exactly at a line.
    ``in_earnings_window`` True means Act Today's own full-exit condition holds: the name is in the
    earnings window and not in the MAYBE report state, read from the same
    ``sell_signal_trim.read_view`` entry Act Today reads. Only then is there an ``"exit"`` line.
    False or None (couldn't be read) gives ``"exit"`` None, because Act Today never exits on an
    unread date (F-370: ``sell_signal_trim._window`` reads in_win False on a failed read, and the
    exit needs ``in_win and not maybe``). Never raises."""
    try:
        x = finite_or_none(score)
        if x is None:
            return None
        ex = ({"line": COMPOSITE_SELL, "pts": round(abs(x - COMPOSITE_SELL), 1),
               "below": x < COMPOSITE_SELL}
              if in_earnings_window is True else None)
        return {
            "score": x,
            "add": {"line": COMPOSITE_STRONG_BUY, "gap_pct": ADD_WINNER_MIN_GAP_PCT,
                    "pts": round(abs(x - COMPOSITE_STRONG_BUY), 1),
                    "met": x >= COMPOSITE_STRONG_BUY},
            "trim": {"line": COMPOSITE_HOLD, "pts": round(abs(x - COMPOSITE_HOLD), 1),
                     "below": x < COMPOSITE_HOLD},
            "exit": ex,
        }
    except Exception:
        return None


def buy_line(bb, ticker) -> "str | None":
    """The one sentence for a ``buy_boundary`` dict (None when ``bb`` is None or malformed)."""
    try:
        if not isinstance(bb, dict):
            return None
        t = str(ticker).strip().upper()
        s = f"{bb['score']:.1f}"
        line = f"{bb['line']:g}"
        pts = bb["pts"]
        if bb["above"]:
            head = (f"{t}'s score {s} is at the Buy line ({line})" if pts == 0.0
                    else f"{t}'s score {s} is {pts:.1f} pts above the Buy line ({line})")
            return f"{head}; below it the verdict becomes Hold and the app doesn't buy {t}."
        head = (f"{t}'s score {s} is just below the Buy line ({line})" if pts == 0.0
                else f"{t}'s score {s} is {pts:.1f} pts below the Buy line ({line})")
        return f"{head}; the app doesn't buy {t} below it."
    except Exception:
        return None


def held_lines(hb, ticker) -> list:
    """The sentences for a ``held_boundaries`` dict, in order: the add line, the sell-signal trim
    line, then the earnings-window exit line when there is one (only when the window is known
    open). ``[]`` when ``hb`` is None or malformed. Never raises."""
    try:
        if not isinstance(hb, dict):
            return []
        t = str(ticker).strip().upper()
        out = []
        a = hb["add"]
        sb, gap = f"{a['line']:g}", f"{a['gap_pct']:g}"
        if a["met"]:
            out.append(f"{t} is at or above Grow Today's add line (Strong Buy, {sb}); the add "
                       f"itself is Grow Today's call on 🏠 Home, when the stop is at least {gap}% below.")
        else:
            gap_txt = "just short" if a["pts"] == 0.0 else f"{a['pts']:.1f} pts short"
            out.append(f"Grow Today adds to {t} at Strong Buy ({sb}) with the stop at least "
                       f"{gap}% below; {t} is {gap_txt}.")
        tr = hb["trim"]
        hold = f"{tr['line']:g}"
        if tr["below"]:
            how = "just below" if tr["pts"] == 0.0 else f"{tr['pts']:.1f} pts below"
            out.append(f"{t} is {how} {hold}, where Act Today's sell-signal trim starts; the trim "
                       f"is Act Today's call on 🏠 Home.")
        else:
            how = "at it" if tr["pts"] == 0.0 else f"{tr['pts']:.1f} pts above it"
            out.append(f"Act Today's sell-signal trim starts below {hold}; {t} is {how}.")
        ex = hb.get("exit")
        if isinstance(ex, dict):
            sell = f"{ex['line']:g}"
            pts = ex["pts"]
            if ex["below"]:
                how = "just below" if pts == 0.0 else f"{pts:.1f} pts below"
                out.append(f"{t} is {how} {sell}, the earnings-window full-exit line; the exit is "
                           f"Act Today's call on 🏠 Home.")
            else:
                how = "at it" if pts == 0.0 else f"{pts:.1f} pts above it"
                out.append(f"In the earnings window a score below {sell} is a full exit on Act "
                           f"Today; {t} is {how}.")
        return out
    except Exception:
        return []

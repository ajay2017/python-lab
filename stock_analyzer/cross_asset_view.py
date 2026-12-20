"""Cross-asset view: what the Brief says about the cross-asset pulse (YfBatchDropsTicker C2).

`cross_asset.compute_cross_asset_signals` scores seven signals and counts the stressed
ones among those with data. A batch download that drops a ticker makes its signal
"unavailable", so a score of 1 could mean "1 of 7 stressed" or "1 of 4 read, 3 not read".
The Brief used to say something only for score >= `CROSS_ASSET_STRESS_BRIEF_SCORE` or a
total outage. Owner decision D3 (2026-12-19):

  - stress (score >= min): the existing one-liner, plus the unread signals by name.
  - partial (score < min <= score + n_unread): the unread signals COULD have pushed the
    score to the notice level, so say so: "this is not a calm read". Shown only then.
  - offline (nothing read): the existing "offline" caption.
  - otherwise nothing (the unread signals cannot change whether the notice shows).

The score-versus-threshold comparison lives here, not in app.py. Pure: no streamlit, no
network, no clock. Nothing here raises. Plain text and markdown only (st.info / st.caption).
"""
from __future__ import annotations

from stock_analyzer.constants import CROSS_ASSET_STRESS_BRIEF_SCORE

# The seven signals in `cross_asset.compute_cross_asset_signals`, with the NEUTRAL names the
# 🔗 Risk Analysis page shows (moved here from app.py; `cross_asset._SIGNAL_NAMES` are the
# stress phrasings used in the summary sentence).
SIGNAL_DISPLAY_NAMES = {
    "credit":      "Credit spreads (HYG)",
    "vix_term":    "VIX term structure",
    "dollar":      "Dollar (DXY)",
    "copper":      "Copper",
    "curve":       "Yield curve (3m10y)",
    "oil":         "Oil (WTI, 5d move)",
    "yield_shock": "10Y yield (5d move)",
}

_OFFLINE_TEXT = (
    "📡 Cross-asset macro signals are offline (market data unavailable) — "
    "no stress read this run."
)


def unread_keys(ca) -> list:
    """The signal keys (canonical order) that were not read: `available` false or falsy,
    or the key missing. A non-dict `ca` reads as every signal unread."""
    out = []
    for k in SIGNAL_DISPLAY_NAMES:
        try:
            sig = ca.get(k) if isinstance(ca, dict) else None
            ok = isinstance(sig, dict) and bool(sig.get("available"))
        except Exception:
            ok = False
        if not ok:
            out.append(k)
    return out


def _names(keys) -> str:
    return ", ".join(SIGNAL_DISPLAY_NAMES[k] for k in keys)


def _int(v) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def brief_notice(ca, min_score: int = CROSS_ASSET_STRESS_BRIEF_SCORE):
    """The Brief's cross-asset line: ``{"kind": "stress"|"partial"|"offline", "text": str}``
    or None when nothing should show. `stress` is an info box (markdown), `partial` and
    `offline` are captions. Never raises (a failure reads as None)."""
    try:
        unread = unread_keys(ca)
        n_unread = len(unread)
        n_avail = len(SIGNAL_DISPLAY_NAMES) - n_unread
        if not isinstance(ca, dict) or n_avail == 0:
            return {"kind": "offline", "text": _OFFLINE_TEXT}
        score = _int(ca.get("score", 0))
        if score >= min_score:
            summary = ca.get("summary", "")
            miss = f" {_names(unread)} couldn't be read." if unread else ""
            return {"kind": "stress",
                    "text": (f"📡 **Cross-asset:** {summary}{miss} "
                             f"Check the **🔗 Risk Analysis** page for the full breakdown.")}
        if score + n_unread >= min_score:
            return {"kind": "partial",
                    "text": (f"📡 Cross-asset: {score} of {n_avail} signals read show stress; "
                             f"{_names(unread)} couldn't be read, so this is not a calm read.")}
        return None
    except Exception:
        return None


def overall_suffix(ca) -> str:
    """" · N not read" for the Risk Analysis "Overall" line; "" when every signal was read."""
    try:
        n = len(unread_keys(ca))
        return f" · {n} not read" if n else ""
    except Exception:
        return ""

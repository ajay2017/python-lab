"""Macro regime inputs: name the signals the regime did not read (YfBatchDropsTicker C2).

`macro_calendar.detect_macro_regime` scores seven signals and keeps a (label, reading,
icon, hint) tuple for each one it read. A signal whose source failed (a FRED series
down, a yfinance batch that dropped SPY or ^VIX) simply adds nothing, so the regime
label read as if it were scored on all seven. Owner decision D2 (2026-12-19): the
regime keeps its label and scores, and names the inputs that were not read.

  - `unread_labels(signals)`: the canonical labels with no tuple at all. A label that
    is present with ANY reading counts as present, including "unavailable ..." and
    "not computable ...": those already say what happened, they are not silent.
  - `with_unread_entries(signals)`: the same list plus one "not read" tuple per unread
    label, so the pills on the regime banner show it.
  - `coverage_tag(regime)`: the " · N of 7 inputs not read" suffix for a banner.

Pure: no streamlit, no network, no clock. Nothing here raises. Scores and the winning
regime are never touched here.
"""
from __future__ import annotations

# The seven signal labels `macro_calendar.detect_macro_regime` writes, in its order.
# Transcribed from macro_calendar.py and pinned against its source by a test.
REGIME_SIGNAL_LABELS = (
    "Fed Funds", "CPI YoY", "2s10s Spread", "Unemployment Δ3m",
    "HY Spread", "SPY 20d Return", "VIX",
)

_NOT_READ = "not read"
_NOT_READ_ICON = "⚠️"


def unread_labels(signals) -> list:
    """The canonical labels (in canonical order) that no entry of `signals` carries.
    A non-list `signals` reads as "nothing read" (every label unread). Never raises."""
    present = set()
    try:
        for s in (signals if isinstance(signals, (list, tuple)) else ()):
            try:
                present.add(s[0])
            except Exception:
                continue
    except Exception:
        pass
    return [lbl for lbl in REGIME_SIGNAL_LABELS if lbl not in present]


def with_unread_entries(signals) -> list:
    """`signals` (a new list) plus a (label, "not read", "⚠️", None) tuple for every
    unread label. The hint is None so a pill renders in the neutral style and a
    consumer never reads it as a regime vote. Never raises."""
    try:
        out = list(signals) if isinstance(signals, (list, tuple)) else []
    except Exception:
        out = []
    for lbl in unread_labels(out):
        out.append((lbl, _NOT_READ, _NOT_READ_ICON, None))
    return out


def coverage_tag(regime) -> str:
    """"" when every input was read or `regime` has no `unread_signals` list (an older
    cached regime, a fallback dict); else "  ·  N of 7 inputs not read". Never raises."""
    try:
        unread = regime.get("unread_signals") if isinstance(regime, dict) else None
        if not isinstance(unread, (list, tuple)) or not unread:
            return ""
        return f"  ·  {len(unread)} of {len(REGIME_SIGNAL_LABELS)} inputs not read"
    except Exception:
        return ""

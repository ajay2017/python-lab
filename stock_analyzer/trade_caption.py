"""Caption under the Analysis trade buttons: says what the Trade Journal
pre-fill carries, and flags a Sell button shown against a Buy verdict.

Pure. No Streamlit, no DB. See docs/plans/one-sizing-path.md (C4).
"""
from __future__ import annotations

import math


def _score_text(score) -> str:
    try:
        if isinstance(score, bool) or score is None:
            return "—"
        f = float(score)
        return f"{f:.0f}" if math.isfinite(f) else "—"
    except (TypeError, ValueError):
        return "—"


def context_caption(label, score, shown) -> "str | None":
    """Caption for the Analysis trade-button row, or None when no button rendered.

    `shown`: set of the suggested actions whose buttons actually rendered
    ("BUY" / "SELL"). Since batch 1b C1b a SELL button is only ever "📒 Sell per
    Act Today" (Act Today's own sell, logged as followed), so its pre-fill is Act
    Today's sell call, never the verdict; a BUY button keeps the verdict text.
    """
    try:
        if not shown:
            return None
        lab = str(label if label is not None else "")
        sc = _score_text(score)
        shown = set(shown)
        if shown == {"SELL"}:
            return "Opens Trade Journal pre-filled with Act Today's sell call."
        if "SELL" in shown:
            return (f"📒 Add opens Trade Journal pre-filled with **{lab} · {sc}/100**; "
                    "📒 Sell per Act Today with Act Today's sell call.")
        return f"Opens Trade Journal pre-filled with **{lab} · {sc}/100** as the signal context."
    except Exception:
        return None

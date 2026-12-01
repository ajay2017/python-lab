"""An unbuildable correlation map holds an add-to-winner (entry-holds Batch A1, A1-6;
docs/plans/entry-holds-batch-a.md; owner Q5 2026-11-29).

Grow Today's two correlation pauses read maps the 🏠 Home build produces:
``pair_add_gate.add_block_map`` (G-26, a standing danger-tier pair) and
``cluster_add_gate.add_block_map`` (G-25, a new warning-tier cluster). Each is three-state:
``None`` = couldn't be built, ``{}`` = checked, nothing to pause, populated = firing.
Until now a ``None`` map let the add PROCEED, uncaptioned (the D4 "fail-open" posture of
docs/plans/cluster-add-gate.md / pair-add-gate.md): an add was suggested with the pause it
was meant to apply never having run. That posture is reversed here, dated 2026-11-30: when
the caller says the maps were WIRED and EITHER one is None, the add is held with a visible
reason (check ``corr_unread``, no gate id, no ledger row: a data abstention, not a finding).

``wired`` must be exactly ``True``. The cron passes nothing (it has never built these maps:
a ``None`` there means "not wired", not "failed"), so for it, and for every direct caller
and test before A1, nothing changes.

Pure: no clock, no streamlit, no db. Plain text, no dollar sign.
"""
from __future__ import annotations

CHECK_UNREAD = "corr_unread"

_CLEARS = "on the next 🏠 Home build that can read your holdings' correlations"


def decide(pair_blocks, cluster_blocks, wired) -> "dict | None":
    """None unless ``wired is True`` and at least one of the two maps is None; then
    ``{"kind", "which", "reason", "clears_when", "gate_value", "gate_threshold"}``.

    ``which`` lists the unreadable pauses ("pair", "cluster"); ``reason`` names them.
    An empty map (``{}``) is "checked, nothing to pause" and never a hold."""
    if wired is not True:
        return None
    which = []
    if pair_blocks is None:
        which.append("pair")
    if cluster_blocks is None:
        which.append("cluster")
    if not which:
        return None
    named = " and ".join(which)
    return {
        "kind": CHECK_UNREAD,
        "which": which,
        "reason": (f"Correlation pauses couldn't be checked this run ({named} "
                   f"check{'s' if len(which) > 1 else ''}: the correlation map couldn't "
                   "be built or read reliably), so this add is held until they can be."),
        "clears_when": _CLEARS,
        "gate_value": None,
        "gate_threshold": None,
    }


# ── the app's wording (render-only plumbing: the app picks the text, never decides) ──

_UNCHECKED = {"cluster": ("🧬", "new correlation pauses"),
              "pair": ("🔗", "correlated-pair add pauses")}


def unchecked_caption(kind, tone) -> str:
    """The caption under Grow Today when a correlation pause's map wasn't built
    (``kind`` "cluster" = G-25, "pair" = G-26). On a bull day (the only day an add is
    called) it says the adds are HELD; any other day keeps the old "couldn't check" text."""
    icon, what = _UNCHECKED[kind]
    held = " — adds are held until they can be" if tone == "bull" else ""
    return f"{icon} (couldn't check for {what} this run{held})"


def structural_unverified_text(cluster_blocks) -> str:
    """The Home Structural banner's last line when a cluster fired but no add is named.
    ``cluster_blocks`` None = the map couldn't be built (the adds are HELD, A1-6); a dict
    (``{}`` included) = checked, and the old "couldn't verify" text stands."""
    if cluster_blocks is None:
        return ("The correlation check couldn't be built this run, so add-to-winner "
                "suggestions are held until it can be — review the cluster directly in "
                "🧩 Intelligence → 🧬 Structural Scan.")
    return ("Couldn't verify which, if any, add-to-winner suggestions this pauses — "
            "review the cluster directly in 🧩 Intelligence → 🧬 Structural Scan.")
